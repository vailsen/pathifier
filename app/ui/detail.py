"""Detail dialog of one item: title, gallery, map + charts, stats, description."""

import time
from collections.abc import Awaitable, Callable
from pathlib import PurePosixPath

from nicegui import run, ui

from app.api.items import item_file_path, thumbnail_path
from app.auth.users import User
from app.config import get_settings
from app.db import get_db
from app.library import ops, repo
from app.library.service import get_library_service
from app.ui import format as fmt
from app.ui.components.map import DetailView


def _stat(label: str, value: str) -> None:
    with ui.element("div").classes("pf-stat"):
        ui.label(value).classes("pf-stat-value")
        ui.label(label).classes("pf-stat-label")


async def open_detail(
    user: User, item_id: int, on_saved: Callable[[], Awaitable[None] | None]
) -> None:
    db = get_db()
    with db.connect() as conn:
        item = repo.get_item(conn, user.id, item_id)
    if item is None:
        ui.notify("Element nicht gefunden.", type="warning")
        return
    editable = item["source"] == "library" and item["format"] == "gpx"
    is_track = item["kind"] == "track"
    color = item["type_color"] or "#2F6B4F"

    with (
        ui.dialog().props(':maximized="window.innerWidth < 800"') as dialog,
        ui.card().classes("w-full max-w-5xl p-0 gap-0"),
    ):
        with ui.row().classes("w-full items-center no-wrap gap-2 px-4 pt-3 pb-2"):
            ui.icon(item["type_icon"] if is_track else (item["icon"] or "place"), size="sm").style(
                f"color: {color}"
            )
            title = (
                ui.input(value=item["name"] or "")
                .props("borderless dense")
                .classes("flex-1 text-xl font-semibold")
            )
            title.props(remove="outlined")  # the global input default; the title stays borderless
            title.props("placeholder='Ohne Titel' input-class='text-xl font-semibold'")
            if not editable:
                title.props("readonly").tooltip(
                    "Titel lassen sich nur in GPX-Dateien der Bibliothek ändern"
                )
            ui.button(icon="close", on_click=dialog.close).props("flat round").classes(
                "text-grey-8"
            )

        with ui.column().classes("w-full gap-5 px-4 pb-5"):
            with ui.row().classes("items-center gap-2 text-sm pf-muted -mt-1"):
                if is_track:
                    ui.label(item["type_name"] or "")
                    ui.label("·")
                ui.label(fmt.date_time(item["start_time"]) if item["start_time"] else "ohne Datum")
                ui.label("·")
                ui.label(PurePosixPath(item["rel_path"]).as_posix()).classes("truncate")

            # gallery: the map screenshot comes first; Immich photos follow in Phase 4
            gallery = ui.row().classes("gap-3")
            thumb_exists = is_track and thumbnail_path(item).is_file()

            def show_gallery() -> None:
                gallery.clear()
                with gallery:
                    if is_track and thumbnail_path(item).is_file():
                        ui.image(f"/api/items/{item_id}/thumbnail?t={int(time.time())}").classes(
                            "pf-thumb"
                        )

            show_gallery()

            DetailView(
                item_id=item_id,
                style_url=get_settings().map_style_url,
                color=color,
                needs_thumbnail=is_track and not thumb_exists,
            ).classes("w-full").on("thumbnail", show_gallery)

            if is_track:
                with ui.row().classes("gap-x-8 gap-y-4"):
                    _stat("Distanz", fmt.km(item["distance_m"]))
                    _stat("Dauer", fmt.duration(item["duration_s"]))
                    _stat("in Bewegung", fmt.duration(item["moving_s"]))
                    _stat("Aufstieg", fmt.meters(item["ascent_m"]))
                    _stat("Abstieg", fmt.meters(item["descent_m"]))
                    _stat(
                        "Höhe min/max",
                        f"{fmt.meters(item['ele_min'])} / {fmt.meters(item['ele_max'])}",
                    )
                    _stat("Ø Tempo", fmt.speed(item["speed_avg"]))
                    if item["hr_avg"] is not None:
                        hr = f"{round(item['hr_avg'])} / {fmt.number(item['hr_max'], 'bpm')}"
                        _stat("Ø / max Puls", hr)
                    if item["cadence_avg"] is not None:
                        _stat("Ø Kadenz", fmt.number(item["cadence_avg"], "rpm"))
                    if item["power_avg"] is not None:
                        _stat("Ø Leistung", fmt.number(item["power_avg"], "W"))
                    if item["calories"] is not None:
                        _stat("Kalorien", fmt.number(item["calories"], "kcal"))
            elif item["ele_min"] is not None:
                _stat("Höhe", fmt.meters(item["ele_min"]))

            description = (
                ui.textarea("Beschreibung", value=item["description"] or "")
                .props("outlined autogrow")
                .classes("w-full")
            )
            if not editable:
                description.props("readonly")

            async def save() -> None:
                path = item_file_path(user, item)
                try:
                    await run.io_bound(
                        ops.write_gpx_metadata,
                        path,
                        item["idx_in_file"],
                        title.value,
                        description.value,
                    )
                except (ops.OpsError, OSError) as e:
                    ui.notify(f"Speichern fehlgeschlagen: {e}", type="negative")
                    return
                await get_library_service().scan(user.id)
                ui.notify("Gespeichert – auch in der GPX-Datei.", type="positive")
                dialog.close()
                result = on_saved()
                if result is not None:
                    await result

            if editable:
                with ui.row().classes("w-full justify-end gap-2"):
                    ui.button("Schließen", on_click=dialog.close).props("flat")
                    ui.button("Speichern", icon="save", on_click=save).mark("detail-save")
    dialog.on("hide", dialog.delete)
    dialog.open()
