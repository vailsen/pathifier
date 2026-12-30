"""Navigation drawer content: own library, folders shared with me, smart folders; plus all
file operations, styles, visibility, sharing and export."""

import asyncio
import tempfile
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path, PurePosixPath
from urllib.parse import quote

from nicegui import background_tasks, events, run, ui

from app import prefs
from app.auth.groups import list_groups
from app.auth.users import User, list_users
from app.db import get_db
from app.i18n import SOURCE, current, late, tpl, tr
from app.ingest.symbols import SYMBOLS, map_symbol
from app.library import groups, ops, organise
from app.library.access import Perm, can_write, permission, shares_for, under
from app.library.organise import Forbidden, Target
from app.library.paths import PathError, parent_of
from app.library.service import ScanStatus, get_library_service
from app.library.styles import PALETTE, Resolver, Style, get_style, load_styles
from app.library.tree import (
    FILE_SORTS,
    FOLDER_SORTS,
    SHARED_PREFIX,
    NodeTarget,
    TreeData,
    build_tree,
)
from app.ui.components.map import OverviewMap
from app.ui.export_dialog import download_dialog
from app.ui.format import km as fmt_km
from app.ui.garmin_share import garmin_share_dialog
from app.ui.group import open_group, open_segment
from app.ui.menus import icon_item

ACCEPT = ".gpx,.kml,.kmz,.geojson,.json,.zip"
_ERRORS = (ops.OpsError, PathError, OSError, Forbidden, ValueError)
_PATTERN_LABELS = {"solid": "durchgezogen", "dash": "gestrichelt", "dot": "gepunktet"}

DRAG_TYPE = "text/x-pathifier"
# NB: Vue templates see no browser globals (document, window, setTimeout): reach them through
# the event (e.target.ownerDocument), else the handler throws and nothing is emitted
# icon + label, greyed with an eye-off marker when hidden. Files and folders can be dragged
# onto folders: drop moves, Ctrl/Alt + drop copies (into another user's library: always a copy)
_NODE_HEADER = """
<div class="row items-center no-wrap pf-node"
     :class="['pf-src-' + (props.node.src || 'lib'), { 'pf-node-hidden': props.node.hidden }]"
     :draggable="!!props.node.drag"
     @dragstart="(e) => { e.dataTransfer.setData('DRAG_TYPE', props.node.id);
                          e.dataTransfer.effectAllowed = 'copyMove';
                          const win = e.target.ownerDocument.defaultView;
                          win.setTimeout(() => win.document.body.classList.add('pf-dragging')); }"
     @dragend="(e) => e.target.ownerDocument.body.classList.remove('pf-dragging')"
     @dragover="(e) => { if (!props.node.drop) return; e.preventDefault();
                         e.dataTransfer.dropEffect = (e.ctrlKey || e.altKey) ? 'copy' : 'move';
                         e.currentTarget.classList.add('pf-drop-over'); }"
     @dragleave="(e) => e.currentTarget.classList.remove('pf-drop-over')"
     @drop="(e) => { if (!props.node.drop) return; e.preventDefault();
                     e.currentTarget.classList.remove('pf-drop-over');
                     e.currentTarget.ownerDocument.body.classList.remove('pf-dragging');
                     e.view.pfEmit(e, 'node_drop', { source: e.dataTransfer.getData('DRAG_TYPE'),
                                                     target: props.node.id,
                                                     copy: e.ctrlKey || e.altKey }); }">
  <q-icon :name="props.node.icon" :style="{ color: props.node.iconColor }" size="18px"
          class="q-mr-xs" />
  <span class="ellipsis"
        :class="{ 'pf-node-plan': props.node.plan, 'pf-node-dupe': props.node.dupe,
                  'pf-node-folder': props.node.folder, 'pf-node-special': props.node.special }"
  >{{ props.node.display || props.node.label }}</span>
  <q-icon v-if="props.node.dupe" name="warning" size="15px" class="q-ml-xs pf-dupe-icon">
    <q-tooltip>{{ props.node.dupe }}</q-tooltip>
  </q-icon>
  <q-icon v-if="props.node.plan" name="edit_road" size="14px" class="q-ml-xs pf-muted">
    <q-tooltip>Geplante Route (keine Aufzeichnung)</q-tooltip>
  </q-icon>
  <q-icon v-if="props.node.shared" name="group" size="14px" class="q-ml-xs pf-muted" />
  <q-icon v-if="props.node.link" name="watch" size="14px" class="q-ml-xs pf-muted">
    <q-tooltip>Garmin-Aktivität, hier verknüpft (keine Kopie)</q-tooltip>
  </q-icon>
  <q-icon v-if="props.node.hidden" name="visibility_off" size="14px" class="q-ml-xs pf-muted" />
  <span v-if="props.node.acts" class="pf-node-actions" @click.stop @mousedown.stop>
    <q-btn v-for="a in props.node.acts.split('')" :key="a" flat round dense size="xs"
           :class="'pf-node-act pf-node-act-' + a"
           :icon="a === 'h' ? (props.node.hidden ? 'visibility' : 'visibility_off')
                  : ({ s: 'palette', r: 'edit', c: 'content_copy', d: 'delete',
                       u: 'link_off', f: 'share' })[a]"
           :aria-label="a === 'h' ? (props.node.hidden ? 'Einblenden' : 'Ausblenden')
                        : ({ s: 'Stil', r: 'Umbenennen', c: 'Duplizieren', d: 'Löschen',
                             u: 'Verknüpfung entfernen', f: 'Freigabe ändern' })[a]"
           @click.stop="(e) => e.view.pfEmit(e, 'node_action', { id: props.node.id, action: a })">
      <q-tooltip>{{ a === 'h' ? (props.node.hidden ? 'Einblenden' : 'Ausblenden')
                    : ({ s: 'Stil', r: 'Umbenennen', c: 'Duplizieren', d: 'Löschen',
                         u: 'Verknüpfung entfernen', f: 'Freigabe ändern' })[a] }}
      </q-tooltip>
    </q-btn>
  </span>
</div>
""".replace("DRAG_TYPE", DRAG_TYPE)


def _symbol_select(none_label: str, value: str, **kwargs: object) -> ui.select:
    """Garmin symbol picker that shows each symbol's map glyph in front of its name."""
    # option values are indices (NiceGUI): 0 is "none", then the symbols in order
    glyphs = ",".join(f"'{g}'" for g in ["auto_awesome", *(s.glyph for s in SYMBOLS)])
    select = ui.select(
        {"": none_label, **{s.key: tr(s.label) for s in SYMBOLS}}, value=value, with_input=True,
        **kwargs,
    )  # fmt: skip
    select.add_slot("option", f"""
      <q-item v-bind="props.itemProps">
        <q-item-section avatar class="pf-symbol-avatar">
          <q-icon :name="[{glyphs}][props.opt.value]" />
        </q-item-section>
        <q-item-section><q-item-label>{{{{ props.opt.label }}}}</q-item-label></q-item-section>
      </q-item>""")  # fmt: skip
    return select


_ROOT_DRAGOVER = "(e) => { e.preventDefault(); e.currentTarget.classList.add('pf-drop-over'); }"
_ROOT_DRAGLEAVE = "(e) => e.currentTarget.classList.remove('pf-drop-over')"
_ROOT_DROP = (
    "(e) => { e.preventDefault(); e.currentTarget.classList.remove('pf-drop-over'); "
    "document.body.classList.remove('pf-dragging'); "
    "emit({ source: e.dataTransfer.getData('DRAG_TYPE'), copy: e.ctrlKey || e.altKey }); }"
).replace("DRAG_TYPE", DRAG_TYPE)


def _dismiss(dialog: ui.dialog) -> None:
    """Close and remove a one-off dialog (after the closing animation)."""
    dialog.close()

    async def remove() -> None:
        await asyncio.sleep(0.5)
        if not dialog.is_deleted:
            dialog.delete()

    background_tasks.create(remove(), name="dismiss-dialog")


def _icon_button(icon: str, tip: str, on_click: Callable, mark: str | None = None) -> ui.button:
    b = ui.button(icon=icon, on_click=on_click).props("flat round dense size=sm")
    b.classes("text-grey-8").tooltip(tip)
    if mark:
        b.mark(mark)
    return b


SHORTLIST = 5  # without favourites: this many of a sidebar list, the rest under "Alle …"


def _shortlist(entries: list, expanded: bool) -> list:
    """What a sidebar list shows: everything once expanded, else the favourites - or, without
    any, the first few."""
    if expanded:
        return list(entries)
    favorites = [e for e in entries if e.favorite]
    return favorites or list(entries[:SHORTLIST])


def _more_button(
    shown: int, total: int, expanded: bool, noun: str, toggle: Callable, mark: str
) -> None:
    if not expanded and shown >= total:
        return
    if current() != SOURCE:  # only German writes a noun with a capital inside a sentence
        noun = noun.lower()
    ui.button(
        tr("Weniger anzeigen") if expanded else tr("Alle {0} {1}", total, noun), on_click=toggle
    ).props("flat dense no-caps size=sm").classes("text-primary").mark(mark)


def _section(icon: str, title: str) -> ui.row:
    with ui.row().classes("w-full items-center no-wrap gap-0") as row:
        ui.icon(icon, size="xs").classes("pf-muted")
        ui.label(title).classes("pf-section-title ml-2")
        ui.space()
    return row


class LibraryPanel:
    def __init__(
        self, user: User, overview: OverviewMap, on_open: Callable[[int], object], *,
        below: ui.element | None = None,
    ) -> None:  # fmt: skip
        """``below``: where smart folders and groups go (under the Library/Garmin tabs);
        without it they follow the library tree."""
        self.user = user
        self.map = overview
        self.on_open = on_open
        self.db = get_db()
        self.service = get_library_service()
        self.selected: str | None = None
        self.ticked: list[str] = []
        self.data = TreeData(nodes=[])
        self.nodes_by_id: dict[str, dict] = {}
        self.owner_names: dict[int, str] = {user.id: user.username}

        # dialogs live here: the action bar that opens them is rebuilt on every change
        self.dialog_host = ui.element("div")
        with ui.column().classes("w-full gap-2 no-wrap") as host:
            with _section("folder", tr("Bibliothek")) as root_row:
                _icon_button(
                    "create_new_folder", tr("Neuer Ordner"), self.new_folder_dialog, "new-folder"
                )
                _icon_button(
                    "upload", tr("Dateien oder ZIP hochladen"), self.upload_dialog, "upload"
                )
                self._sort_button()
                self.multi = _icon_button("checklist", tr("Mehrfachauswahl"), self.toggle_multi)
                _icon_button("sync", tr("Neu einlesen"), self.rescan)

            self.progress_row = ui.row().classes("w-full items-center gap-2 no-wrap")
            with self.progress_row:
                self.progress = ui.linear_progress(value=0, show_value=False, size="4px")
                self.progress.classes("flex-1")
                self.progress_label = ui.label().classes("text-xs pf-muted")
            self.progress_row.set_visibility(False)

            self.conflict_box = ui.column().classes("w-full gap-1")
            # the selection's actions, right above the tree that holds it (own or shared)
            self.actions_home = ui.element("div").classes("w-full")
            with self.actions_home:
                self.actions = ui.row().classes(
                    "w-full items-center gap-0 no-wrap pf-selection-bar"
                )
                self.actions.mark("library-actions")
            self.actions.set_visibility(False)
            self.error_label = ui.label().classes("text-xs text-negative")
            self.error_label.set_visibility(False)

            self.empty = ui.label(
                tr("Noch keine Dateien. Über ⤒ hochladen oder per Syncthing ablegen.")
            )
            self.empty.classes("text-sm pf-muted")
            # while dragging: a clear target for the top level (e.g. out of an imported folder)
            self.root_zone = ui.element("div").classes("pf-root-dropzone").mark("root-dropzone")
            with self.root_zone:
                ui.icon("vertical_align_top", size="xs")
                ui.label(tr("Hier ablegen: oberste Ebene der Bibliothek"))
            self.tree = self._make_tree("library-tree")

            self.shared_box = ui.column().classes("w-full gap-1 mt-3")
            with self.shared_box:
                _section("folder_shared", tr("Geteilt"))
                ui.label(
                    tr("Was andere mit dir teilen und was du freigibst – antippen für die Aktionen")
                ).classes("text-xs pf-muted -mt-1")
                self.actions_shared = ui.element("div").classes("w-full")
                self.shared_tree = self._make_tree("shared-tree")

            with below if below is not None else host, ui.column().classes("w-full gap-1 mt-3"):
                _section("filter_alt", tr("Smart Folders"))
                self.smart_box = ui.column().classes("w-full gap-0")

            with below if below is not None else host, ui.column().classes("w-full gap-1 mt-3"):
                _section("repeat", tr("Gruppen & Abschnitte"))
                self.groups_box = ui.column().classes("w-full gap-0")

        # dropping onto the "Bibliothek" heading: into the top level of the own library
        root_row.classes("pf-drop-root")
        root_row.on("dragover", js_handler=_ROOT_DRAGOVER)
        root_row.on("dragleave", js_handler=_ROOT_DRAGLEAVE)
        root_row.on("drop", self.on_root_drop, js_handler=_ROOT_DROP)
        self.root_zone.on("dragover", js_handler=_ROOT_DRAGOVER)
        self.root_zone.on("dragleave", js_handler=_ROOT_DRAGLEAVE)
        self.root_zone.on("drop", self.on_root_drop, js_handler=_ROOT_DROP)
        for tree in (self.tree, self.shared_tree):
            tree.on("node_drop", self.on_drop)
            tree.on("node_action", self.on_node_action)
        self._render_section_toggle()
        self.map.sources_changed.append(self._render_section_toggle)
        self.service.changed.subscribe(self._on_changed)
        self.service.progress.subscribe(self._on_progress)
        self.map.on("save-filter", lambda e: self.save_smart_dialog(e.args.get("filter") or {}))
        self.reload()

    def _render_section_toggle(self) -> None:
        """The library switched off on the map (visibility card in the filter): the trees fade;
        each item keeps its own visibility."""
        # library and planned routes separately: a node greys when all it holds is off (src)
        lib_off, plans_off = self.map.source_hidden("library"), self.map.source_hidden("plans")
        for tree in (self.tree, self.shared_tree):
            tree.classes(**{"add" if lib_off else "remove": "pf-lib-off"})
            tree.classes(**{"add" if plans_off else "remove": "pf-plans-off"})

    def _make_tree(self, mark: str) -> ui.tree:
        tree = ui.tree([], node_key="id", label_key="label", on_select=self.on_select)
        tree.classes("w-full text-sm").props("dense no-transition selected-color=primary").mark(
            mark
        )
        tree.add_slot("default-header", tpl(_NODE_HEADER))
        tree.on_tick(self.on_tick)
        tree._props["ticked"] = []
        tree._props["tick-strategy"] = "none"  # checkboxes only in multi-select mode
        return tree

    def _sort_button(self) -> None:
        with self.db.connect() as conn:
            self.sort = prefs.tree_sort(conn, self.user.id)
        with _icon_button("sort", tr("Sortieren"), lambda: None, "tree-sort"):
            with ui.menu().props("anchor='bottom right' self='top right'"):
                with ui.column().classes("gap-1 p-3"):
                    ui.label(tr("Dateien")).classes("pf-section-title")
                    ui.radio({k: tr(v) for k, v in FILE_SORTS.items()}, value=self.sort.files,
                             on_change=lambda e: self.set_sort(files=e.value)).props(
                        "dense").classes("text-sm").mark("sort-files")  # fmt: skip
                    ui.label(tr("Ordner")).classes("pf-section-title mt-2")
                    ui.radio({k: tr(v) for k, v in FOLDER_SORTS.items()}, value=self.sort.folders,
                             on_change=lambda e: self.set_sort(folders=e.value)).props(
                        "dense").classes("text-sm").mark("sort-folders")  # fmt: skip

    def set_sort(self, **changes: str) -> None:
        """Change and remember (per user) how the trees are sorted."""
        self.sort = replace(self.sort, **changes)
        with self.db.transaction() as conn:
            prefs.set_tree_sort(conn, self.user.id, self.sort)
        self.reload()

    # ------------------------------------------------------------ data

    def reload(self) -> None:
        with self.db.connect() as conn:
            self.data = build_tree(conn, self.user.id, self.sort)
            for row in conn.execute("SELECT id, username FROM users"):
                self.owner_names[row["id"]] = row["username"]
        item_ids = [t.item_id for t in self.data.targets.values() if t.item_id is not None]
        with self.db.connect() as conn:
            self.poi_ids = {
                r[0]
                for chunk in range(0, len(item_ids), 500)
                for r in conn.execute(
                    "SELECT id FROM items WHERE kind = 'poi' AND id IN "
                    f"({','.join('?' * len(item_ids[chunk : chunk + 500]))})",
                    item_ids[chunk : chunk + 500],
                )
            }
        self.nodes_by_id = {}
        stack = [*self.data.nodes, *self.data.shared]
        while stack:
            n = stack.pop()
            self.nodes_by_id[n["id"]] = n
            target = self.data.targets.get(n["id"])
            if target is not None:
                n["acts"] = self._quick_actions(target)
            stack.extend(n.get("children", []))
        for tree, nodes in ((self.tree, self.data.nodes), (self.shared_tree, self.data.shared)):
            tree._props["nodes"] = nodes
            tree.set_visibility(bool(nodes))  # no Quasar "no nodes" label next to ours
            tree.update()
        self.empty.set_visibility(not self.data.nodes)
        self.shared_box.set_visibility(bool(self.data.shared))
        if self.selected and self.selected not in self.data.targets:
            self.selected = None
        self._render_conflicts()
        self._render_actions()
        self._render_smart_folders()
        self._render_groups()

    def _on_changed(self, owner_id: int, _revision: int) -> None:
        visible = {self.user.id, *(t.owner_id for t in self.data.targets.values())}
        if owner_id not in visible:
            # a new share can make a new owner visible (the owner emits the ACL change)
            with self.db.connect() as conn:
                if not any(s.owner_id == owner_id for s in shares_for(conn, self.user.id)):
                    return
        self.reload()
        self.map.refresh()

    def _on_progress(self, owner_id: int, status: ScanStatus) -> None:
        if owner_id != self.user.id:
            return
        busy = status.running and status.total > 0
        self.progress_row.set_visibility(busy)
        if busy:
            self.progress.value = status.done / status.total
            self.progress_label.text = f"{status.done}/{status.total}"

    async def rescan(self) -> None:
        await self.service.scan(self.user.id)
        ui.notify(tr("Bibliothek neu eingelesen."))

    # ------------------------------------------------------------ selection

    def on_select(self, e: events.ValueChangeEventArguments) -> None:
        self.selected = e.value
        other = self.shared_tree if e.sender is self.tree else self.tree
        if e.value and other._props.get("selected"):  # one selection across both trees
            other._props["selected"] = None
            other.update()
        self._render_actions()
        target = self.data.targets.get(e.value or "")
        if target and target.item_id is not None:
            self.map.fly_to(target.item_id)
        elif target is not None:  # a folder or a file with several items: show all of it
            self.map.fit_items(self._node_items(e.value))

    def _node_items(self, node: str) -> list[int]:
        """The items a tree node stands for: itself, or everything below it (incl. links)."""
        target = self.data.targets.get(node)
        if target is None:
            return []
        if target.item_id is not None:
            return [target.item_id]
        ids = [i for i, anc in self.data.ancestors.items() if node in anc]
        if target.kind == "folder" and target.owner_id == self.user.id:
            ids += [t.item_id for t in self.data.targets.values()
                    if t.kind == "link" and t.item_id is not None
                    and under(target.rel_path, t.rel_path)]  # fmt: skip
        return ids

    def focus_selection(self, selection: list[tuple[str, NodeTarget]]) -> None:
        """Only the selected tours/folders on the map ("Alle zeigen" on the map goes back)."""
        ids = list(dict.fromkeys(i for node, _ in selection for i in self._node_items(node)))
        if not ids:
            ui.notify(tr("Darin ist nichts, das die Karte zeigen kann."), type="warning")
            return
        if len(selection) == 1:
            node = self.nodes_by_id.get(selection[0][0], {})
            label = node.get("display") or node.get("label") or tr("Auswahl")
        else:
            label = tr("{0} ausgewählt", len(selection))
        self.map.focus(ids, label)

    def on_tick(self, _: events.ValueChangeEventArguments) -> None:
        ticked = [
            *(self.tree._props.get("ticked") or []),
            *(self.shared_tree._props.get("ticked") or []),
        ]
        self.ticked = [t for t in ticked if t in self.data.targets]
        self._render_actions()

    def reveal(self, item_id: int | None) -> bool:
        """Map selection -> tree: expand the path and highlight the node. False if the tree
        does not hold the item."""
        node = self.data.item_nodes.get(item_id) if item_id is not None else None
        if node is None:
            self.clear_selection()
            return False
        tree = self.shared_tree if node.startswith(SHARED_PREFIX) else self.tree
        tree.expand(self.data.ancestors.get(item_id, []))
        self.selected = node
        tree._props["selected"] = node
        tree.update()
        self._render_actions()
        # a long tree: scroll the selected node into view
        ui.run_javascript(
            f"setTimeout(() => getHtmlElement({tree.id})?.querySelector('.q-tree__node--selected')"
            "?.scrollIntoView({block: 'nearest', behavior: 'smooth'}), 200)"
        )
        return True

    def clear_selection(self) -> None:
        if self.selected is None:
            return
        self.selected = None
        for tree in (self.tree, self.shared_tree):
            if tree._props.get("selected") is not None:
                tree._props["selected"] = None
                tree.update()
        self._render_actions()

    def toggle_multi(self) -> None:
        on = self.tree._props.get("tick-strategy") == "none"
        for tree in (self.tree, self.shared_tree):
            tree._props["tick-strategy"] = "strict" if on else "none"
            if not on:
                tree._props["ticked"] = []
            tree.update()
        self.multi.props(f"color={'primary' if on else 'grey-8'}")
        if not on:
            self.ticked = []
        self._render_actions()

    def _selection(self) -> list[tuple[str, NodeTarget]]:
        keys = self.ticked or ([self.selected] if self.selected else [])
        return [(k, self.data.targets[k]) for k in keys if k in self.data.targets]

    def _target_folder(self) -> tuple[int, str]:
        """(owner, folder) for new files/folders: the selection's folder, else the own root."""
        target = self.data.targets.get(self.selected or "")
        if target is None or not can_write(target.perm):
            return self.user.id, ""
        folder = (
            target.rel_path if target.kind in ("folder", "link") else parent_of(target.rel_path)
        )
        return target.owner_id, folder

    def _root(self, owner_id: int) -> Path:
        return self.service.root_for(self.owner_names[owner_id])

    def _perm(self, owner: int, rel: str) -> Perm | None:
        if owner == self.user.id:
            return "owner"
        with self.db.connect() as conn:
            return permission(shares_for(conn, self.user.id), self.user.id, owner, rel)

    def _render_actions(self) -> None:
        self.actions.clear()
        selection = self._selection()
        self.actions.set_visibility(bool(selection))
        error = self.data.errors.get(self.selected or "") if len(selection) == 1 else None
        self.error_label.text = tr("Fehler: {0}", error) if error else ""
        self.error_label.set_visibility(bool(error))
        if not selection:
            return
        targets = [t for _, t in selection]
        single = targets[0] if len(targets) == 1 else None
        writable = all(can_write(t.perm) for t in targets)
        same_owner = len({t.owner_id for t in targets}) == 1
        links = [t for t in targets if t.kind == "link"]
        direct = [t for t in links if t.share_root]  # Garmin activities shared directly
        links = [t for t in links if not t.share_root]
        paths = [t for t in targets if t.kind not in ("item", "link")]
        hidden = all(self.nodes_by_id.get(k, {}).get("hidden") for k, _ in selection)
        in_shared = all(k.startswith(SHARED_PREFIX) for k, _ in selection)
        host = self.actions_shared if in_shared else self.actions_home
        if self.actions.parent_slot is None or self.actions.parent_slot.parent is not host:
            self.actions.move(host)
        with self.actions:
            if single:
                node = self.nodes_by_id.get(selection[0][0], {})
                label = node.get("display") or node.get("label", "")
                ui.label(label).classes("text-xs truncate flex-1 min-w-0 pf-selection-label")
            else:
                ui.label(tr("{0} ausgewählt", len(targets))).classes(
                    "text-xs flex-1 min-w-0 pf-selection-label"
                )
            if single and single.item_id is not None:
                _icon_button("open_in_full", "Details", lambda: self.on_open(single.item_id),
                             "action-details")  # fmt: skip
                if single.owner_id == self.user.id:
                    with self.db.connect() as conn:
                        group = groups.group_of(conn, self.user.id, single.item_id)
                    if group:
                        _icon_button("repeat", tr(
                            "Gruppe „{0}“ ({1} Touren)",
                            group.name,
                            group.count,
                        ),
                                     lambda g=group, i=single.item_id: self.open_group(g.id, i),
                                     "action-group")  # fmt: skip
            _icon_button(
                "visibility" if hidden else "visibility_off",
                tr("Einblenden") if hidden else tr("Ausblenden"),
                lambda: self.set_hidden(targets, not hidden),
                "action-hide",
            )
            _icon_button("filter_center_focus", tr("Nur das auf der Karte zeigen"),
                         lambda: self.focus_selection(selection), "action-focus")  # fmt: skip
            if single and writable:
                _icon_button(
                    "palette", tr("Stil"), lambda: self.style_dialog(single), "action-style"
                )
            if single and single.kind == "link":
                _icon_button("download", tr("Herunterladen (GPX oder Garmin-Strecke)"),
                             lambda: download_dialog(single.item_id or 0),
                             "action-download")  # fmt: skip
            elif single and single.kind != "item":
                _icon_button("download", tr("Herunterladen"), lambda: self.download(single),
                             "action-download")  # fmt: skip
            if (
                links
                and len(links) == len(targets)
                and all(t.owner_id == self.user.id for t in links)
            ):
                _icon_button("link_off",
                             tr("Verknüpfung entfernen (die Aktivität bleibt bei Garmin)"),
                             lambda: self.unlink(links), "action-unlink")  # fmt: skip
            if single and single in direct and single.perm == "owner":
                _icon_button("share", tr("Freigabe ändern"),
                             lambda: garmin_share_dialog(self.db, self.user, [single.item_id or 0],
                                                         label), "action-share")  # fmt: skip
            if single and single.kind in ("folder", "file") and single.perm == "owner":
                _icon_button("share", tr("Freigeben"), lambda: self.share_dialog(single),
                             "action-share")  # fmt: skip
            if single and single.kind not in ("item", "link") and writable and single.rel_path:
                _icon_button("edit", tr("Umbenennen"), lambda: self.rename_dialog(single),
                             "action-rename")  # fmt: skip
            acts = self._quick_actions(single) if single else ""
            if "c" in acts:
                _icon_button("add_location_alt", tr("POI duplizieren"),
                             lambda: self.duplicate_poi(single), "action-duplicate")  # fmt: skip
            items = [t for t in targets if t.kind == "item"]
            if (
                items
                and len(items) == len(targets)
                and all("d" in self._quick_actions(t) for t in items)
            ):
                if all(t.rel_path.lower().endswith(".gpx") for t in items) and same_owner:
                    _icon_button("call_split", tr("Als eigene Datei herauslösen"),
                                 lambda: self.extract_dialog(items), "action-extract")  # fmt: skip
                b = _icon_button(
                    "delete", tr("Aus der Datei löschen"), lambda: self.delete_item_dialog(items),
                    "action-delete-item",
                )  # fmt: skip
                b.props("color=negative").classes(remove="text-grey-8")
            # files/folders only: a selection with single elements just offers hiding/deleting
            copyable = [t for t in paths if t.rel_path] if not items and not links else []
            if copyable and len(copyable) == len(paths) and same_owner:
                _icon_button("content_copy", tr("Kopieren"), lambda: self.copy_dialog(paths),
                             "action-copy")  # fmt: skip
            # the root of a share is not movable/deletable for the recipient
            movable = [t for t in paths if t.rel_path and (t.perm == "owner" or not t.share_root)]
            movable = movable if not items and not links else []
            if movable and len(movable) == len(paths) and writable and same_owner:
                _icon_button("drive_file_move", tr("Verschieben"), lambda: self.move_dialog(paths),
                             "action-move")  # fmt: skip
                b = _icon_button(
                    "delete", tr("Löschen"), lambda: self.delete_dialog(paths), "action-delete"
                )
                b.props("color=negative").classes(remove="text-grey-8")
            _icon_button("close", tr("Auswahl aufheben"), self.drop_selection, "action-close")

    def drop_selection(self) -> None:
        if self.ticked:
            self.toggle_multi()  # off: clears the ticks
        else:
            self.clear_selection()

    def _quick_actions(self, t: NodeTarget) -> str:
        """Buttons next to a node on hover: h(ide), s(tyle), r(ename), c(opy a POI), d(elete).
        An item inside a multi-item file can be deleted from a GPX file (rewritten)."""
        writable = can_write(t.perm)
        if t.kind == "link":  # a linked Garmin activity: never renamed or deleted from here
            if t.share_root:  # shared directly: nothing to unlink, the share can be changed
                return "hsf" if t.owner_id == self.user.id else "h"
            return "hsu" if t.owner_id == self.user.id else "h"  # others': only via a share
        acts = "h" + ("s" if writable else "")
        if t.kind != "item" and writable and t.rel_path:
            acts += "r"
        if t.item_id in self.poi_ids:
            acts += "c"
        if t.kind == "item":
            if writable and t.rel_path.lower().endswith(".gpx"):
                acts += "d"
        elif writable and t.rel_path and (t.perm == "owner" or not t.share_root):
            acts += "d"
        if t.share_root and t.perm == "owner" and t.kind in ("folder", "file"):
            acts += "f"  # the own share at the top of "Geteilt": who it is shared with
        return acts

    def on_node_action(self, e: events.GenericEventArguments) -> None:
        args = e.args if isinstance(e.args, dict) else {}
        key = str(args.get("id", ""))
        target = self.data.targets.get(key)
        action = args.get("action")
        if target is None or action not in self._quick_actions(target):
            return
        if action == "h":
            self.set_hidden([target], not self.nodes_by_id.get(key, {}).get("hidden"))
        elif action == "s":
            self.style_dialog(target)
        elif action == "r":
            self.rename_dialog(target)
        elif action == "c":
            self.duplicate_poi(target)
        elif action == "u":
            self.unlink([target])
        elif action == "f" and target.kind == "link":
            node = self.nodes_by_id.get(key, {})
            garmin_share_dialog(self.db, self.user, [target.item_id or 0],
                                node.get("display") or node.get("label", ""))  # fmt: skip
        elif action == "f":
            self.share_dialog(target)
        elif action == "d" and target.kind == "item":
            self.delete_item_dialog([target])
        elif action == "d":
            self.delete_dialog([target])

    def duplicate_poi(self, target: NodeTarget) -> None:
        """A copy of a POI: same or another file/folder, optionally another spot."""
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT name, lat, lon, icon, description FROM items WHERE id = ?",
                (target.item_id,),
            ).fetchone()
        if row is None or row["lat"] is None:
            return
        self.save_place_dialog(
            {"name": row["name"] or tr("Punkt"), "lat": row["lat"], "lon": row["lon"],
             "sym": row["icon"], "detail": row["description"] or "",
             "folder": f"{target.owner_id}:{parent_of(target.rel_path)}"},
            duplicate=True,
        )  # fmt: skip

    def delete_item_dialog(self, targets: list[NodeTarget]) -> None:
        """Delete elements (POIs, tracks) from GPX files with several elements."""
        with self.db.connect() as conn:
            sql = "SELECT name, idx_in_file, file_id FROM items WHERE id = ?"
            found = [(t, conn.execute(sql, (t.item_id,)).fetchone()) for t in targets]
        rows = [(t, r) for t, r in found if r is not None]
        if not rows:
            return
        with (
            ui.context.client.layout,
            ui.dialog() as dialog,
            ui.card().classes("w-full max-w-sm p-5 gap-4"),
        ):
            if len(rows) == 1:
                t, r = rows[0]
                ui.label(tr("„{0}“ löschen?", r["name"] or tr("Ohne Titel"))).classes(
                    "text-lg font-medium"
                )
                where = tr("aus „{0}“", PurePosixPath(t.rel_path).name)
            else:
                ui.label(tr("{0} Elemente löschen?", len(rows))).classes("text-lg font-medium")
                where = tr("aus ihren Dateien")
            ui.label(
                tr("Wird {0} entfernt; die übrigen Elemente der Dateien bleiben.", where)
            ).classes("text-sm pf-muted")

            async def ok() -> None:
                if not all(can_write(self._perm(t.owner_id, t.rel_path)) for t, _ in rows):
                    ui.notify(tr("Keine Schreibrechte (mehr)."), type="negative")
                    return
                # from the end of each file, so the positions of the rest stay valid
                for t, r in sorted(rows, key=lambda tr: (tr[1]["file_id"], -tr[1]["idx_in_file"])):
                    try:
                        await run.io_bound(ops.remove_gpx_item, self._root(t.owner_id),
                                           t.rel_path, r["idx_in_file"])  # fmt: skip
                    except _ERRORS as e:
                        ui.notify(late(e), type="negative")
                        break
                    organise.item_removed(self.db, t.owner_id, r["file_id"], r["idx_in_file"])
                for owner in {t.owner_id for t, _ in rows}:
                    await self.service.scan(owner)
                self.selected = None
                self.ticked = []
                dialog.close()
                ui.notify(tr("Gelöscht."), type="positive")
                self.map.refresh()

            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(tr("Abbrechen"), on_click=dialog.close).props("flat")
                ui.button(tr("Löschen"), on_click=ok).props("color=negative").mark("item-delete-ok")
        dialog.on("hide", dialog.delete)
        dialog.open()

    def unlink(self, targets: list[NodeTarget]) -> None:
        for t in targets:
            if t.kind == "link" and t.item_id is not None:
                organise.unlink_garmin(self.db, self.user, t.item_id, t.rel_path)
        self.selected = None
        self.ticked = []
        ui.notify(tr("Verknüpfung entfernt – die Aktivität bleibt im Garmin-Bereich."))

    @staticmethod
    def _as_target(t: NodeTarget) -> Target:
        if t.kind == "link":  # the activity itself (access: ``item_permission``)
            return Target(t.owner_id, "item", str(t.item_id), "")
        if t.kind == "folder":
            return Target(t.owner_id, "folder", t.rel_path, t.rel_path)
        if t.kind == "item":
            return Target(t.owner_id, "item", str(t.item_id), t.rel_path)
        return Target(t.owner_id, "file", str(t.file_id), t.rel_path)

    # ------------------------------------------------------------ conflicts

    def _render_conflicts(self) -> None:
        self.conflict_box.clear()
        if not self.data.conflicts:
            return
        with (
            self.conflict_box,
            ui.expansion(tr("{0} Sync-Konflikt(e)", len(self.data.conflicts)), icon="sync_problem")
            .classes("w-full text-sm bg-orange-1 rounded-borders")
            .props("dense"),
        ):
            ui.label(
                tr("Syncthing hat abweichende Versionen abgelegt. Sie werden nicht importiert.")
            )
            for rel in self.data.conflicts:
                with ui.row().classes("w-full items-center no-wrap gap-1"):
                    ui.label(PurePosixPath(rel).name).classes("text-xs truncate flex-1").tooltip(
                        rel
                    )
                    _icon_button(
                        "done",
                        tr("Als eigene Datei behalten"),
                        lambda r=rel: self._run(self.user.id, ops.keep_conflict, r),
                    )
                    _icon_button(
                        "delete",
                        tr("Konfliktkopie löschen"),
                        lambda r=rel: self._run(self.user.id, ops.delete, [r]),
                    )

    # ------------------------------------------------------------ smart folders

    # ------------------------------------------------------------ groups and segments

    GROUPS_SHOWN = SHORTLIST

    groups_expanded = False  # "Alle … Gruppen" stays open across reloads until collapsed
    groups_show_hidden = False  # hidden groups are left out of the list unless asked for
    segments_expanded = False  # "Alle … Abschnitte"
    smart_expanded = False  # "Alle … Smart Folders"

    def _render_groups(self, show_all: bool | None = None) -> None:
        if show_all is not None:
            self.groups_expanded = show_all
        show_all = self.groups_expanded
        self.groups_box.clear()
        with self.db.connect() as conn:
            every = groups.list_groups(conn, self.user.id)
            segments = groups.list_segments(conn, self.user.id)
        hidden_n = sum(g.hidden for g in every)
        rows = every if self.groups_show_hidden else [g for g in every if not g.hidden]
        with self.groups_box:
            if not every and not segments:
                ui.label(
                    tr(
                        "Ähnliche Touren (z. B. der Arbeitsweg) werden automatisch gruppiert, "
                        "sobald es mindestens drei davon gibt."
                    )
                ).classes("text-xs pf-muted")
            for g in _shortlist(rows, show_all):
                gid = g.id
                with ui.row().classes("w-full items-center no-wrap gap-0 pf-side-row") as row:
                    b = ui.button(f"{g.name} · {g.count}",
                                  icon="call_merge" if g.parts else "repeat",
                                  on_click=lambda g=gid: self.open_group(g, None))  # fmt: skip
                    b.props("flat dense no-caps align=left").classes(
                        "flex-1 min-w-0 text-grey-9 pf-group-btn"
                    ).mark(f"group-{gid}")
                    if g.parts:
                        b.tooltip(tr("Zusammengeführt aus {0} Gruppen", g.parts + 1))
                    if g.hidden:
                        b.classes("pf-node-hidden")
                    self._star("group", g)
                    with (
                        ui.button(icon="more_vert")
                        .props("flat round dense size=sm")
                        .classes("text-grey-7")
                        .mark(f"group-menu-{gid}"),
                        ui.menu(),
                    ):
                        icon_item(tr("Auf der Karte zeigen"), "zoom_in_map",
                                  lambda g=gid: self.map.run_method("fitGroup", g))  # fmt: skip
                        icon_item(tr("Nur diese Gruppe zeigen"), "filter_center_focus",
                                  lambda g=gid, n=g.name: self.map.focus_group(g, n)
                                  ).mark(f"group-focus-{gid}")  # fmt: skip
                        icon_item(
                            tr("Umbenennen"),
                            "edit",
                            lambda g=gid, n=g.name: self._rename_group(g, n),
                        ).mark(f"group-rename-{gid}")
                        hide_label = tr("Einblenden") if g.hidden else tr("Ausblenden")
                        icon_item(
                            hide_label,
                            "visibility" if g.hidden else "visibility_off",
                            lambda g=gid, h=g.hidden: self._hide_group(g, not h),
                        ).mark(f"group-hide-{gid}")
                        if len(every) > 1:
                            icon_item(
                                tr("Zusammenführen mit …"),
                                "merge",
                                lambda g=gid, n=g.name: self._merge_group(g, n, every),
                            ).mark(f"group-merge-{gid}")
                        if g.parts:
                            icon_item(
                                tr("Zusammenführung aufheben"),
                                "call_split",
                                lambda g=gid: self._unmerge_group(g),
                            ).mark(f"group-unmerge-{gid}")
                # hovering highlights the group on the map - in the browser, no server round trip
                map_js = f"getElement({self.map.id})"
                row.on("mouseenter", js_handler=f"() => {map_js}.hoverGroup({gid})")
                row.on("mouseleave", js_handler=f"() => {map_js}.hoverGroup(null)")
            with ui.row().classes("w-full items-center gap-0"):
                _more_button(len(_shortlist(rows, show_all)), len(rows), show_all, tr("Gruppen"),
                             lambda: self._render_groups(not show_all), "groups-more")  # fmt: skip
                if hidden_n:

                    def flip() -> None:
                        self.groups_show_hidden = not self.groups_show_hidden
                        self._render_groups()

                    label = (
                        tr("Ausgeblendete verbergen")
                        if self.groups_show_hidden
                        else tr("{0} ausgeblendete zeigen", hidden_n)
                    )
                    ui.button(label, icon="visibility_off", on_click=flip).props(
                        "flat dense no-caps size=sm"
                    ).classes("text-grey-7").mark("groups-hidden")
            seg_all = self.segments_expanded
            for seg in _shortlist(segments, seg_all):
                with ui.row().classes("w-full items-center no-wrap gap-0 pf-side-row"):
                    ui.button(
                        f"{seg.name} · {fmt_km(seg.distance_m)}",
                        icon="flag",
                        on_click=lambda sid=seg.id: self.open_segment(sid),
                    ).props("flat dense no-caps align=left").classes(
                        "flex-1 min-w-0 text-grey-9 pf-group-btn"
                    ).mark(f"segment-{seg.id}")
                    self._star("segment", seg)

            def flip_segments() -> None:
                self.segments_expanded = not self.segments_expanded
                self._render_groups()

            _more_button(len(_shortlist(segments, seg_all)), len(segments), seg_all,
                         tr("Abschnitte"),
                         flip_segments, "segments-more")  # fmt: skip

    def _star(self, kind: str, entry) -> None:
        """The favourite star of a group, segment or smart folder (``entry.favorite``)."""
        on = entry.favorite
        b = ui.button(icon="star" if on else "star_border",
                      on_click=lambda: self._favorite(kind, entry.id, not on))  # fmt: skip
        b.props("flat round dense size=sm").classes("pf-fav-on" if on else "pf-fav-off")
        b.mark(f"{kind}-fav-{entry.id}")
        b.tooltip(
            tr("Aus den Favoriten nehmen") if on else tr("Favorit: immer in der Liste zeigen")
        )

    def _favorite(self, kind: str, key: int, on: bool) -> None:
        """Star a group, segment or smart folder: favourites are what the sidebar lists."""
        if kind == "group":
            groups.set_group_favorite(self.db, self.user, key, on)
        elif kind == "segment":
            groups.set_segment_favorite(self.db, self.user, key, on)
        else:
            organise.set_smart_favorite(self.db, self.user.id, key, on)
        if kind == "smart":
            self._render_smart_folders()
        else:
            self._render_groups()

    def save_place_dialog(self, place: dict, *, duplicate: bool = False) -> None:
        """A place from the search (or a copy of a POI) as a POI: into a new GPX file or an
        existing one. ``place`` may carry ``folder`` ("<owner>:<folder>") and ``sym``."""
        folders = self._writable_folders()
        start = place.get("folder") if place.get("folder") in folders else next(iter(folders))
        with (
            ui.context.client.layout,
            ui.dialog() as dialog,
            ui.card().classes("w-full max-w-md p-5 gap-3"),
        ):
            ui.label(tr("POI duplizieren") if duplicate else tr("Als POI speichern")).classes(
                "text-lg font-medium"
            )
            name = ui.input("Name", value=place.get("name") or tr("Neuer Punkt")).classes("w-full")
            if not place.get("name"):  # a point picked on the map: name it right away
                name.props("autofocus").on("focus", js_handler="(e) => e.target.select()")
            name.mark("place-name")
            coords = None
            if duplicate:  # the copy may go to another spot, too
                coords = ui.input(tr("Koordinaten (Breite, Länge)"),
                                  value=f"{place['lat']:.6f}, {place['lon']:.6f}")  # fmt: skip
                coords.classes("w-full").mark("place-coords")
            folder = ui.select(folders, value=start, label=tr("Ordner"),
                               with_input=True).classes("w-full").mark("place-folder")  # fmt: skip
            target = ui.select({"": tr("Neue Datei")}, value="", label=tr("Datei")).classes(
                "w-full"
            )
            target.mark("place-file")

            def files_in(key: str) -> dict[str, str]:
                owner, _, rel = key.partition(":")
                with self.db.connect() as conn:
                    rows = conn.execute(
                        "SELECT rel_path FROM files WHERE owner_id = ? AND source = 'library' "
                        "AND format = 'gpx' AND status = 'ok' ORDER BY rel_path",
                        (int(owner),),
                    ).fetchall()
                return {
                    "": tr("Neue Datei"),
                    **{r[0]: PurePosixPath(r[0]).name for r in rows if parent_of(r[0]) == rel},
                }

            def refresh_files() -> None:
                target.options = files_in(str(folder.value))
                target.value = ""
                target.update()

            folder.on_value_change(lambda _: refresh_files())
            refresh_files()
            sym_start = place.get("sym") if place.get("sym") in {s.key for s in SYMBOLS} else ""
            symbol = _symbol_select(
                tr("wie der Ordner bzw. automatisch"), sym_start, label=tr("Symbol")
            )
            symbol.classes("w-full").mark("place-symbol")
            ui.label(place.get("detail") or "").classes("text-xs pf-muted")

            async def ok() -> None:
                owner, _, rel = str(folder.value).partition(":")
                owner_id = int(owner)
                if owner_id != self.user.id and not can_write(self._perm(owner_id, rel)):
                    ui.notify(tr("Keine Schreibrechte für diesen Ordner."), type="negative")
                    return
                if symbol.value:
                    sym = symbol.value
                else:  # the folder's POI symbol applies by itself; else a guess from the place
                    with self.db.connect() as conn:
                        inherited = (
                            Resolver(load_styles(conn, {owner_id}), {})
                            .folder_style(owner_id, rel)
                            .icon
                        )
                    sym = None if inherited else map_symbol(place.get("kind"), name.value)
                lat, lon = float(place["lat"]), float(place["lon"])
                if coords is not None:
                    try:
                        parts = str(coords.value).replace(";", ",").split(",")
                        lat, lon = (float(v) for v in parts)
                        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                            raise ValueError
                    except ValueError:
                        ui.notify(tr("Koordinaten als „Breite, Länge“ angeben, z. B. 47.5, 11.2."),
                                  type="warning")  # fmt: skip
                        return
                try:
                    written = await run.io_bound(
                        ops.add_waypoint, self._root(owner_id), rel, target.value or None,
                        name.value or "", lat, lon, sym,
                        place.get("detail") or None,
                    )  # fmt: skip
                except _ERRORS as e:
                    ui.notify(late(e), type="negative")
                    return
                await self.service.scan(owner_id)
                dialog.close()
                ui.notify(tr("Gespeichert in „{0}“.", written), type="positive")
                self.map.refresh()

            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(tr("Abbrechen"), on_click=dialog.close).props("flat")
                ui.button(tr("Speichern"), on_click=ok).mark("place-save")
        dialog.on("hide", dialog.delete)
        dialog.open()

    def _rename_group(self, series_id: int, current: str) -> None:
        with (
            ui.context.client.layout,
            ui.dialog() as dialog,
            ui.card().classes("w-full max-w-sm p-5 gap-4"),
        ):
            ui.label(tr("Gruppe umbenennen")).classes("text-lg font-medium")
            name = ui.input("Name", value=current).props("autofocus").classes("w-full")
            name.mark("group-rename-name")

            def ok() -> None:
                try:
                    organise.update_series(self.db, self.user, series_id, name=name.value or "")
                except (ValueError, Forbidden) as e:
                    ui.notify(late(e), type="warning")
                    return
                dialog.close()
                self._render_groups()

            name.on("keydown.enter", ok)
            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(tr("Abbrechen"), on_click=dialog.close).props("flat")
                ui.button(tr("Umbenennen"), on_click=ok).mark("group-rename-ok")
        dialog.on("hide", dialog.delete)
        dialog.open()

    def _merge_group(self, series_id: int, name: str, every: list[groups.Group]) -> None:
        others = {g.id: f"{g.name} · {g.count}" for g in every if g.id != series_id}
        with (
            ui.context.client.layout,
            ui.dialog() as dialog,
            ui.card().classes("w-full max-w-md p-5 gap-4"),
        ):
            ui.label(tr("Gruppen zusammenführen")).classes("text-lg font-medium")
            ui.label(
                tr(
                    "Die gewählte Gruppe wird Teil von „{0}“ (der Name bleibt). Neue Touren "
                    "beider Strecken landen dann automatisch in der zusammengeführten Gruppe; "
                    "über das Menü lässt sich das wieder aufheben.",
                    name,
                )
            ).classes("text-sm pf-muted")
            target = ui.select(others, label=tr("Zusammenführen mit"), with_input=True)
            target.classes("w-full").mark("group-merge-target")

            def ok() -> None:
                if target.value is None:
                    ui.notify(tr("Bitte eine Gruppe wählen."), type="warning")
                    return
                try:
                    organise.merge_series(self.db, self.user, series_id, int(target.value))
                except (ValueError, Forbidden) as e:
                    ui.notify(late(e), type="warning")
                    return
                dialog.close()
                ui.notify(tr("Gruppen zusammengeführt."), type="positive")
                self._group_changed()

            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(tr("Abbrechen"), on_click=dialog.close).props("flat")
                ui.button(tr("Zusammenführen"), icon="call_merge", on_click=ok).mark(
                    "group-merge-ok"
                )
        dialog.on("hide", dialog.delete)
        dialog.open()

    def _unmerge_group(self, series_id: int) -> None:
        try:
            organise.unmerge_series(self.db, self.user, series_id)
        except Forbidden as e:
            ui.notify(late(e), type="negative")
            return
        ui.notify(tr("Zusammenführung aufgehoben."))
        self._group_changed()

    def _hide_group(self, series_id: int, hidden: bool) -> None:
        try:
            organise.update_series(self.db, self.user, series_id, hidden=hidden)
        except Forbidden as e:
            ui.notify(late(e), type="negative")
            return
        self._render_groups()

    def _group_changed(self) -> None:
        self.reload()
        self.map.refresh()

    async def open_group(self, series_id: int, focus: int | None) -> None:
        self.map.run_method("fitGroup", series_id)  # the map behind shows where it is
        await open_group(self.user, series_id, focus=focus, on_open=self.on_open,
                         on_changed=self._group_changed)  # fmt: skip

    async def open_segment(self, segment_id: int) -> None:
        await open_segment(self.user, segment_id, on_open=self.on_open,
                           on_changed=self._group_changed)  # fmt: skip

    def _render_smart_folders(self) -> None:
        self.smart_box.clear()
        folders = organise.list_smart_folders(self.db, self.user.id)
        with self.smart_box:
            if not folders:
                ui.label(
                    tr("Filter auf der Karte setzen und „Als Smart Folder speichern“ wählen.")
                ).classes("text-xs pf-muted")
            expanded = self.smart_expanded
            for sf in _shortlist(folders, expanded):
                with ui.row().classes("w-full items-center no-wrap gap-0 pf-side-row"):
                    b = ui.button(
                        sf.name, icon=sf.icon, on_click=lambda f=sf: self.map.apply_filter(f.filter)
                    )
                    b.props("flat dense no-caps align=left").classes(
                        "flex-1 min-w-0 text-grey-9 pf-group-btn"
                    ).mark(f"smart-{sf.id}")
                    self._star("smart", sf)
                    with (
                        ui.button(icon="more_vert")
                        .props("flat round dense size=sm")
                        .classes("text-grey-7")
                    ):
                        with ui.menu():
                            icon_item(tr("Umbenennen"), "edit", lambda f=sf: self._rename_smart(f))
                            icon_item(tr("Löschen"), "delete", lambda f=sf: self._delete_smart(f),
                                      negative=True)  # fmt: skip

            def flip() -> None:
                self.smart_expanded = not self.smart_expanded
                self._render_smart_folders()

            shown = len(_shortlist(folders, expanded))
            _more_button(shown, len(folders), expanded, tr("Smart Folders"), flip, "smart-more")

    def save_smart_dialog(self, filter_: dict) -> None:
        async def save(name: str) -> bool:
            try:
                organise.save_smart_folder(self.db, self.user.id, name, filter_)
            except ValueError as e:
                ui.notify(late(e), type="negative")
                return False
            ui.notify(tr("Smart Folder gespeichert."), type="positive")
            self._render_smart_folders()
            return True

        self._name_dialog(tr("Als Smart Folder speichern"), "", tr("Speichern"), save)

    def _rename_smart(self, sf: organise.SmartFolder) -> None:
        async def save(name: str) -> bool:
            try:
                organise.rename_smart_folder(self.db, self.user.id, sf.id, name)
            except ValueError as e:
                ui.notify(late(e), type="negative")
                return False
            self._render_smart_folders()
            return True

        self._name_dialog(tr("Smart Folder umbenennen"), sf.name, tr("Umbenennen"), save)

    def _delete_smart(self, sf: organise.SmartFolder) -> None:
        organise.delete_smart_folder(self.db, self.user.id, sf.id)
        self._render_smart_folders()
        ui.notify(tr("„{0}“ gelöscht.", sf.name))

    # ------------------------------------------------------------ operations

    async def _run(
        self,
        owner_id: int,
        func: Callable,
        *args: object,
        success: str | None = None,
        paths: tuple[str, ...] = ("",),
    ) -> object:
        """Run a file operation in ``owner_id``'s library. For someone else's library the write
        permission on every affected path is checked again right now (ACLs may have changed
        since the tree was built)."""
        foreign = owner_id != self.user.id
        if foreign and not all(can_write(self._perm(owner_id, p)) for p in paths):
            ui.notify(tr("Keine Schreibrechte (mehr) für diesen Ordner."), type="negative")
            self.reload()
            return None
        try:
            result = await run.io_bound(func, self._root(owner_id), *args)
        except _ERRORS as e:
            ui.notify(late(e), type="negative")
            return None
        await self.service.scan(owner_id)
        if success:
            ui.notify(success, type="positive")
        return result if result is not None else True

    def _name_dialog(self, title: str, value: str, action: str, on_ok: Callable) -> None:
        with (
            self.dialog_host,
            ui.dialog() as dialog,
            ui.card().classes("w-full max-w-sm p-5 gap-4"),
        ):
            ui.label(title).classes("text-lg font-medium")
            name = (
                ui.input("Name", value=value)
                .props("autofocus")
                .classes("w-full")
                .mark("name-input")
            )

            async def ok() -> None:
                if await on_ok(name.value):
                    _dismiss(dialog)

            name.on("keydown.enter", ok)
            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(tr("Abbrechen"), on_click=lambda: _dismiss(dialog)).props("flat")
                ui.button(action, on_click=ok).mark("name-ok")
        dialog.open()

    def new_folder_dialog(self) -> None:
        owner, parent = self._target_folder()
        where = tr(" in „{0}“", PurePosixPath(parent).name) if parent else ""

        async def create(name: str) -> object:
            return await self._run(
                owner,
                ops.create_folder,
                parent,
                name,
                success=tr("Ordner angelegt."),
                paths=(parent,),
            )

        self._name_dialog(tr("Neuer Ordner{0}", where), "", tr("Anlegen"), create)

    def rename_dialog(self, target: NodeTarget) -> None:
        async def ok(name: str) -> bool:
            new = await self._run(
                target.owner_id, ops.rename, target.rel_path, name, paths=(target.rel_path,)
            )
            if not new:
                return False
            if target.kind == "folder":
                organise.folder_renamed(self.db, target.owner_id, target.rel_path, str(new))
                await self.service.scan(target.owner_id)
            ui.notify(tr("Umbenannt."), type="positive")
            return True

        # files: only the name - the extension (.gpx …) stays as it is
        current = PurePosixPath(target.rel_path)
        shown = current.name if target.kind == "folder" else current.stem
        self._name_dialog(tr("Umbenennen"), shown, tr("Umbenennen"), ok)

    # ------------------------------------------------------------ drag and drop

    def _dragged(self, source_id: str) -> list[NodeTarget]:
        """The dragged node, or all ticked nodes if it is one of them (multi-select)."""
        source = self.data.targets.get(source_id)
        if source is None or source.kind in ("item", "link") or not source.rel_path:
            return []
        if source_id in self.ticked:
            group = [self.data.targets[t] for t in self.ticked
                     if t in self.data.targets and self.data.targets[t].kind != "item"]  # fmt: skip
            if all(t.owner_id == source.owner_id and t.rel_path for t in group):
                return group
        return [source]

    async def on_drop(self, e: events.GenericEventArguments) -> None:
        args = e.args if isinstance(e.args, dict) else {}
        dest = self.data.targets.get(str(args.get("target", "")))
        if dest is None or dest.kind != "folder":
            return
        await self._drop(str(args.get("source", "")), dest.owner_id, dest.rel_path,
                         bool(args.get("copy")))  # fmt: skip

    async def on_root_drop(self, e: events.GenericEventArguments) -> None:
        args = e.args if isinstance(e.args, dict) else {}
        await self._drop(str(args.get("source", "")), self.user.id, "", bool(args.get("copy")))

    async def _drop(self, source_id: str, dst_owner: int, dst_folder: str, copy: bool) -> None:
        if source_id.startswith(("l:", "gi:")):  # a Garmin activity: link it (no copy)
            await self._drop_garmin(source_id, dst_owner, dst_folder, copy)
            return
        source = self.data.targets.get(source_id)
        if source is not None and source.kind == "item":  # an element out of a GPX file
            items = [source]
            if source_id in self.ticked:
                ticked = [self.data.targets.get(t) for t in self.ticked]
                items = [t for t in ticked if t is not None and t.kind == "item"]
            await self.extract(items, dst_owner, dst_folder)
            return
        sources = self._dragged(source_id)
        if not sources:
            return
        src = sources[0]
        if any(t.kind == "folder" and t.owner_id == dst_owner and under(t.rel_path, dst_folder)
               for t in sources):  # fmt: skip
            ui.notify(tr("Ein Ordner kann nicht in sich selbst abgelegt werden."), type="warning")
            return
        if src.owner_id != dst_owner or copy:
            # into someone else's library (or out of it): always a copy, never a move
            await self.copy_to(sources, dst_owner, dst_folder)
            return
        if all(parent_of(t.rel_path) == dst_folder for t in sources):
            return  # dropped where it already is
        movable = all(can_write(t.perm) and (t.perm == "owner" or not t.share_root)
                      for t in sources)  # fmt: skip
        if not movable:
            ui.notify(
                tr("Keine Schreibrechte zum Verschieben – mit Strg/⌥ wird kopiert."), type="warning"
            )
            return
        await self.move_to(sources, dst_folder)

    async def extract(self, items: list[NodeTarget], dst_owner: int, dst_folder: str) -> None:
        """Elements of GPX files with several elements -> a GPX file of their own each in
        ``dst_folder`` (same library). Notes, style, type and visibility come along."""
        if any(t.owner_id != dst_owner for t in items):
            ui.notify(tr("Herauslösen geht nur innerhalb derselben Bibliothek."), type="warning")
            return
        if not all(can_write(self._perm(t.owner_id, t.rel_path)) for t in items) or not can_write(
            self._perm(dst_owner, dst_folder)
        ):
            ui.notify(tr("Keine Schreibrechte."), type="negative")
            return
        with self.db.connect() as conn:
            sql = "SELECT idx_in_file FROM items WHERE id = ?"
            rows = [(t, conn.execute(sql, (t.item_id,)).fetchone()) for t in items]
        rows = [(t, r[0]) for t, r in rows if r is not None]
        done: list[tuple[str, dict]] = []
        # from the end of each file, so the positions of the rest stay valid
        for t, idx in sorted(rows, key=lambda tr: (tr[0].file_id or 0, -tr[1])):
            meta = organise.item_metadata(self.db, t.owner_id, t.item_id or 0)
            try:
                new_rel = await run.io_bound(ops.extract_gpx_item, self._root(t.owner_id),
                                             t.rel_path, idx, dst_folder)  # fmt: skip
            except _ERRORS as e:
                ui.notify(late(e), type="negative")
                break
            organise.item_removed(self.db, t.owner_id, t.file_id or 0, idx)
            done.append((new_rel, meta))
        if not done:
            return
        await self.service.scan(dst_owner)
        for new_rel, meta in done:
            organise.apply_item_metadata(self.db, dst_owner, new_rel, meta)
        self.selected = None
        self.ticked = []
        n = len(done)
        ui.notify(
            tr("{0} Element{1} als eigene Datei abgelegt.", n, "e" if n > 1 else ""),
            type="positive",
        )

    def extract_dialog(self, items: list[NodeTarget]) -> None:
        owner = items[0].owner_id
        start = parent_of(items[0].rel_path)
        with self.db.connect() as conn:
            folders = {"": tr("Bibliothek (oberste Ebene)")} | {
                r[0]: r[0]
                for r in conn.execute(
                    "SELECT rel_path FROM folders WHERE owner_id = ? ORDER BY rel_path", (owner,)
                )
            }
        with (
            ui.context.client.layout,
            ui.dialog() as dialog,
            ui.card().classes("w-full max-w-md p-5 gap-3"),
        ):
            n = len(items)
            ui.label(tr("Als eigene Datei herauslösen")).classes("text-lg font-medium")
            ui.label(
                tr(
                    "{0} aus der Datei genommen und als eigene GPX-Datei abgelegt – Notizen, "
                    "Stil und Typ bleiben.",
                    tr("Das Element wird") if n == 1 else tr("Die {0} Elemente werden", n),
                )
            ).classes("text-sm pf-muted -mt-2")
            target = ui.select(folders, value=start if start in folders else "",
                               with_input=True, label=tr("Ordner"))  # fmt: skip
            target.classes("w-full").mark("extract-target")

            async def ok() -> None:
                dialog.close()
                await self.extract(items, owner, target.value or "")

            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(tr("Abbrechen"), on_click=dialog.close).props("flat")
                ui.button(tr("Herauslösen"), icon="call_split", on_click=ok).mark("extract-ok")
        dialog.on("hide", dialog.delete)
        dialog.open()

    async def _drop_garmin(self, source_id: str, dst_owner: int, dst_folder: str,
                           copy: bool) -> None:  # fmt: skip
        if dst_owner != self.user.id:
            ui.notify(tr("Garmin-Aktivitäten sind privat – nur in die eigene Bibliothek."),
                      type="warning")  # fmt: skip
            return
        try:
            if source_id.startswith("l:"):
                link = self.data.targets.get(source_id)
                if link is None or link.item_id is None:
                    return
                if copy:  # Ctrl/Alt: one more link, the old one stays
                    organise.link_garmin(self.db, self.user, [link.item_id], dst_folder)
                else:
                    organise.move_garmin_link(self.db, self.user, link.item_id, link.rel_path,
                                              dst_folder)  # fmt: skip
            else:
                linked, _ = organise.link_garmin(
                    self.db, self.user, [int(source_id[3:])], dst_folder
                )
                if not linked:
                    ui.notify(tr("Schon verknüpft – oder die Aktivität liegt bereits als Kopie in "
                              "der Bibliothek."), type="warning")  # fmt: skip
                    return
                ui.notify(tr("Verknüpft."), type="positive")
        except Forbidden as e:
            ui.notify(late(e), type="negative")

    def _writable_folders(self) -> dict[str, str]:
        """Copy targets: the own library and folders others share with write access.
        Keys are "<owner>:<folder>"."""
        options = {f"{self.user.id}:": tr("Meine Bibliothek")}
        foreign: dict[str, str] = {}
        with self.db.connect() as conn:
            for (f,) in conn.execute(
                "SELECT rel_path FROM folders WHERE owner_id = ? ORDER BY rel_path",
                (self.user.id,),
            ):
                options[f"{self.user.id}:{f}"] = tr("Meine Bibliothek / {0}", f)
            for s in shares_for(conn, self.user.id):
                if s.kind != "folder" or not can_write(s.perm):
                    continue
                owner = self.owner_names.get(s.owner_id, "?")
                if s.path == "":
                    foreign[f"{s.owner_id}:"] = tr("Bibliothek · {0}", owner)
                for (f,) in conn.execute(
                    "SELECT rel_path FROM folders WHERE owner_id = ?", (s.owner_id,)
                ):
                    if under(s.path, f):
                        foreign[f"{s.owner_id}:{f}"] = f"{f} · {owner}"
        options.update(dict(sorted(foreign.items(), key=lambda kv: kv[1].casefold())))
        return options

    async def copy_to(self, targets: list[NodeTarget], dst_owner: int, dst_folder: str) -> bool:
        """Copy into a folder the user may write to; notes, types and styles come along."""
        src_owner = targets[0].owner_id
        rels = [t.rel_path for t in targets]
        if src_owner != self.user.id and not all(self._perm(src_owner, r) for r in rels):
            ui.notify(tr("Kein Zugriff (mehr) auf die Quelle."), type="negative")
            self.reload()
            return False
        if dst_owner != self.user.id and not can_write(self._perm(dst_owner, dst_folder)):
            ui.notify(tr("Keine Schreibrechte (mehr) für den Zielordner."), type="negative")
            self.reload()
            return False
        try:
            pairs = await run.io_bound(
                ops.copy, self._root(src_owner), rels, self._root(dst_owner), dst_folder
            )
        except _ERRORS as e:
            ui.notify(late(e), type="negative")
            return False
        await self.service.scan(dst_owner)
        await run.io_bound(organise.copy_metadata, self.db, self.user, src_owner, dst_owner, pairs)
        where = PurePosixPath(dst_folder).name or tr("Bibliothek")
        n = len(targets)
        done = tr("Kopiert") if n == 1 else tr("{0} Elemente kopiert", n)
        ui.notify(tr("{0} nach „{1}“.", done, where),
                  type="positive")  # fmt: skip
        self.map.refresh()
        return True

    async def move_to(self, targets: list[NodeTarget], dst_folder: str) -> bool:
        owner = targets[0].owner_id
        rels = [t.rel_path for t in targets]
        moved = await self._run(owner, ops.move, rels, dst_folder, paths=(*rels, dst_folder))
        if not moved:
            return False
        for t, new in zip(targets, moved, strict=True):
            if t.kind == "folder" and new != t.rel_path:
                organise.folder_renamed(self.db, owner, t.rel_path, new)
        await self.service.scan(owner)
        ui.notify(tr("Verschoben."), type="positive")
        return True

    def copy_dialog(self, targets: list[NodeTarget]) -> None:
        options = self._writable_folders()
        with (
            self.dialog_host,
            ui.dialog() as dialog,
            ui.card().classes("w-full max-w-md p-5 gap-4"),
        ):
            n = len(targets)
            what = (
                tr("„{0}“", PurePosixPath(targets[0].rel_path).name)
                if n == 1
                else tr(
                    "{0} Elemente",
                    n,
                )
            )
            ui.label(tr("{0} kopieren nach", what)).classes("text-lg font-medium")
            target = ui.select(options, value=next(iter(options)), with_input=True)
            target.classes("w-full").mark("copy-target")
            ui.label(
                tr(
                    "Notizen, Typ und Stil werden mitkopiert. Freigaben nicht – die Kopie ist "
                    "zunächst privat."
                )
            ).classes("text-sm pf-muted")

            async def ok() -> None:
                owner, _, folder = str(target.value).partition(":")
                if await self.copy_to(targets, int(owner), folder):
                    _dismiss(dialog)

            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(tr("Abbrechen"), on_click=lambda: _dismiss(dialog)).props("flat")
                ui.button(tr("Kopieren"), on_click=ok).mark("copy-ok")
        dialog.open()

    def move_dialog(self, targets: list[NodeTarget]) -> None:
        owner = targets[0].owner_id
        rels = [t.rel_path for t in targets]
        with self.db.connect() as conn:
            folders = sorted(
                r[0]
                for r in conn.execute("SELECT rel_path FROM folders WHERE owner_id = ?", (owner,))
            )
        options: dict[str, str] = {}
        if owner == self.user.id:
            options[""] = tr("Bibliothek (oberste Ebene)")
        for f in folders:
            if can_write(self._perm(owner, f)) and not any(
                f == r or f.startswith(r + "/") for r in rels
            ):
                options[f] = f
        with (
            self.dialog_host,
            ui.dialog() as dialog,
            ui.card().classes("w-full max-w-md p-5 gap-4"),
        ):
            ui.label(tr("{0} Element(e) verschieben nach", len(rels))).classes(
                "text-lg font-medium"
            )
            target = ui.select(options, value=next(iter(options), None), with_input=True)
            target.classes("w-full").mark("move-target")

            async def ok() -> None:
                if target.value is not None and await self.move_to(targets, target.value):
                    _dismiss(dialog)

            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(tr("Abbrechen"), on_click=lambda: _dismiss(dialog)).props("flat")
                ui.button(tr("Verschieben"), on_click=ok).mark("move-ok")
        dialog.open()

    def delete_dialog(self, targets: list[NodeTarget]) -> None:
        owner = targets[0].owner_id
        rels = [t.rel_path for t in targets]
        label = (
            tr("„{0}“", PurePosixPath(rels[0]).name)
            if len(rels) == 1
            else tr(
                "{0} Elemente",
                len(rels),
            )
        )
        with (
            self.dialog_host,
            ui.dialog() as dialog,
            ui.card().classes("w-full max-w-sm p-5 gap-4"),
        ):
            ui.label(tr("{0} löschen?", label)).classes("text-lg font-medium")
            ui.label(
                tr(
                    "Die Dateien werden von der Festplatte gelöscht (bei Syncthing auch auf den "
                    "anderen Geräten). Ordner werden mit Inhalt gelöscht."
                )
            ).classes("text-sm pf-muted")

            async def ok() -> None:
                if await self._run(owner, ops.delete, rels, paths=tuple(rels)):
                    for t in targets:
                        if t.kind == "folder":
                            organise.folder_deleted(self.db, owner, t.rel_path)
                    ui.notify(tr("Gelöscht."), type="positive")
                    self.selected = None
                    self.ticked = []
                    _dismiss(dialog)

            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(tr("Abbrechen"), on_click=lambda: _dismiss(dialog)).props("flat")
                ui.button(tr("Löschen"), on_click=ok).props("color=negative").mark("delete-ok")
        dialog.open()

    def set_hidden(self, targets: list[NodeTarget], hidden: bool) -> None:
        try:
            for t in targets:
                organise.update_hidden(self.db, self.user, self._as_target(t), hidden)
        except Forbidden as e:
            ui.notify(late(e), type="negative")
            return
        ui.notify(tr("Ausgeblendet.") if hidden else tr("Eingeblendet."))

    def download(self, target: NodeTarget) -> None:
        if target.kind == "folder":
            ui.download.from_url(
                f"/api/export/folder?owner={target.owner_id}&path={quote(target.rel_path)}"
            )
        elif target.file_id is not None:
            ui.download.from_url(f"/api/export/file/{target.file_id}")

    def style_dialog(self, node: NodeTarget) -> None:
        target = self._as_target(node)
        with self.db.connect() as conn:
            current = get_style(conn, target.owner_id, target.kind, target.ref)
        state: dict[str, str | None] = {"color": current.color}
        what = {
            "folder": tr("Ordner – gilt für alles darin"),
            "file": tr("Datei"),
            "item": tr("Element"),
        }

        with (
            self.dialog_host,
            ui.dialog() as dialog,
            ui.card().classes("w-full max-w-md p-5 gap-4"),
        ):
            ui.label(tr("Stil")).classes("text-lg font-medium")
            ui.label(what[target.kind]).classes("text-sm pf-muted -mt-3")

            ui.label(tr("Farbe")).classes("text-sm font-medium")
            swatches = ui.row().classes("gap-2")

            def render_swatches() -> None:
                swatches.clear()
                with swatches:
                    b = ui.button(icon="format_color_reset", on_click=lambda: pick(None))
                    b.props("round dense flat").tooltip(tr("Erben (Typfarbe)")).mark(
                        "color-inherit"
                    )
                    if state["color"] is None:
                        b.props("color=primary")
                    for c in PALETTE:
                        sw = ui.button(on_click=lambda c=c: pick(c)).props("round dense unelevated")
                        sw.style(f"background:{c} !important; width:28px; height:28px").mark(
                            f"color-{c}"
                        )
                        if state["color"] == c:
                            sw.props("icon=check text-color=white")

            def pick(color: str | None) -> None:
                state["color"] = color
                render_swatches()

            render_swatches()

            ui.label(tr("Linienmuster")).classes("text-sm font-medium")
            pattern = ui.toggle(
                {"": tr("erben"), **{k: tr(v) for k, v in _PATTERN_LABELS.items()}},
                value=current.pattern or "",
            )
            pattern.props("no-caps dense unelevated toggle-color=primary").mark("style-pattern")

            ui.label(tr("Symbol für POIs (Garmin)")).classes("text-sm font-medium")
            icons = _symbol_select(tr("erben / aus Datei"), current.icon or "")
            icons.classes("w-full").mark("style-icon")

            async def save() -> None:
                style = Style(state["color"], pattern.value or None, icons.value or None)
                try:
                    await run.io_bound(organise.update_style, self.db, self.user, target, style)
                except Forbidden as e:
                    ui.notify(late(e), type="negative")
                    return
                ui.notify(tr("Stil gespeichert."), type="positive")
                _dismiss(dialog)

            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(tr("Abbrechen"), on_click=lambda: _dismiss(dialog)).props("flat")
                ui.button(tr("Speichern"), on_click=save).mark("style-ok")
        dialog.open()

    def share_dialog(self, node: NodeTarget) -> None:
        kind = node.kind
        ref = node.rel_path if kind == "folder" else str(node.file_id)
        name = PurePosixPath(node.rel_path).name or tr("Bibliothek")
        grantees: dict[str, str] = {}
        for u in list_users(self.db):
            if u.id != self.user.id and u.is_active:
                grantees[f"user:{u.id}"] = u.username
        for g in list_groups(self.db):
            grantees[f"group:{g.id}"] = tr("Gruppe: {0}", g.name)

        with (
            self.dialog_host,
            ui.dialog() as dialog,
            ui.card().classes("w-full max-w-md p-5 gap-4"),
        ):
            ui.label(tr("Freigeben")).classes("text-lg font-medium")
            what = tr("mit allen Unterordnern ") if kind == "folder" else ""
            ui.label(tr(
                "„{0}“ {1}für andere freigeben. Es erscheint bei allen unter „Geteilt“.",
                name,
                what,
            )).classes("text-sm pf-muted -mt-2")  # fmt: skip
            entries = ui.column().classes("w-full gap-1")

            def change(grantee: str, perm: str | None) -> None:
                gkind, gid = grantee.split(":")
                try:
                    organise.set_share(self.db, self.user, kind, ref, gkind, int(gid), perm)
                except (Forbidden, ValueError) as e:
                    ui.notify(late(e), type="negative")
                    return
                render()

            def render() -> None:
                entries.clear()
                with entries:
                    shares = organise.list_shares(self.db, self.user.id, kind, ref)
                    if not shares:
                        ui.label(tr("Noch nicht freigegeben.")).classes("text-sm pf-muted")
                    for sh in shares:
                        key = f"{sh.grantee_kind}:{sh.grantee_id}"
                        with ui.row().classes("w-full items-center no-wrap gap-2"):
                            ui.icon("group" if sh.grantee_kind == "group" else "person", size="xs")
                            ui.label(sh.name).classes("flex-1 truncate")
                            toggle = ui.toggle(
                                {"r": tr("Lesen"), "rw": tr("Schreiben")}, value=sh.perm,
                                on_change=lambda e, k=key: change(k, e.value),
                            )  # fmt: skip
                            toggle.props("dense no-caps unelevated toggle-color=primary")
                            _icon_button(
                                "close", tr("Freigabe entfernen"), lambda k=key: change(k, None)
                            )

            render()
            if grantees:
                # picking a person or group shares right away (no extra button to miss)
                def pick(e: events.ValueChangeEventArguments) -> None:
                    if not e.value:
                        return
                    change(e.value, perm.value)
                    ui.notify(
                        tr("Freigegeben für {0}.", grantees.get(e.value, "?")), type="positive"
                    )
                    who.set_value(None)

                with ui.row().classes("w-full items-center no-wrap gap-2"):
                    perm = ui.toggle({"r": tr("Lesen"), "rw": tr("Schreiben")}, value="r")
                    perm.props("dense no-caps unelevated toggle-color=primary")
                    who = ui.select(grantees, label=tr("Freigeben für …"), with_input=True,
                                    on_change=pick)  # fmt: skip
                    who.classes("flex-1").mark("share-grantee")
                if kind == "folder":
                    ui.label(
                        tr(
                            "Mit dem Ordner werden auch die darin verknüpften Garmin-Aktivitäten "
                            "freigegeben (nur lesend)."
                        )
                    ).classes("text-xs pf-muted -mt-2")
            else:
                ui.label(tr("Es gibt noch keine anderen Benutzer.")).classes("text-sm pf-muted")
            with ui.row().classes("w-full justify-end"):
                ui.button(tr("Fertig"), on_click=lambda: _dismiss(dialog)).props("flat")
        dialog.open()

    def upload_dialog(self) -> None:
        owner, folder = self._target_folder()
        max_bytes = self.service.settings.max_upload_mb * 1024 * 1024
        root = self._root(owner)

        async def handle(e: events.UploadEventArguments) -> None:
            name = e.file.name
            if owner != self.user.id and not can_write(self._perm(owner, folder)):
                ui.notify(tr("Keine Schreibrechte (mehr) für diesen Ordner."), type="negative")
                return
            if e.file.size() > max_bytes:  # the client-side limit is only a convenience
                ui.notify(tr("{0}: Datei zu groß.", name), type="negative")
                return
            try:
                if name.lower().endswith(".zip"):
                    with tempfile.TemporaryDirectory() as tmp:
                        path = Path(tmp) / "upload.zip"
                        await e.file.save(path)
                        written = await run.io_bound(ops.import_zip, root, folder, path)
                else:
                    data = await e.file.read()
                    written = await run.io_bound(ops.save_upload, root, folder, name, data)
            except _ERRORS as err:
                ui.notify(f"{name}: {err}", type="negative")
                return
            ui.notify(tr("{0}: {1} Datei(en) übernommen.", name, len(written)), type="positive")
            self.service.request_scan(owner)

        where = folder or tr("Bibliothek (oberste Ebene)")
        if owner != self.user.id:
            where += f" · {self.owner_names[owner]}"
        with (
            self.dialog_host,
            ui.dialog() as dialog,
            ui.card().classes("w-full max-w-md p-5 gap-3"),
        ):
            ui.label(tr("Hochladen")).classes("text-lg font-medium")
            ui.label(tr("Ziel: {0}", where)).classes("text-sm pf-muted")
            ui.upload(
                on_upload=handle, multiple=True, auto_upload=True, max_file_size=max_bytes,
                on_rejected=lambda: ui.notify(tr("Datei zu groß."), type="negative"),
            ).props(f'accept="{ACCEPT}" flat bordered').classes("w-full")  # fmt: skip
            ui.label(tr("GPX, KML, KMZ, GeoJSON – oder ein ZIP mit Ordnerstruktur.")).classes(
                "text-xs pf-muted"
            )
            with ui.row().classes("w-full justify-end"):
                ui.button(tr("Fertig"), on_click=lambda: _dismiss(dialog)).props("flat")
        dialog.open()
