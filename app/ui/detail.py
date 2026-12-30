"""Detail dialog of one item: title, gallery, map + charts, stats, type, description, notes."""

import time
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import PurePosixPath

from nicegui import background_tasks, run, ui

from app import prefs
from app.api.items import item_file_path, load_item, thumbnail_path
from app.auth.users import User
from app.config import get_settings, local_tz
from app.db import get_db
from app.i18n import late, tr
from app.ingest.types import ACTIVITY_TYPES
from app.integrations import garmin_gear, weather
from app.integrations.immich_sync import get_immich_service, photos_for_item
from app.library import groups, ops, organise
from app.library.access import can_write
from app.library.duplicates import find_duplicates
from app.library.organise import Forbidden
from app.library.paths import PathError
from app.library.service import get_library_service
from app.routing import plans
from app.routing.service import get_routing_service
from app.ui import format as fmt
from app.ui.activity_detail import GARMIN_ACTIVITY_URL, metrics_for_item
from app.ui.components.map import DetailView, user_map_config
from app.ui.export_dialog import download_dialog
from app.ui.gear_view import gear_rows
from app.ui.group import open_group, open_segment
from app.ui.photos import photo_strip


def _stat(label: str, value: str) -> None:
    with ui.element("div").classes("pf-stat"):
        ui.label(value).classes("pf-stat-value")
        ui.label(label).classes("pf-stat-label")


def _stats(item, planned: bool, pace: bool = False) -> None:
    with ui.row().classes("gap-x-8 gap-y-4"):
        _stat(tr("Distanz"), fmt.km(item["distance_m"]))
        if planned:  # times of a planned route are the planner's guess, not a performance
            _stat(tr("Aufstieg"), fmt.meters(item["ascent_m"]))
            _stat(tr("Abstieg"), fmt.meters(item["descent_m"]))
            _stat(
                tr("Höhe min/max"), f"{fmt.meters(item['ele_min'])} / {fmt.meters(item['ele_max'])}"
            )
            return
        _stat(tr("Dauer"), fmt.duration(item["duration_s"]))
        _stat(tr("in Bewegung"), fmt.duration(item["moving_s"]))
        _stat(tr("Aufstieg"), fmt.meters(item["ascent_m"]))
        _stat(tr("Abstieg"), fmt.meters(item["descent_m"]))
        _stat(tr("Höhe min/max"), f"{fmt.meters(item['ele_min'])} / {fmt.meters(item['ele_max'])}")
        kmh = item["speed_avg"] * 3.6 if item["speed_avg"] else None
        _stat(tr("Ø Tempo"), fmt.tempo(kmh, pace))
        if item["hr_avg"] is not None:
            _stat(
                tr("Ø / max Puls"), f"{round(item['hr_avg'])} / {fmt.number(item['hr_max'], 'bpm')}"
            )
        if item["cadence_avg"] is not None:
            _stat(*fmt.cadence(item["cadence_avg"], item["type_key"]))
        if item["power_avg"] is not None:
            _stat(tr("Ø Leistung"), fmt.number(item["power_avg"], "W"))
        if item["calories"] is not None:
            _stat(tr("Kalorien"), fmt.number(item["calories"], "kcal"))


def _notes(user: User, item_id: int, writable: bool) -> None:
    db = get_db()
    state = {"text": organise.get_note(db, item_id), "editing": False}
    box = ui.column().classes("w-full gap-2")

    def render() -> None:
        box.clear()
        with box:
            with ui.row().classes("w-full items-center"):
                ui.label(tr("Notizen")).classes("text-sm font-medium")
                ui.space()
                if writable and not state["editing"]:
                    ui.button(tr("Bearbeiten"), icon="edit", on_click=edit).props(
                        "flat dense no-caps size=sm"
                    ).mark("notes-edit")
            if state["editing"]:
                area = ui.textarea(
                    value=state["text"], placeholder=tr("Markdown, z. B. **fett**, - Liste")
                )
                area.props("outlined autogrow autofocus").classes("w-full").mark("notes-input")

                async def save() -> None:
                    try:
                        await run.io_bound(organise.update_note, db, user, item_id, area.value)
                    except Forbidden as e:
                        ui.notify(late(e), type="negative")
                        return
                    state["text"], state["editing"] = area.value, False
                    render()
                    ui.notify(tr("Notiz gespeichert."), type="positive")

                with ui.row().classes("w-full justify-end gap-2"):
                    ui.button(tr("Abbrechen"), on_click=cancel).props("flat")
                    ui.button(tr("Notiz speichern"), on_click=save).mark("notes-save")
            elif state["text"].strip():
                # sanitized by NiceGUI: notes in shared folders come from other people
                ui.markdown(state["text"]).classes("w-full pf-notes")
            else:
                ui.label(tr("Noch keine Notizen.")).classes("text-sm pf-muted")

    def edit() -> None:
        state["editing"] = True
        render()

    def cancel() -> None:
        state["editing"] = False
        render()

    render()


async def _rename_with_title(item, new_title: str) -> str | None:
    """A file with just this one item, named like its old title (e.g. a POI saved from the map),
    follows the new title. Returns the new file name, or None if nothing was renamed."""
    old_title = (item["name"] or "").strip()
    new_title = (new_title or "").strip()
    rel = PurePosixPath(item["rel_path"])
    if not new_title or new_title == old_title or rel.stem != old_title:
        return None
    with get_db().connect() as conn:
        count = conn.execute(
            "SELECT count(*) FROM items WHERE file_id = ?", (item["file_id"],)
        ).fetchone()[0]
    if count != 1:
        return None
    root = get_library_service().root_for(item["owner_name"])
    try:
        new_rel = await run.io_bound(ops.rename, root, str(rel), new_title)
    except (ops.OpsError, PathError, OSError, ValueError):
        return None  # the title is saved anyway; the file keeps its name
    organise.file_renamed(get_db(), item["owner_id"], str(rel), new_rel)
    return PurePosixPath(new_rel).stem


def _garmin_url(user: User, item) -> str | None:
    """Garmin Connect's page of the activity - own activities only (and a library copy of
    one), never someone else's: Garmin data is private. None without a known activity id
    (e.g. imported from an export without ids)."""
    aid = _garmin_activity_id(user, item)
    return GARMIN_ACTIVITY_URL.format(aid) if aid else None


def _garmin_activity_id(user: User, item) -> int | None:
    """Garmin's id of the user's own activity (or of the one a library copy duplicates)."""
    if item["owner_id"] != user.id:
        return None
    with get_db().connect() as conn:
        if item["source"] == "garmin":
            row = conn.execute(
                "SELECT garmin_activity_id FROM files WHERE id = ?", (item["file_id"],)
            ).fetchone()
        elif item["duplicate_of"] is not None:
            row = conn.execute(
                "SELECT f.garmin_activity_id FROM items i JOIN files f ON f.id = i.file_id "
                "WHERE i.id = ? AND i.owner_id = ? AND f.source = 'garmin'",
                (item["duplicate_of"], user.id),
            ).fetchone()
        else:
            return None
    return int(row[0]) if row and row[0] else None


def _twin(user: User, item) -> tuple[int, str] | None:
    """The other half of a Garmin activity and its library copy (both the user's own)."""
    if item["owner_id"] != user.id:
        return None  # Garmin data is private: others never learn about the twin
    if item["source"] == "library":
        if item["duplicate_of"] is None:
            return None
        return item["duplicate_of"], tr("Auch in Garmin Connect")
    with get_db().connect() as conn:
        row = conn.execute(
            "SELECT i.id, f.rel_path FROM items i JOIN files f ON f.id = i.file_id "
            "WHERE i.duplicate_of = ? AND i.owner_id = ? ORDER BY i.id LIMIT 1",
            (item["id"], user.id),
        ).fetchone()
    return (row[0], tr("In der Bibliothek: {0}", row[1])) if row else None


def pace_of(user: User, item) -> bool:
    with get_db().connect() as conn:
        return (item["type_key"] or "other") in prefs.pace_types(conn, user.id)


def _share_info(user: User, item, pace: bool) -> dict:
    """What the tour's picture says (pathifier_share.js draws it): title, date, the figures,
    weather and equipment - the tour's own values only."""
    planned = item["is_recorded"] == 0
    start = None if planned else item["start_time"]
    when = ""
    if start:
        dt = datetime.fromtimestamp(start, local_tz())
        days = [
            tr("Montag"),
            tr("Dienstag"),
            tr("Mittwoch"),
            tr("Donnerstag"),
            tr("Freitag"),
            tr("Samstag"),
            tr("Sonntag"),
        ]
        months = [tr("Januar"), tr("Februar"), tr("März"), "April", tr("Mai"), tr("Juni"),
                  tr("Juli"), "August",
                  "September", tr("Oktober"), "November", tr("Dezember")]  # fmt: skip
        when = tr(
            "{0}, {1}. {2} {3} · {4:%H:%M} Uhr",
            days[dt.weekday()],
            dt.day,
            months[dt.month - 1],
            dt.year,
            dt,
        )
    stats = [{"label": tr("Länge"), "value": fmt.km(item["distance_m"])}]
    if item["duration_s"] and not planned:
        moving = item["moving_s"]
        note = ""
        if moving and moving < item["duration_s"] - 60:
            note = tr("bewegt {0}", fmt.duration(moving))
        stats.append(
            {"label": tr("Dauer"), "value": fmt.duration(item["duration_s"]), "note": note}
        )
    if item["ascent_m"] is not None:
        stats.append({"label": tr("Aufstieg"), "value": f"↑ {fmt.meters(item['ascent_m'])}"})
    if item["descent_m"] is not None:
        stats.append({"label": tr("Abstieg"), "value": f"↓ {fmt.meters(item['descent_m'])}"})
    secs = item["moving_s"] or item["duration_s"]
    if item["distance_m"] and secs and not planned:
        kmh = item["distance_m"] / secs * 3.6
        stats.append({"label": tr("Ø Tempo"), "value": fmt.tempo(kmh, pace)})
    if item["hr_avg"]:
        hr_max = tr("max {0}", fmt.number(item["hr_max"], "bpm")) if item["hr_max"] else ""
        stats.append(
            {"label": tr("Ø Puls"), "value": fmt.number(item["hr_avg"], "bpm"), "note": hr_max}
        )
    if item["ele_max"] is not None:
        low = tr("tiefster {0}", fmt.meters(item["ele_min"])) if item["ele_min"] is not None else ""
        stats.append(
            {"label": tr("Höchster Punkt"), "value": fmt.meters(item["ele_max"]), "note": low}
        )
    if item["power_avg"] and not planned:
        stats.append({"label": tr("Ø Leistung"), "value": fmt.number(item["power_avg"], "W")})
    if item["calories"] and not planned:
        stats.append({"label": tr("Energie"), "value": fmt.number(item["calories"], "kcal")})
    notes = []
    with get_db().connect() as conn:
        wx = conn.execute(
            "SELECT * FROM item_weather WHERE item_id = ? AND cat IS NOT NULL", (item["id"],)
        ).fetchone()
        own = item["owner_id"] == user.id
        gear = garmin_gear.for_item(conn, user.id, item["id"]) if own else []
    if wx and not planned and wx["temp_avg"] is not None:
        # the icon shows the sky, the value the temperature; words and wind below
        wind = tr("Wind bis {0:.0f} km/h", wx["wind_max"]) if wx["wind_max"] is not None else ""
        temp = f"{wx['temp_avg']:.0f}".replace("-", "−")
        note = " · ".join(x for x in (tr(weather.LABELS.get(wx["cat"], "")), wind) if x)
        cell = {"label": tr("Wetter"), "value": f"{temp} °C", "note": note,
                "icon": weather.ICONS.get(wx["cat"]), "tone": wx["cat"]}  # fmt: skip
        stats.insert(min(len(stats), 6), cell)
        notes.append(tr("Wetter: Open-Meteo"))
    return {
        "title": item["name"] or "Tour",
        "kicker": " · ".join(
            x for x in (tr(item["type_name"] or ""), tr("Geplant") if planned else "") if x
        ),
        "when": when,
        "stats": stats[:9],
        "notes": notes,
        "gear": [{"name": g["name"], "label": g["label"], "icon": g["icon"]} for g in gear],
        "created": datetime.now(local_tz()).strftime(tr("%d.%m.%Y")),
    }


async def open_detail(
    user: User,
    item_id: int,
    on_saved: Callable[[], Awaitable[None] | None],
    *,
    back: str | None = None,
    from_group: int | None = None,
) -> None:
    """``back``: opened on top of another dialog (group, segment, list) - a button with this
    label replaces the close button and returns to it; ``from_group``: that group's id (its own
    "Gruppe …" link is left out, it would open the group a second time)."""
    found = load_item(user, item_id)
    if found is None:
        ui.notify(tr("Element nicht gefunden."), type="warning")
        return
    item, perm = found
    writable = can_write(perm)
    editable_file = writable and item["source"] == "library" and item["format"] == "gpx"
    is_track = item["kind"] == "track"
    planned = is_track and item["is_recorded"] == 0
    color = item["type_color"] or "#2F6B4F"
    db = get_db()
    immich = get_immich_service()
    photos, immich_url = [], None
    if is_track and immich.is_connected(user.id):
        # the viewer's own photos of that time, also on tours shared with them
        with db.connect() as conn:
            photos = photos_for_item(conn, user.id, item)
        immich_url = immich.status(user.id).link_url

    with (
        ui.dialog().props(':maximized="window.innerWidth < 800"') as dialog,
        ui.card().classes("w-full max-w-5xl p-0 gap-0"),
    ):
        with ui.row().classes("w-full items-center no-wrap gap-2 px-4 pt-3 pb-2"):
            icon = item["type_icon"] if is_track else "place"
            ui.icon(icon or "route", size="sm").style(f"color: {color}")
            title = ui.input(value=item["name"] or "").props("borderless dense")
            title.props(remove="outlined")  # the global input default; the title stays borderless
            title.props(f"placeholder='{tr('Ohne Titel')}' input-class='text-xl font-semibold'")
            title.classes("flex-1 text-xl font-semibold").mark("detail-title")
            if not editable_file:
                title.props("readonly").tooltip(
                    tr("Der Titel kommt aus Garmin Connect")
                    if item["source"] == "garmin"
                    else tr("Titel lassen sich nur in GPX-Dateien mit Schreibrecht ändern")
                )
            if back:  # on top of a group (segment, list): closing goes back to it
                ui.button(back, icon="arrow_back", on_click=dialog.close).props(
                    "flat dense no-caps"
                ).classes("text-primary shrink-0").mark("detail-back")
            else:
                ui.button(icon="close", on_click=dialog.close).props("flat round").classes(
                    "text-grey-8"
                ).mark("detail-close")

        with ui.column().classes("w-full gap-5 px-4 pb-5"):
            with ui.row().classes("items-center gap-2 text-sm pf-muted -mt-1"):
                if is_track:
                    if planned:
                        ui.badge(tr("Geplant")).props("outline color=grey-8").classes(
                            "pf-kind-badge"
                        ).tooltip(tr("Geplante Route ohne Aufzeichnung")).mark("detail-planned")
                    else:
                        ui.badge(tr("Aufgezeichnet")).props("outline color=primary").classes(
                            "pf-kind-badge"
                        ).mark("detail-recorded")
                    ui.label(tr(item["type_name"] or ""))
                    ui.label("·")
                if not planned:
                    ui.label(fmt.date_time(item["start_time"]))
                    ui.label("·")
                if item["source"] == "garmin" and item["owner_id"] != user.id:
                    ui.label(tr("{0}: Garmin-Aktivität (freigegebener Ordner)", item["owner_name"]))
                elif item["source"] == "garmin":
                    ui.label(
                        tr(
                            "Garmin Connect · Aktivität {0}",
                            item["rel_path"].removesuffix(".fit"),
                        )
                    )
                else:
                    owner = "" if item["owner_id"] == user.id else f"{item['owner_name']}: "
                    ui.label(f"{owner}{item['rel_path']}").classes("truncate")
                if perm == "r":
                    ui.badge(tr("nur lesen")).props("color=grey-6")
                if garmin_url := _garmin_url(user, item):
                    ui.label("·")
                    with (
                        ui.link(target=garmin_url, new_tab=True)
                        .classes("text-primary no-underline flex items-center gap-1")
                        .mark("detail-garmin-link")
                    ):
                        ui.icon("open_in_new", size="xs")
                        ui.label(tr("In Garmin Connect öffnen"))
            if is_track and not planned:
                with db.connect() as conn:
                    wx = conn.execute(
                        "SELECT * FROM item_weather WHERE item_id = ? AND cat IS NOT NULL",
                        (item_id,),
                    ).fetchone()
                if wx:  # historical weather of the tour's hours (Open-Meteo)
                    wx_icon, wx_text = weather.describe(wx)
                    with ui.row().classes("items-center gap-1 no-wrap text-sm -mt-3"):
                        ui.icon(wx_icon, size="xs").classes("pf-muted")
                        ui.label(wx_text).mark("detail-weather")
                        ui.label("· Open-Meteo").classes("pf-muted text-xs").tooltip(
                            tr(
                                "Stündliche Modellwerte während der Tour, Mitte der Strecke "
                                "(~10-km-Raster)"
                            )
                        )
            if is_track and item["owner_id"] == user.id:  # equipment (Garmin, private)
                with db.connect() as conn:
                    gear = garmin_gear.for_item(conn, user.id, item_id)
                if gear:
                    with ui.column().classes("gap-1 -mt-2"):
                        gear_rows(gear)
            if item["owner_id"] == user.id and item["source"] == "library":
                with db.connect() as conn:
                    copies = find_duplicates(conn, user.id).get(item_id, [])
                if copies:
                    with ui.row().classes("items-center gap-1 no-wrap -mt-3 pf-dupe-row"):
                        ui.icon("warning", size="xs").classes("pf-dupe-icon")
                        ui.label(tr("Duplikat – auch in:")).classes("text-sm pf-node-dupe")
                        for d in copies[:3]:

                            async def open_copy(copy_id: int = d.item_id) -> None:
                                dialog.close()
                                with ui.context.client.layout:
                                    await open_detail(user, copy_id, on_saved)

                            ui.button(d.rel_path, on_click=open_copy).props(
                                "flat dense no-caps size=sm"
                            ).classes("text-grey-8").mark("detail-dupe")
            group = None
            if item["owner_id"] == user.id and is_track:
                with db.connect() as conn:
                    group = groups.group_of(conn, user.id, item_id)
            if group and group.id != from_group:

                async def show_group(series_id: int = group.id) -> None:
                    dialog.close()
                    with ui.context.client.layout:

                        async def reopen(other: int) -> None:
                            await open_detail(user, other, on_saved)

                        def changed() -> None:
                            result = on_saved()
                            if result is not None:
                                background_tasks.create(result, name="refresh")

                        await open_group(user, series_id, focus=item_id, on_open=reopen,
                                         on_changed=changed)  # fmt: skip

                ui.button(
                    tr("Gruppe „{0}“ · {1} ähnliche Touren", group.name, group.count),
                    icon="repeat",
                    on_click=show_group,
                ).props("flat dense no-caps size=sm").classes(
                    "self-start -mt-4 text-primary"
                ).tooltip(
                    tr(
                        "Alle Touren dieser Strecke vergleichen, einzelne ein-/ausblenden, "
                        "Abschnitte auswerten"
                    )
                ).mark("detail-group")
            twin = _twin(user, item)
            if twin:

                async def open_twin(twin_id: int = twin[0]) -> None:
                    dialog.close()  # deleted when hidden: the new dialog must live outside it
                    with ui.context.client.layout:
                        await open_detail(user, twin_id, on_saved)

                icon = "watch" if item["source"] == "library" else "library_books"
                ui.button(twin[1], icon=icon, on_click=open_twin).props(
                    "flat dense no-caps size=sm"
                ).classes("self-start -mt-4 text-grey-8").tooltip(
                    tr("Dieselbe Tour – gezeigt und gezählt wird die Kopie in der Bibliothek")
                ).mark("detail-twin")

            with ui.row().classes("w-full no-wrap gap-3 items-start"):
                gallery = ui.row().classes("gap-3 shrink-0")
                view_photo = photo_strip(photos, immich_url)
            thumb_exists = is_track and thumbnail_path(item).is_file()

            def show_gallery() -> None:
                # the map screenshot comes first; the Immich photos follow in their strip
                gallery.clear()
                with gallery:
                    if is_track and thumbnail_path(item).is_file():
                        ui.image(f"/api/items/{item_id}/thumbnail?t={int(time.time())}").classes(
                            "pf-thumb"
                        )

            show_gallery()
            located = [
                {"id": p.id, "lon": p.lon, "lat": p.lat} for p in photos if p.lat is not None
            ]
            index = {p.id: i for i, p in enumerate(photos)}

            def on_photo(e) -> None:
                if e.args.get("id") in index:
                    view_photo(index[e.args["id"]])

            with get_db().connect() as conn:
                pace = (item["type_key"] or "other") in prefs.pace_types(conn, user.id)
            view = (
                DetailView(
                    item_id=item_id,
                    map_config=user_map_config(user.id),
                    color=color,
                    needs_thumbnail=is_track and not thumb_exists,
                    photos=located,
                    title=" · ".join(
                        x
                        for x in (
                            item["name"],
                            fmt.date(item["start_time"]) if item["start_time"] else "",
                        )
                        if x
                    ),
                )
                .classes("w-full")
                .on("thumbnail", show_gallery)
                .on("photo", on_photo)
            )
            view._props["pace"] = pace
            # cadence on foot as steps per minute (twice the recorded strides), else U/min
            view._props["steps"] = (item["type_key"] or "") in fmt.STEP_TYPES
            # day and night during the tour (recorded only: a plan's times are made up)
            view._props["daylight"] = is_track and not planned
            if is_track and not planned and item["owner_id"] == user.id:
                # saved segments (private) this tour rides A -> B: lightly on the map

                async def load_known() -> None:
                    try:
                        known = await groups.segments_on(
                            db, get_library_service().pool, user.id, [item_id]
                        )
                    except Exception:  # only a hint
                        return
                    if view.is_deleted:  # closed meanwhile
                        return
                    view.show_known([
                        {"id": k["id"], "name": k["name"], "label": fmt.km(k["distance_m"]),
                         **k["passes"][item_id]}
                        for k in known if item_id in k["passes"]
                    ])  # fmt: skip

                async def open_known(e) -> None:
                    dialog.close()
                    with ui.context.client.layout:

                        async def reopen(other: int) -> None:
                            await open_detail(user, other, on_saved)

                        def changed() -> None:
                            result = on_saved()
                            if result is not None:
                                background_tasks.create(result, name="refresh")

                        await open_segment(user, e.args["id"], focus=item_id, on_open=reopen,
                                           on_changed=changed)  # fmt: skip

                view.on("segment", open_known)
                background_tasks.create(load_known(), name="known segments")

            if is_track:
                stats_box = ui.row().classes("w-full items-start no-wrap gap-2")

                def render_stats(as_pace: bool) -> None:
                    stats_box.clear()
                    with stats_box:
                        with ui.element("div").classes("flex-1"):
                            _stats(item, planned, as_pace)
                        if not planned:
                            # km/h or min/km, remembered for this activity type
                            ui.toggle({False: "km/h", True: "min/km"}, value=as_pace,
                                      on_change=lambda e: set_pace(bool(e.value))).props(
                                "dense no-caps unelevated size=sm toggle-color=primary"
                            ).mark("detail-pace")  # fmt: skip

                def set_pace(as_pace: bool) -> None:
                    with get_db().transaction() as conn:
                        prefs.set_pace(conn, user.id, item["type_key"], as_pace)
                    view._props["pace"] = as_pace
                    view.update()
                    render_stats(as_pace)

                render_stats(pace)
                # Garmin's training values (training effect, load, zones): owner only
                metrics_for_item(user, _garmin_activity_id(user, item))
                plan_id = None
                if item["source"] == "library" and item["owner_id"] == user.id:
                    with get_db().transaction() as conn:
                        plan_id = plans.plan_for_file(
                            conn, get_settings(), user.id, user.username, item["rel_path"]
                        )
                # passing the tour on: file, picture (made in the browser), template for a plan
                with ui.row().classes("gap-1 -mt-2 pf-detail-exports"):
                    ui.button(
                        tr("Herunterladen"),
                        icon="download",
                        on_click=lambda: download_dialog(item_id),
                    ).props("flat dense no-caps").tooltip(
                        tr("Als GPX oder als Garmin-Strecke (FIT)")
                    ).mark("detail-course")
                    ui.button(
                        tr("Als Bild teilen"), icon="image",
                        on_click=lambda: view.run_method(
                            "openShare", _share_info(user, item, pace_of(user, item))
                        ),
                    ).props("flat dense no-caps").tooltip(
                        tr("Ein Bild mit Karte, Kennzahlen und Höhenprofil")
                    ).mark("detail-share")  # fmt: skip
                    if plan_id is not None:  # a saved route: back into the planner
                        ui.button(
                            tr("Im Planer bearbeiten"), icon="edit_road",
                            on_click=lambda: ui.navigate.to(f"/plan/{plan_id}"),
                        ).props("flat dense no-caps").tooltip(
                            tr("Die gespeicherte Route im Planer öffnen")
                        ).mark("detail-edit-plan")  # fmt: skip
                    elif get_routing_service().enabled():
                        ui.button(
                            tr("Als Vorlage planen"), icon="alt_route",
                            on_click=lambda: ui.navigate.to(f"/plan?item={item_id}"),
                        ).props("flat dense no-caps").tooltip(
                            tr("Eine neue Route nach dieser Tour planen")
                        ).mark("detail-plan")  # fmt: skip
                if writable:
                    options = {
                        "": tr("aus der Datei"),
                        **{t.key: tr(t.name) for t in ACTIVITY_TYPES},
                    }
                    current = item["type_key"] if item["type_override"] else ""

                    async def change_type(e) -> None:
                        try:
                            await run.io_bound(
                                organise.update_type, db, user, item_id, e.value or None
                            )
                        except Forbidden as err:
                            ui.notify(late(err), type="negative")
                            return
                        ui.notify(tr("Typ geändert."), type="positive")

                    auto = tr("geplant") if item["recorded"] == 0 else tr("aufgezeichnet")
                    kinds = {"": tr("automatisch ({0})", auto), "recorded": tr("Aufgezeichnet"),
                             "planned": tr("Geplante Route")}  # fmt: skip
                    override = item["recorded_override"]
                    kind_now = "" if override is None else ("recorded" if override else "planned")

                    async def change_kind(e) -> None:
                        value = {"": None, "recorded": True, "planned": False}[e.value]
                        try:
                            await run.io_bound(organise.update_recorded, db, user, item_id, value)
                        except Forbidden as err:
                            ui.notify(late(err), type="negative")
                            return
                        ui.notify(tr("Gespeichert."), type="positive")

                    with ui.row().classes("gap-3"):
                        ui.select(
                            options, value=current, label=tr("Aktivitätstyp"), on_change=change_type
                        ).classes("w-64").mark("detail-type")
                        kind_select = ui.select(
                            kinds, value=kind_now, label=tr("Art"), on_change=change_kind
                        )
                        kind_select.classes("w-64").mark("detail-kind")
            elif item["ele_min"] is not None:
                _stat(tr("Höhe"), fmt.meters(item["ele_min"]))

            description = ui.textarea(tr("Beschreibung"), value=item["description"] or "")
            description.props("outlined autogrow").classes("w-full")
            if not editable_file:
                description.props("readonly")

            async def save() -> None:
                try:
                    await run.io_bound(
                        ops.write_gpx_metadata,
                        item_file_path(item),
                        item["idx_in_file"],
                        title.value,
                        description.value,
                    )
                except (ops.OpsError, OSError) as e:
                    ui.notify(tr("Speichern fehlgeschlagen: {0}", e), type="negative")
                    return
                renamed = await _rename_with_title(item, title.value)
                await get_library_service().scan(item["owner_id"])
                ui.notify(
                    tr("Gespeichert – auch in der GPX-Datei, jetzt „{0}“.", renamed)
                    if renamed
                    else tr("Gespeichert – auch in der GPX-Datei."),
                    type="positive",
                )
                dialog.close()
                result = on_saved()
                if result is not None:
                    await result

            if editable_file:
                with ui.row().classes("w-full justify-end gap-2 -mt-2"):
                    ui.button(
                        tr("Titel & Beschreibung speichern"), icon="save", on_click=save
                    ).props("flat").mark("detail-save")

            ui.separator()
            _notes(user, item_id, writable)
    dialog.on("hide", dialog.delete)
    dialog.open()
