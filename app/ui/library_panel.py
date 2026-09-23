"""Library tree in the navigation drawer: folders, files, items and the file operations."""

import asyncio
import tempfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath

from nicegui import background_tasks, events, run, ui

from app.auth.users import User
from app.db import get_db
from app.library import ops
from app.library.paths import PathError, parent_of
from app.library.service import ScanStatus, get_library_service
from app.library.tree import TreeData, build_tree
from app.ui.components.map import OverviewMap

ACCEPT = ".gpx,.kml,.kmz,.geojson,.json,.zip"
_ERRORS = (ops.OpsError, PathError, OSError)


def _dismiss(dialog: ui.dialog) -> None:
    """Close and remove a one-off dialog (after the closing animation)."""
    dialog.close()

    async def remove() -> None:
        await asyncio.sleep(0.5)
        if not dialog.is_deleted:
            dialog.delete()

    background_tasks.create(remove(), name="dismiss-dialog")


class LibraryPanel:
    def __init__(self, user: User, overview: OverviewMap, on_open: Callable[[int], object]) -> None:
        self.user = user
        self.map = overview
        self.on_open = on_open
        self.service = get_library_service()
        self.root = self.service.root_for(user.username)
        self.selected: str | None = None
        self.ticked: list[str] = []
        self.data = TreeData(nodes=[])

        with ui.column().classes("w-full gap-2 no-wrap"):
            with ui.row().classes("w-full items-center no-wrap gap-0"):
                ui.icon("folder", size="xs").classes("pf-muted")
                ui.label("Bibliothek").classes("pf-section-title ml-2")
                ui.space()
                ui.button(icon="create_new_folder", on_click=self.new_folder_dialog).props(
                    "flat round dense"
                ).classes("text-grey-8").tooltip("Neuer Ordner").mark("new-folder")
                ui.button(icon="upload", on_click=self.upload_dialog).props(
                    "flat round dense"
                ).classes("text-grey-8").tooltip("Dateien oder ZIP hochladen").mark("upload")
                self.multi = (
                    ui.button(icon="checklist", on_click=self.toggle_multi)
                    .props("flat round dense")
                    .classes("text-grey-8")
                    .tooltip("Mehrfachauswahl")
                )
                ui.button(icon="sync", on_click=self.rescan).props("flat round dense").classes(
                    "text-grey-8"
                ).tooltip("Neu einlesen")

            self.progress_row = ui.row().classes("w-full items-center gap-2 no-wrap")
            with self.progress_row:
                self.progress = ui.linear_progress(value=0, show_value=False, size="4px").classes(
                    "flex-1"
                )
                self.progress_label = ui.label().classes("text-xs pf-muted")
            self.progress_row.set_visibility(False)

            self.conflict_box = ui.column().classes("w-full gap-1")
            self.actions = ui.row().classes("w-full items-center gap-1 no-wrap")
            self.actions.set_visibility(False)
            self.error_label = ui.label().classes("text-xs text-negative")
            self.error_label.set_visibility(False)

            self.empty = ui.label(
                "Noch keine Dateien. Über ⤒ hochladen oder per Syncthing ablegen."
            )
            self.empty.classes("text-sm pf-muted")
            self.tree = (
                ui.tree([], node_key="id", label_key="label", on_select=self.on_select)
                .classes("w-full text-sm")
                .props("dense no-transition")
                .mark("library-tree")
            )
            self.tree.on_tick(self.on_tick)
            self.tree._props["ticked"] = []
            self.tree._props["tick-strategy"] = "none"  # checkboxes only in multi-select mode

        self.service.changed.subscribe(self._on_changed)
        self.service.progress.subscribe(self._on_progress)
        self.reload()

    # ------------------------------------------------------------ data

    def reload(self) -> None:
        with get_db().connect() as conn:
            self.data = build_tree(conn, self.user.id)
        self.tree._props["nodes"] = self.data.nodes
        self.tree.update()
        self.empty.set_visibility(not self.data.nodes)
        if self.selected and self.selected not in self.data.targets:
            self.selected = None
        self._render_conflicts()
        self._render_actions()

    def _on_changed(self, owner_id: int, _revision: int) -> None:
        if owner_id != self.user.id:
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
        ui.notify("Bibliothek neu eingelesen.")

    # ------------------------------------------------------------ selection

    def on_select(self, e: events.ValueChangeEventArguments) -> None:
        self.selected = e.value
        self._render_actions()
        target = self.data.targets.get(e.value or "")
        if target and target[2] is not None:
            self.map.fly_to(target[2])

    def on_tick(self, e: events.ValueChangeEventArguments) -> None:
        self.ticked = [
            t for t in (e.value or []) if self.data.targets.get(t, ("item",))[0] != "item"
        ]
        self._render_actions()

    def reveal(self, item_id: int | None) -> None:
        """Map selection -> tree: expand the path and highlight the node."""
        if item_id is None:
            return
        node = self.data.item_nodes.get(item_id)
        if node is None:
            return
        self.tree.expand(self.data.ancestors.get(item_id, []))
        self.selected = node
        self.tree._props["selected"] = node
        self.tree.update()
        self._render_actions()

    def toggle_multi(self) -> None:
        on = self.tree._props.get("tick-strategy") == "none"
        self.tree._props["tick-strategy"] = "strict" if on else "none"
        self.tree.update()
        self.multi.props(f"color={'primary' if on else 'grey-8'}")
        if not on:
            self.ticked = []
            self.tree.untick()
        self._render_actions()

    def _selection(self) -> list[tuple[str, str, int | None]]:
        keys = self.ticked or ([self.selected] if self.selected else [])
        return [self.data.targets[k] for k in keys if k in self.data.targets]

    def _target_folder(self) -> str:
        target = self.data.targets.get(self.selected or "")
        if target is None:
            return ""
        kind, rel, _ = target
        return rel if kind == "folder" else parent_of(rel)

    def _render_actions(self) -> None:
        self.actions.clear()
        selection = self._selection()
        self.actions.set_visibility(bool(selection))
        error = None
        if len(selection) == 1:
            error = self.data.errors.get(selection[0][1])
        self.error_label.text = f"Fehler: {error}" if error else ""
        self.error_label.set_visibility(bool(error))
        if not selection:
            return
        files = [s for s in selection if s[0] != "item"]
        with self.actions:
            if len(selection) == 1:
                name = PurePosixPath(selection[0][1]).name or "Bibliothek"
                ui.label(name).classes("text-xs pf-muted truncate flex-1 min-w-0")
            else:
                ui.label(f"{len(selection)} ausgewählt").classes("text-xs pf-muted flex-1 min-w-0")
            if len(selection) == 1 and selection[0][2] is not None:
                item_id = selection[0][2]
                ui.button(icon="open_in_full", on_click=lambda: self.on_open(item_id)).props(
                    "flat round dense size=sm"
                ).tooltip("Details").mark("action-details")
            if len(selection) == 1 and selection[0][0] != "item":
                ui.button(icon="edit", on_click=lambda: self.rename_dialog(selection[0][1])).props(
                    "flat round dense size=sm"
                ).tooltip("Umbenennen").mark("action-rename")
            if files:
                rels = [s[1] for s in files]
                ui.button(icon="drive_file_move", on_click=lambda: self.move_dialog(rels)).props(
                    "flat round dense size=sm"
                ).tooltip("Verschieben").mark("action-move")
                ui.button(icon="delete", on_click=lambda: self.delete_dialog(rels)).props(
                    "flat round dense size=sm color=negative"
                ).tooltip("Löschen").mark("action-delete")

    # ------------------------------------------------------------ conflicts

    def _render_conflicts(self) -> None:
        self.conflict_box.clear()
        if not self.data.conflicts:
            return
        with (
            self.conflict_box,
            ui.expansion(f"{len(self.data.conflicts)} Sync-Konflikt(e)", icon="sync_problem")
            .classes("w-full text-sm bg-orange-1 rounded-borders")
            .props("dense"),
        ):
            ui.label(
                "Syncthing hat abweichende Versionen abgelegt. Sie werden nicht importiert."
            ).classes("text-xs pf-muted")
            for rel in self.data.conflicts:
                with ui.row().classes("w-full items-center no-wrap gap-1"):
                    ui.label(PurePosixPath(rel).name).classes("text-xs truncate flex-1").tooltip(
                        rel
                    )
                    ui.button(
                        icon="done", on_click=lambda r=rel: self._run(ops.keep_conflict, r)
                    ).props("flat round dense size=sm").tooltip("Als eigene Datei behalten")
                    ui.button(
                        icon="delete", on_click=lambda r=rel: self._run(ops.delete, [r])
                    ).props("flat round dense size=sm color=negative").tooltip(
                        "Konfliktkopie löschen"
                    )

    # ------------------------------------------------------------ operations

    async def _run(self, func: Callable, *args: object, success: str | None = None) -> bool:
        try:
            await run.io_bound(func, self.root, *args)
        except _ERRORS as e:
            ui.notify(str(e), type="negative")
            return False
        await self.service.scan(self.user.id)
        if success:
            ui.notify(success, type="positive")
        return True

    def _name_dialog(self, title: str, value: str, action: str, on_ok: Callable) -> None:
        with ui.dialog() as dialog, ui.card().classes("w-full max-w-sm p-5 gap-4"):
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
                ui.button("Abbrechen", on_click=lambda: _dismiss(dialog)).props("flat")
                ui.button(action, on_click=ok).mark("name-ok")
        dialog.open()

    def new_folder_dialog(self) -> None:
        parent = self._target_folder()
        where = f" in „{PurePosixPath(parent).name}“" if parent else ""
        self._name_dialog(
            f"Neuer Ordner{where}", "", "Anlegen",
            lambda name: self._run(ops.create_folder, parent, name, success="Ordner angelegt."),
        )  # fmt: skip

    def rename_dialog(self, rel: str) -> None:
        current = PurePosixPath(rel)
        self._name_dialog(
            "Umbenennen", current.name, "Umbenennen",
            lambda name: self._run(ops.rename, rel, name, success="Umbenannt."),
        )  # fmt: skip

    def move_dialog(self, rels: list[str]) -> None:
        with get_db().connect() as conn:
            folders = sorted(
                r[0]
                for r in conn.execute(
                    "SELECT rel_path FROM folders WHERE owner_id = ?", (self.user.id,)
                )
            )
        blocked = set(rels)
        options = {"": "Bibliothek (oberste Ebene)"}
        for f in folders:
            if not any(f == b or f.startswith(b + "/") for b in blocked):
                options[f] = f
        with ui.dialog() as dialog, ui.card().classes("w-full max-w-md p-5 gap-4"):
            ui.label(f"{len(rels)} Element(e) verschieben nach").classes("text-lg font-medium")
            target = (
                ui.select(options, value="", with_input=True).classes("w-full").mark("move-target")
            )

            async def ok() -> None:
                if await self._run(ops.move, rels, target.value or "", success="Verschoben."):
                    _dismiss(dialog)

            with ui.row().classes("w-full justify-end gap-2"):
                ui.button("Abbrechen", on_click=lambda: _dismiss(dialog)).props("flat")
                ui.button("Verschieben", on_click=ok).mark("move-ok")
        dialog.open()

    def delete_dialog(self, rels: list[str]) -> None:
        label = f"„{PurePosixPath(rels[0]).name}“" if len(rels) == 1 else f"{len(rels)} Elemente"
        with ui.dialog() as dialog, ui.card().classes("w-full max-w-sm p-5 gap-4"):
            ui.label(f"{label} löschen?").classes("text-lg font-medium")
            ui.label(
                "Die Dateien werden von der Festplatte gelöscht (bei Syncthing auch auf den "
                "anderen Geräten). Ordner werden mit Inhalt gelöscht."
            ).classes("text-sm pf-muted")

            async def ok() -> None:
                if await self._run(ops.delete, rels, success="Gelöscht."):
                    self.selected = None
                    self.ticked = []
                    _dismiss(dialog)

            with ui.row().classes("w-full justify-end gap-2"):
                ui.button("Abbrechen", on_click=lambda: _dismiss(dialog)).props("flat")
                ui.button("Löschen", on_click=ok).props("color=negative").mark("delete-ok")
        dialog.open()

    def upload_dialog(self) -> None:
        folder = self._target_folder()
        max_bytes = self.service.settings.max_upload_mb * 1024 * 1024

        async def handle(e: events.UploadEventArguments) -> None:
            name = e.file.name
            if e.file.size() > max_bytes:  # the client-side limit is only a convenience
                ui.notify(f"{name}: Datei zu groß.", type="negative")
                return
            try:
                if name.lower().endswith(".zip"):
                    with tempfile.TemporaryDirectory() as tmp:
                        path = Path(tmp) / "upload.zip"
                        await e.file.save(path)
                        written = await run.io_bound(ops.import_zip, self.root, folder, path)
                else:
                    data = await e.file.read()
                    written = await run.io_bound(ops.save_upload, self.root, folder, name, data)
            except _ERRORS as err:
                ui.notify(f"{name}: {err}", type="negative")
                return
            ui.notify(f"{name}: {len(written)} Datei(en) übernommen.", type="positive")
            self.service.request_scan(self.user.id)

        where = folder or "Bibliothek (oberste Ebene)"
        with ui.dialog() as dialog, ui.card().classes("w-full max-w-md p-5 gap-3"):
            ui.label("Hochladen").classes("text-lg font-medium")
            ui.label(f"Ziel: {where}").classes("text-sm pf-muted")
            ui.upload(
                on_upload=handle, multiple=True, auto_upload=True, max_file_size=max_bytes,
                on_rejected=lambda: ui.notify("Datei zu groß.", type="negative"),
            ).props(f'accept="{ACCEPT}" flat bordered').classes("w-full")  # fmt: skip
            ui.label("GPX, KML, KMZ, GeoJSON – oder ein ZIP mit Ordnerstruktur.").classes(
                "text-xs pf-muted"
            )
            with ui.row().classes("w-full justify-end"):
                ui.button("Fertig", on_click=lambda: _dismiss(dialog)).props("flat")
        dialog.open()
