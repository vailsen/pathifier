"""Garmin section of the drawer: connection, sync status and the virtual activity tree."""

import asyncio
import re
import shutil
import uuid
from collections.abc import Callable

from nicegui import background_tasks, events, run, ui

from app.auth.users import User
from app.config import get_settings
from app.db import get_db
from app.i18n import late, tpl, tr
from app.integrations.garmin_sync import (
    GarminService,
    GarminStatus,
    get_garmin_service,
)
from app.library import groups, ops, organise
from app.library.garmin_tree import MODES, PLACEHOLDER, GarminTree
from app.library.organise import Forbidden, Target
from app.library.paths import PathError
from app.library.service import get_library_service
from app.ui import format as fmt
from app.ui.activity_detail import open_activity
from app.ui.components.map import OverviewMap
from app.ui.export_dialog import download_dialog
from app.ui.garmin_share import garmin_share_dialog
from app.ui.library_panel import DRAG_TYPE

# activities (not their twins) can be dragged onto library folders: that links them there
_HEADER = """
<div class="row items-center no-wrap pf-node" :class="{ 'pf-node-hidden': props.node.hidden }"
     :draggable="props.node.id.startsWith('gi:') && !props.node.twin"
     @dragstart="(e) => { e.dataTransfer.setData('DRAG_TYPE', props.node.id);
                          e.dataTransfer.effectAllowed = 'link';
                          const win = e.target.ownerDocument.defaultView;
                          win.setTimeout(() => win.document.body.classList.add('pf-dragging')); }"
     @dragend="(e) => e.target.ownerDocument.body.classList.remove('pf-dragging')">
  <q-icon :name="props.node.icon" :style="{ color: props.node.iconColor }" size="18px"
          class="q-mr-xs" />
  <span class="ellipsis">{{ props.node.label }}</span>
  <q-icon v-if="props.node.twin" name="library_books" size="14px" class="q-ml-xs pf-muted">
    <q-tooltip>in der Bibliothek – dort gezeigt und gezählt</q-tooltip>
  </q-icon>
  <q-icon v-if="props.node.linked" name="link" size="14px" class="q-ml-xs pf-muted">
    <q-tooltip>verknüpft in: {{ props.node.linked }}</q-tooltip>
  </q-icon>
  <q-icon v-if="props.node.nomap" name="location_off" size="14px" class="q-ml-xs pf-muted">
    <q-tooltip>ohne Karte (z. B. Krafttraining) – nur in Statistik und Details</q-tooltip>
  </q-icon>
  <q-icon v-if="props.node.shared" name="group" size="14px" class="q-ml-xs pf-muted">
    <q-tooltip>freigegeben (nur ansehen)</q-tooltip>
  </q-icon>
  <q-icon v-if="props.node.hidden" name="visibility_off" size="14px" class="q-ml-xs pf-muted" />
  <!-- a year, month, type ...: only its activities on the map (always there, also on touch) -->
  <q-btn v-if="props.node.children" flat round dense size="xs" icon="filter_center_focus"
         class="pf-node-focus" aria-label="Nur das auf der Karte zeigen"
         @click.stop="(e) => e.view.pfEmit(e, 'node_focus', { id: props.node.id })" @mousedown.stop>
    <q-tooltip>Nur das auf der Karte zeigen</q-tooltip>
  </q-btn>
</div>
""".replace("DRAG_TYPE", DRAG_TYPE)


def _button(icon: str, tip: str, on_click: Callable, mark: str | None = None) -> ui.button:
    b = ui.button(icon=icon, on_click=on_click).props("flat round dense size=sm")
    b.classes("text-grey-8").tooltip(tip)
    if mark:
        b.mark(mark)
    return b


def _group_ids(nodes: list[dict]) -> list[str]:
    out = []
    for n in nodes:
        if n.get("children"):
            out.append(n["id"])
            out += _group_ids(n["children"])
    return out


def _dismiss(dialog: ui.dialog) -> None:
    dialog.close()

    async def remove() -> None:
        await asyncio.sleep(0.5)
        if not dialog.is_deleted:
            dialog.delete()

    background_tasks.create(remove(), name="dismiss-dialog")


def status_text(s: GarminStatus) -> str:
    """One line about the Garmin connection and sync (sidebar of the map and the dashboard)."""
    running = s.state == "running"
    if running and not s.connected:  # e.g. an export import without a connection
        text = late(s.message or "") or tr("Importiere …")
    elif not s.connected:
        text = late(s.message or "") or tr("Nicht verbunden.")
    elif running:
        text = late(s.message or "") or tr("Synchronisiere …")
        if s.total and not (s.message or "").startswith("Importiere"):
            text = tr("Lade Aktivitäten {0}/{1}", s.done, s.total)
    elif s.state in ("error", "auth_error"):
        text = f"⚠ {late(s.message)}"
    else:
        last = fmt.stamp(s.last_sync_at)
        text = (
            tr("{0} Aktivitäten · zuletzt {1}", s.activities, last)
            if last
            else tr("Noch nicht synchronisiert.")
        )
        if s.message:
            text += f" · {late(s.message)}"
    return text


class GarminPanel:
    def __init__(self, user: User, overview: OverviewMap, on_open: Callable[[int], object]) -> None:
        self.user = user
        self.map = overview
        self.on_open = on_open
        self.db = get_db()
        self.garmin: GarminService = get_garmin_service()
        self.library = get_library_service()
        self.mode = "time"
        self.selected: str | None = None
        self.data: GarminTree | None = None
        self.loaded_groups: set[str] = set()
        self.only_hidden = False
        self.ticked: list[int] = []

        self.dialog_host = ui.element("div")
        with ui.column().classes("w-full gap-1"):
            with ui.row().classes("w-full items-center no-wrap gap-0"):
                ui.icon("watch", size="xs").classes("pf-muted")
                ui.label("Garmin").classes("pf-section-title ml-2")
                ui.space()
                self.sync_button = _button(
                    "sync", tr("Jetzt synchronisieren"), self.sync, "garmin-sync"
                )
                _button("upload_file", tr("Garmin-Export importieren"), self.import_dialog,
                        "garmin-import")  # fmt: skip
            # only the hidden activities, all groups open: to find them again
            with ui.row().classes("w-full items-center gap-0"):
                self.hidden_toggle = (
                    ui.button(on_click=self.toggle_only_hidden)
                    .props("flat dense no-caps size=sm icon=visibility_off")
                    .classes("text-grey-8")
                    .mark("garmin-only-hidden")
                )
                # while only the hidden ones are listed: show them all again at once
                self.show_all_hidden = (
                    ui.button(tr("Alle einblenden"), on_click=self.show_hidden)
                    .props("flat dense no-caps size=sm icon=visibility")
                    .classes("text-primary")
                    .mark("garmin-show-hidden")
                )
            self.status_label = ui.label().classes("text-xs pf-muted").mark("garmin-status")
            self.progress = ui.linear_progress(value=0, show_value=False, size="4px")
            self.connect_button = (
                ui.button(
                    tr("Mit Garmin Connect verbinden"),
                    icon="link",
                    on_click=lambda: ui.navigate.to("/account"),
                )
                .props("flat dense no-caps")
                .classes("self-start")
                .mark("garmin-connect")
            )
            with ui.row().classes("w-full items-center no-wrap gap-1") as self.mode_row:
                self.mode_toggle = ui.toggle(
                    {k: tr(v) for k, v in MODES.items()},
                    value=self.mode,
                    on_change=self._change_mode,
                )
                self.mode_toggle.props("dense no-caps unelevated toggle-color=primary size=sm")
                ui.space()
                self.multi = _button("checklist", tr("Mehrfachauswahl (z. B. zum Verknüpfen)"),
                                     self.toggle_multi, "garmin-multi")  # fmt: skip
            # while the map shows only some activities ("Nur das zeigen"): back to all of them
            self.focus_row = ui.row().classes("w-full items-center no-wrap gap-1 pf-focus-row")
            with self.focus_row:
                ui.icon("filter_center_focus", size="xs").classes("text-primary")
                self.focus_label = ui.label().classes("text-xs truncate flex-1 min-w-0")
                ui.button(tr("Alle zeigen"), icon="close",
                          on_click=lambda: self.map.run_method("clearFocus")).props(
                    "flat dense no-caps size=sm").classes("text-primary").mark(
                    "garmin-focus-clear")  # fmt: skip
            self.focus_row.set_visibility(False)
            self.map.on("focus", self._on_map_focus)
            self.actions = ui.row().classes("w-full items-center gap-0 no-wrap pf-selection-bar")
            self.actions.mark("garmin-actions")
            self.tree = ui.tree([], node_key="id", label_key="label", on_select=self._on_select)
            self.tree.classes("w-full text-sm").props("dense no-transition selected-color=primary")
            self.tree.add_slot("default-header", tpl(_HEADER))
            self.tree.on_expand(self._on_expand)
            self.tree.on_tick(self._on_tick)
            self.tree.on("node_focus", lambda e: self._focus_node(str(e.args.get("id", ""))))
            self.tree._props["tick-strategy"] = "none"
            self.tree.mark("garmin-tree")
            self.empty = ui.label().classes("text-xs pf-muted")

        self._render_section_toggle()
        self.map.sources_changed.append(self._render_section_toggle)
        self.garmin.changed.subscribe(self._on_status)
        self.library.changed.subscribe(self._on_library)
        self._render_status()
        self.reload()

    # ------------------------------------------------------------ state

    def _render_section_toggle(self) -> None:
        """Garmin switched off on the map (visibility card in the filter): the tree fades."""
        off = self.map.source_hidden("garmin")
        self.tree.classes(**{"add" if off else "remove": "pf-section-off"})

    def _render_status(self) -> None:
        s = self.garmin.status(self.user.id)
        self.connect_button.set_visibility(not s.connected)
        self.sync_button.set_visibility(s.connected)
        running = s.state == "running"
        self.progress.set_visibility(running and s.total > 0)
        if running and s.total:
            self.progress.value = s.done / s.total
        text = status_text(s)
        self.status_label.text = text
        self.status_label.classes(
            replace="text-xs "
            + ("text-negative" if s.state in ("error", "auth_error") else "pf-muted")
        )

    def _on_status(self, user_id: int) -> None:
        if user_id == self.user.id:
            self._render_status()

    def _on_library(self, owner_id: int, _rev: int) -> None:
        if owner_id == self.user.id:
            self.reload()

    def toggle_only_hidden(self) -> None:
        self.only_hidden = not self.only_hidden
        self.tree._props["expanded"] = []
        self.reload()

    async def show_hidden(self) -> None:
        """Every hidden Garmin activity visible again (and the hidden groups they are in)."""
        if self.data is None:
            return
        hidden = [a for a in self.data.activities if self.data.is_hidden(a)]
        series = {
            a.series_id for a in hidden if a.series_id and self.data.series[a.series_id].hidden
        }
        with self.db.connect() as conn:
            rels = dict(conn.execute(
                "SELECT i.id, f.rel_path FROM items i JOIN files f ON f.id = i.file_id "
                f"WHERE i.id IN ({','.join('?' for _ in hidden)})",
                [a.item_id for a in hidden],
            ).fetchall()) if hidden else {}  # fmt: skip
        await run.io_bound(groups.show_items, self.db, self.user, list(rels.items()))
        for sid in series:
            self._series(sid, hidden=False)
        self.only_hidden = False
        ui.notify(tr("{0} Aktivitäten eingeblendet.", len(hidden)))
        self.reload()

    def reload(self) -> None:
        with self.db.connect() as conn:
            self.data = GarminTree(conn, self.user.id)
        hidden_n = self.data.hidden_count
        if not hidden_n:
            self.only_hidden = False
        self.hidden_toggle.set_visibility(hidden_n > 0)
        self.hidden_toggle.text = (
            tr("Alle Aktivitäten zeigen")
            if self.only_hidden
            else tr(
                "{0} ausgeblendete zeigen",
                hidden_n,
            )
        )
        self.hidden_toggle.props(f"icon={'list' if self.only_hidden else 'visibility_off'}")
        self.show_all_hidden.set_visibility(self.only_hidden)
        if self.only_hidden:
            self.data.keep_hidden_only()
        self.loaded_groups.clear()
        nodes = self.data.nodes(self.mode)
        expanded = set(self.tree._props.get("expanded") or [])
        if self.only_hidden:  # every group open: the hidden ones are what is looked for
            expanded = set(_group_ids(nodes))
            self.tree._props["expanded"] = sorted(expanded)
        self._fill(nodes, expanded)
        self.tree._props["nodes"] = nodes
        self.tree.update()
        has = bool(self.data.activities or self.data.no_track)
        self.tree.set_visibility(bool(nodes))
        self.mode_row.set_visibility(has)
        if not has:
            self.empty.text = ""
        else:
            self.empty.text = ""
        self._render_actions()

    def _fill(self, nodes: list[dict], expanded: set[str]) -> None:
        """Re-load the activities of groups that are still expanded after a reload."""
        for n in nodes:
            if (
                n.get("children")
                and n["children"][0]["id"].endswith(PLACEHOLDER)
                and n["id"] in expanded
            ):
                n["children"] = self.data.leaf_nodes(n["id"], self.mode) if self.data else []
                self.loaded_groups.add(n["id"])
            self._fill(n.get("children", []), expanded)

    def _change_mode(self, e: events.ValueChangeEventArguments) -> None:
        self.mode = e.value
        self.tree._props["expanded"] = []
        self.selected = None
        self.reload()

    def _on_expand(self, e: events.ValueChangeEventArguments) -> None:
        expanded = set(e.value or [])
        new = expanded - self.loaded_groups
        if not new or self.data is None:
            return

        def load(nodes: list[dict]) -> bool:
            changed = False
            for n in nodes:
                if (
                    n["id"] in new
                    and n.get("children")
                    and n["children"][0]["id"].endswith(PLACEHOLDER)
                ):
                    n["children"] = self.data.leaf_nodes(n["id"], self.mode)  # type: ignore[union-attr]
                    self.loaded_groups.add(n["id"])
                    changed = True
                changed |= load(n.get("children", []))
            return changed

        if load(self.tree._props["nodes"]):
            self.tree.update()

    # ------------------------------------------------------------ selection

    def _selected_item(self) -> int | None:
        if self.selected and self.selected.startswith("gi:"):
            return int(self.selected[3:])
        return None

    def _selected_no_track(self) -> int | None:
        """Garmin's id of a selected activity without a track (``ga:<id>``)."""
        if self.selected and self.selected.startswith("ga:"):
            return int(self.selected[3:])
        return None

    async def _on_select(self, e: events.ValueChangeEventArguments) -> None:
        self.selected = e.value
        item_id = self._selected_item()
        if item_id is not None and self.data is not None:
            # a twin is drawn as its library copy
            self.map.fly_to(self.data.twins.get(item_id, item_id))
        elif (aid := self._selected_no_track()) is not None:
            # nothing on the map and nothing else to do with it: straight to its details
            self._render_actions()
            await open_activity(self.user, aid)
            return
        elif self.selected and self.data is not None:  # a year, month, type or series
            self.map.fit_items(self._node_items(self.selected))
        self._render_actions()

    def _node_items(self, node: str) -> list[int]:
        """The activities under a node (a twin is drawn as its library copy)."""
        return [self.data.twins.get(i, i) for i in self.data.by_id
                if node in self.data.ancestors(i, self.mode)]  # fmt: skip

    def _focus(self, ids: list[int], label: str) -> None:
        if ids:
            self.map.focus(ids, label)

    def _focus_node(self, node: str) -> None:
        """A year, month, type ... of the tree: only its activities on the map."""
        if self.data is None:
            return
        ids = self._node_items(node)
        if not ids:
            ui.notify(tr("Darin ist keine Aktivität mit Strecke."))
            return
        label = re.sub(r"\s*\(\d+\)$", "", self._node_label(node))  # without the count
        self._focus(ids, f"Garmin · {label}" if label else "Garmin")

    def _node_label(self, node: str) -> str:
        stack = list(self.tree._props.get("nodes") or [])
        while stack:
            n = stack.pop()
            if n.get("id") == node:
                return str(n.get("label", ""))
            stack.extend(n.get("children") or [])
        return ""

    def _on_map_focus(self, e: events.GenericEventArguments) -> None:
        """The map's focus (set here, in the library or on the map; ended there or here)."""
        args = e.args if isinstance(e.args, dict) else {}
        self.focus_label.text = tr("Nur: {0}", args.get("label") or tr("Auswahl"))
        self.focus_row.set_visibility(bool(args.get("on")))

    def clear_selection(self) -> None:
        if self.selected is None:
            return
        self.selected = None
        self.tree._props["selected"] = None
        self.tree.update()
        self._render_actions()

    def reveal(self, item_id: int | None) -> bool:
        """Map selection -> Garmin tree. False if the item is not a Garmin activity."""
        if item_id is None or self.data is None or item_id not in self.data.by_id:
            return False
        path = self.data.ancestors(item_id, self.mode)
        if not path:
            return True  # e.g. not part of any series in series mode
        # only the clicked activity's path stays open (clicking several would open them all)
        expanded = set(path)
        self.tree._props["expanded"] = sorted(expanded)
        self._fill(self.tree._props["nodes"], expanded)
        self.selected = f"gi:{item_id}"
        self.tree._props["selected"] = self.selected
        self.tree.update()
        self._render_actions()
        return True

    # ------------------------------------------------------------ multi-select + links

    def toggle_multi(self) -> None:
        on = self.tree._props.get("tick-strategy") == "none"
        self.tree._props["tick-strategy"] = "leaf" if on else "none"
        if not on:
            self.tree._props["ticked"] = []
            self.ticked = []
        self.tree.update()
        self.multi.props(f"color={'primary' if on else 'grey-8'}")
        self._render_actions()

    def _on_tick(self, e: events.ValueChangeEventArguments) -> None:
        self.ticked = [int(k[3:]) for k in (e.value or []) if str(k).startswith("gi:")]
        self._render_actions()

    def link_dialog(self, item_ids: list[int]) -> None:
        """Show activities in a library folder: linked, not copied (no duplicates)."""
        if self.data is not None:
            item_ids = [i for i in item_ids if i in self.data.by_id and not self.data.by_id[i].twin]
        if not item_ids:
            ui.notify(tr("Diese Aktivitäten liegen schon als Kopie in der Bibliothek."))
            return
        with self.db.connect() as conn:
            folders = {"": tr("Meine Bibliothek")} | {
                r[0]: tr("Meine Bibliothek / {0}", r[0])
                for r in conn.execute(
                    "SELECT rel_path FROM folders WHERE owner_id = ? ORDER BY rel_path",
                    (self.user.id,),
                )
            }
        with (
            self.dialog_host,
            ui.dialog() as dialog,
            ui.card().classes("w-full max-w-md p-5 gap-3"),
        ):
            n = len(item_ids)
            ui.label(tr("In Ordner verknüpfen")).classes("text-lg font-medium")
            ui.label(
                tr(
                    "{0} zusätzlich im gewählten Ordner – als Verknüpfung, nicht als Kopie. Ein- "
                    "und Ausblenden wirkt an beiden Stellen; nur du siehst sie dort (auch in "
                    "geteilten Ordnern).",
                    tr("Die Aktivität erscheint")
                    if n == 1
                    else tr(
                        "Die {0} Aktivitäten erscheinen",
                        n,
                    ),
                )
            ).classes("text-sm pf-muted -mt-2")
            target = ui.select(folders, value="", with_input=True, label=tr("Ordner"))
            target.classes("w-full").mark("garmin-link-target")

            def ok() -> None:
                try:
                    linked, skipped = organise.link_garmin(
                        self.db, self.user, item_ids, target.value or ""
                    )
                except Forbidden as e:
                    ui.notify(late(e), type="negative")
                    return
                note = tr(" ({0} schon dort)", skipped) if skipped else ""
                ui.notify(tr("{0} verknüpft{1}.", linked, note), type="positive")
                _dismiss(dialog)

            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(tr("Abbrechen"), on_click=lambda: _dismiss(dialog)).props("flat")
                ui.button(tr("Verknüpfen"), icon="link", on_click=ok).mark("garmin-link-ok")
        dialog.open()

    def _render_actions(self) -> None:
        self.actions.clear()
        item_id = self._selected_item()
        # a year, month, type ...: no card - its focus button sits right on the row
        single = self._selected_item() is not None or self._selected_no_track() is not None
        self.actions.set_visibility(single or bool(self.ticked))
        if self.data is None:
            return
        with self.actions:
            self._action_buttons(item_id)
            if single or self.ticked:
                _button("close", tr("Auswahl aufheben"), self.drop_selection, "garmin-close")

    def drop_selection(self) -> None:
        if self.ticked:
            self.toggle_multi()  # off: clears the ticks
        else:
            self.clear_selection()

    def _action_buttons(self, item_id: int | None) -> None:
        assert self.data is not None
        if self.ticked:
            ticked = list(self.ticked)
            ui.label(tr("{0} ausgewählt", len(ticked))).classes(
                "text-xs flex-1 min-w-0 pf-selection-label"
            )
            _button("filter_center_focus", tr("Nur diese auf der Karte zeigen"),
                    lambda: self._focus([self.data.twins.get(i, i) for i in ticked],
                                        tr("{0} Aktivitäten", len(ticked))),
                    "garmin-focus-ticked")  # fmt: skip
            _button("link", tr("In einen Ordner der Bibliothek verknüpfen"),
                    lambda: self.link_dialog(ticked), "garmin-link")  # fmt: skip
            _button("visibility_off", tr("Ausblenden"),
                    lambda: [self._hide_item(i, True) for i in ticked],
                    "garmin-hide-ticked")  # fmt: skip
            _button("share", tr("Freigeben (nur ansehen)"),
                    lambda: garmin_share_dialog(self.db, self.user, ticked,
                                                tr("{0} Aktivitäten", len(ticked))),
                    "garmin-share-ticked")  # fmt: skip
            return
        if item_id is not None and item_id in self.data.by_id:
            a = self.data.by_id[item_id]
            ui.label(a.name).classes("text-xs truncate flex-1 min-w-0 pf-selection-label")
            _button("open_in_full", "Details", lambda: self.on_open(item_id), "garmin-details")
            _button("filter_center_focus", tr("Nur diese auf der Karte zeigen"),
                    lambda: self._focus([self.data.twins.get(item_id, item_id)], a.name),
                    "garmin-focus")  # fmt: skip
            _button("visibility" if a.hidden else "visibility_off",
                    tr("Einblenden") if a.hidden else tr("Ausblenden"),
                    lambda: self._hide_item(a.item_id, not a.hidden),
                    "garmin-hide")  # fmt: skip
            if a.twin:
                twin = self.data.twins[item_id]
                _button("library_books", tr("Ist in der Bibliothek – dort öffnen"),
                        lambda: self.on_open(twin), "garmin-twin")  # fmt: skip
                _button("swap_horiz", tr("Bibliothekskopie durch eine Verknüpfung ersetzen"),
                        lambda: self.replace_copy_dialog(item_id),
                        "garmin-replace-copy")  # fmt: skip
            else:
                _button("link", tr("In einen Ordner der Bibliothek verknüpfen (keine Kopie)"),
                        lambda: self.link_dialog([item_id]), "garmin-link")  # fmt: skip
            _button("share", tr("Freigeben (nur ansehen)"),
                    lambda: garmin_share_dialog(self.db, self.user, [item_id], a.name),
                    "garmin-share")  # fmt: skip
            _button("download", tr("Herunterladen (GPX oder Garmin-Strecke)"),
                    lambda: download_dialog(item_id), "garmin-download")  # fmt: skip
            if self.garmin.status(self.user.id).connected:
                _button("cloud_sync", tr("Von Garmin neu laden (mit Änderungen aus Garmin "
                        "Connect, z. B. gekürzt)"), lambda: self._refetch(a.file_id),
                        "garmin-refetch")  # fmt: skip
        elif (aid := self._selected_no_track()) is not None:
            act = next((x for x in self.data.no_track if x.activity_id == aid), None)
            ui.label(act.name if act else "").classes(
                "text-xs truncate flex-1 min-w-0 pf-selection-label"
            )
            _button("open_in_full", "Details", lambda: open_activity(self.user, aid),
                    "garmin-activity-details")  # fmt: skip

    # ------------------------------------------------------------ actions

    async def _refetch(self, file_id: int) -> None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT garmin_activity_id FROM files WHERE id = ? AND owner_id = ? "
                "AND source = 'garmin'",
                (file_id, self.user.id),
            ).fetchone()
        if row is None or row[0] is None:
            ui.notify(tr("Keine Garmin-Aktivität (z. B. aus dem Export ohne ID)."), type="warning")
            return
        ui.notify(tr("Lade die Aktivität neu von Garmin …"))
        error = await self.garmin.refetch_activity(self.user.id, row[0])
        if error:  # title and type are updated even without a new track
            ui.notify(
                tr("Titel und Typ aktualisiert, die Strecke nicht: {0}", error), type="warning"
            )
        else:
            ui.notify(
                tr("Aktualisiert – so, wie sie jetzt in Garmin Connect ist."), type="positive"
            )
        self.map.refresh()

    def _hide_item(self, item_id: int, hidden: bool) -> None:
        target = Target(self.user.id, "item", str(item_id), "")  # own data: path irrelevant
        try:
            organise.update_hidden(self.db, self.user, target, hidden)
        except Forbidden as e:
            ui.notify(late(e), type="negative")

    def _series(self, series_id: int, **changes: object) -> bool:
        try:
            organise.update_series(self.db, self.user, series_id, **changes)  # type: ignore[arg-type]
        except (Forbidden, ValueError) as e:
            ui.notify(late(e), type="negative")
            return False
        return True

    async def sync(self) -> None:
        self.garmin.request_sync(self.user.id)
        ui.notify(tr("Synchronisation gestartet."))

    def replace_copy_dialog(self, item_id: int) -> None:
        """An activity copied into the library as GPX (the former "In Library übernehmen"):
        delete that copy and link the activity into the copy's folder instead. The Garmin
        activity itself is never touched."""
        assert self.data is not None
        activity = self.data.by_id[item_id]
        copy = organise.library_copy(self.db, self.user, item_id)
        if copy is None:
            ui.notify(
                tr(
                    "Die Bibliotheksdatei enthält noch andere Strecken (oder gehört nicht dir) – "
                    "bitte in der Bibliothek selbst aufräumen."
                ),
                type="warning",
            )
            return
        rel, folder = copy
        with (
            self.dialog_host,
            ui.dialog() as dialog,
            ui.card().classes("w-full max-w-md p-5 gap-3"),
        ):
            ui.label(tr("Kopie durch Verknüpfung ersetzen")).classes("text-lg font-medium")
            ui.label(
                tr(
                    "Die Datei „{0}“ wird aus der Bibliothek gelöscht (Notizen und Stil dieser "
                    "Kopie gehen mit). „{1}“ erscheint stattdessen als Verknüpfung im Ordner "
                    "„{2}“. Die Garmin-Aktivität selbst bleibt unverändert.",
                    rel,
                    activity.name,
                    folder or tr("Bibliothek"),
                )
            ).classes("text-sm")

            async def ok() -> None:
                root = get_settings().users_dir / self.user.username / "library"
                try:
                    await run.io_bound(ops.delete, root, [rel])
                except (ops.OpsError, PathError, OSError) as e:
                    ui.notify(tr("Löschen fehlgeschlagen: {0}", e), type="negative")
                    return
                await self.library.scan(self.user.id)
                try:
                    linked, _ = organise.link_garmin(self.db, self.user, [item_id], folder)
                except Forbidden as e:
                    ui.notify(late(e), type="negative")
                    return
                ui.notify(tr("Kopie gelöscht, Aktivität verknüpft.") if linked else
                          tr("Kopie gelöscht."), type="positive")  # fmt: skip
                _dismiss(dialog)

            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(tr("Abbrechen"), on_click=lambda: _dismiss(dialog)).props("flat")
                ui.button(tr("Ersetzen"), on_click=ok).props("color=negative").mark(
                    "garmin-replace-copy-ok"
                )
        dialog.open()

    def import_dialog(self) -> None:
        """Garmin's data export ("Export Your Data") into the Garmin store."""
        settings = get_settings()
        drop = self.garmin.import_dir(self.user.username)
        staging = settings.data_dir / "tmp" / f"garmin-upload-{uuid.uuid4().hex}"
        uploaded: list[str] = []
        state = {"started": False}
        max_bytes = settings.garmin_import_max_mb * 1024 * 1024
        with (
            ui.context.client.layout,
            ui.dialog() as dialog,
            ui.card().classes("w-full max-w-md p-5 gap-3"),
        ):
            ui.label(tr("Garmin-Export importieren")).classes("text-lg font-medium")
            ui.markdown(
                tr(
                    "Den Export von Garmin (*Konto → Datenverwaltung → Daten exportieren*) "
                    "hier hochladen – die ZIP-Datei so, wie Garmin sie schickt. Übernommen werden "
                    "nur Aktivitäten mit GPS; was schon da ist, wird übersprungen. Danach lädt der "
                    "Sync nur noch, was fehlt."
                )
            ).classes("text-sm")
            count = ui.label().classes("text-sm pf-muted").mark("garmin-import-count")

            async def handle(e: events.UploadEventArguments) -> None:
                if e.file.size() > max_bytes:
                    ui.notify(tr("„{0}“ ist zu groß.", e.file.name), type="negative")
                    return
                name = e.file.name.replace("/", "_").replace("\\", "_")
                if not name.lower().endswith((".zip", ".fit", ".json")):
                    ui.notify(
                        tr("„{0}“ ist keine ZIP-, FIT- oder JSON-Datei.", name), type="warning"
                    )
                    return
                staging.mkdir(parents=True, exist_ok=True)
                await e.file.save(staging / f"{len(uploaded)}-{name}")
                uploaded.append(name)
                count.text = tr("{0} Datei(en) bereit", len(uploaded))
                start.enable()

            ui.upload(
                on_upload=handle, multiple=True, auto_upload=True, max_file_size=max_bytes
            ).props("accept=.zip,.fit,.json flat bordered").classes("w-full").mark(
                "garmin-import-upload"
            )
            ui.label(
                tr(
                    "Sehr große Exporte lieber direkt auf den Server legen: in den Ordner {0} "
                    "(z. B. per Syncthing oder Netzlaufwerk) und dann „Aus dem Import-Ordner“.",
                    drop,
                )
            ).classes("text-xs pf-muted")

            def run_import(sources: list, cleanup: list) -> None:
                state["started"] = True
                self.garmin.request_import(self.user.id, sources, cleanup)
                ui.notify(tr("Import läuft – der Fortschritt steht unter „Garmin“."), type="info")
                dialog.close()

            def from_folder() -> None:
                if not drop.is_dir() or not any(drop.iterdir()):
                    drop.mkdir(parents=True, exist_ok=True)
                    ui.notify(tr("Der Import-Ordner {0} ist leer.", drop), type="warning")
                    return
                run_import([drop], [staging])

            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(tr("Abbrechen"), on_click=dialog.close).props("flat")
                ui.button(tr("Aus dem Import-Ordner"), on_click=from_folder).props(
                    "flat no-caps"
                ).mark("garmin-import-folder")
                start = ui.button(
                    tr("Importieren"), on_click=lambda: run_import([staging], [staging])
                ).mark("garmin-import-start")
                start.disable()

        def closed() -> None:
            dialog.delete()
            if not state["started"]:  # uploaded but not imported: nothing stays around
                shutil.rmtree(staging, ignore_errors=True)

        dialog.on("hide", closed)
        dialog.open()
