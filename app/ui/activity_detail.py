"""Garmin's view of an activity: training effect, load, heart rate zones, sets.

``open_activity`` shows an activity without a track (strength training, treadmill, manual
entries: no map, only Garmin's summary); ``garmin_metrics`` adds the same values to the detail
dialog of a Garmin activity with a track. Garmin data is private: only for its owner.
"""

import json
import sqlite3
from datetime import datetime

from nicegui import run, ui

from app.auth.users import User
from app.config import get_settings, local_tz
from app.db import get_db
from app.i18n import tr
from app.ingest.fit import fit_summary
from app.ingest.types import map_activity_type
from app.integrations import garmin_gear
from app.integrations import garmin_summary as gs
from app.integrations.garmin_sync import garmin_dir
from app.ui import format as fmt
from app.ui.gear_view import gear_rows

GARMIN_ACTIVITY_URL = "https://connect.garmin.com/modern/activity/{}"
# heart rate zones 1-5: an ordinal scale, the same as ZONE_COLORS in pathifier_load.js
ZONE_COLORS = ["#D9D4CA", "#9DC3EC", "#2A78D6", "#F2A33A", "#B3261E"]


def _stat(label: str, value: str) -> None:
    with ui.element("div").classes("pf-stat"):
        ui.label(value).classes("pf-stat-value")
        ui.label(label).classes("pf-stat-label")


def _row(user_id: int, activity_id: int):
    with get_db().connect() as conn:
        return conn.execute(
            "SELECT * FROM garmin_activities WHERE user_id = ? AND activity_id = ?",
            (user_id, activity_id),
        ).fetchone()


def _zones(zones: list[float]) -> None:
    total = sum(zones)
    if total <= 0:
        return
    with ui.column().classes("w-full gap-1"):
        ui.label(tr("Zeit in Herzfrequenz-Zonen")).classes("text-sm font-medium")
        with ui.element("div").classes("pf-zones").mark("activity-zones"):
            for i, s in enumerate(zones):
                if s > 0:
                    ui.element("div").style(f"flex: {s} 1 0; background: {ZONE_COLORS[i]}").tooltip(
                        f"Zone {i + 1}: {fmt.duration(s)}"
                    )
        with ui.row().classes("gap-x-4 gap-y-0 text-xs pf-muted"):
            for i, s in enumerate(zones):
                with ui.row().classes("items-center gap-1 no-wrap"):
                    ui.element("span").classes("pf-swatch").style(f"background: {ZONE_COLORS[i]}")
                    ui.label(f"Z{i + 1} {round(100 * s / total)} %")


def garmin_metrics(row) -> bool:
    """Training values of one ``garmin_activities`` row; False if there are none."""
    effect = gs.effect_name(row["te_label"])
    te = [
        tr("aerob {0}", fmt.decimal(row["te_aerobic"])) if row["te_aerobic"] else None,
        tr("anaerob {0}", fmt.decimal(row["te_anaerobic"])) if row["te_anaerobic"] else None,
    ]
    te_text = " · ".join(t for t in te if t)
    minutes = [
        tr("{0} mäßig", round(row["intensity_moderate"])) if row["intensity_moderate"] else None,
        tr("{0} intensiv", round(row["intensity_vigorous"])) if row["intensity_vigorous"] else None,
    ]
    zones = json.loads(row["hr_zones"]) if row["hr_zones"] else []
    sets = gs.exercise_sets(row["summary"])
    if not (te_text or row["training_load"] or any(minutes) or sum(zones) or row["sets"] or sets):
        return False
    with ui.column().classes("w-full gap-3").mark("activity-training"):
        with ui.row().classes("gap-x-8 gap-y-4"):
            if effect or te_text:
                _stat(tr("Trainingseffekt") + (f" ({te_text})" if te_text and effect else ""),
                      effect or te_text)  # fmt: skip
            if row["training_load"]:
                _stat(tr("Belastung"), fmt.decimal(row["training_load"], 0))
            if any(minutes):
                _stat(tr("Intensitätsminuten"), " · ".join(m for m in minutes if m))
            if row["sets"]:
                reps = tr(" · {0} Wdh.", row["reps"]) if row["reps"] else ""
                _stat(tr("Sätze"), f"{row['sets']}{reps}")
        _zones(zones)
        if sets:

            def cell(tag: str, text: str) -> None:
                with ui.element(tag):
                    ui.label(text)

            with ui.element("table").classes("pf-table pf-sets").mark("activity-sets"):
                with ui.element("thead"), ui.element("tr"):
                    for h in (tr("Übung"), tr("Sätze"), tr("Wdh."), tr("Volumen")):
                        cell("th", h)
                with ui.element("tbody"):
                    for e in sets:
                        with ui.element("tr"):
                            cell("td", e["category"].replace("_", " ").title())
                            for v in (e["sets"], e["reps"]):
                                cell("td", str(round(v)) if v else "–")
                            cell("td", f"{round(e['volume_kg'])} kg" if e["volume_kg"] else "–")
    return True


async def _read_fit(user: User, row: sqlite3.Row) -> sqlite3.Row:
    """Nothing known about the activity yet (Garmin's list summary not stored, the sync has not
    read its FIT): read the FIT now, in the worker pool."""
    if row["calories"] is not None or row["avg_hr"] is not None or row["fit_read"]:
        return row
    path = gs.fit_file(garmin_dir(get_settings(), user.username), row["activity_id"])
    if path is None:
        return row
    values = await run.cpu_bound(fit_summary, str(path))
    with get_db().connect() as conn:
        gs.apply_fit(conn, user.id, row["activity_id"], values)
    return _row(user.id, row["activity_id"]) or row


async def open_activity(user: User, activity_id: int) -> None:
    """An activity without a track: Garmin's summary, no map."""
    row = _row(user.id, activity_id)
    if row is None:
        ui.notify(tr("Aktivität nicht gefunden."), type="warning")
        return
    row = await _read_fit(user, row)
    with get_db().connect() as conn:
        t = conn.execute(
            "SELECT name, icon, color FROM activity_types WHERE key = ?",
            (map_activity_type(row["type_key"]),),
        ).fetchone()
    when = (
        datetime.fromtimestamp(row["start_time"], local_tz()).strftime(tr("%d.%m.%Y, %H:%M Uhr"))
        if row["start_time"]
        else ""
    )
    # under the layout: the panels that open it re-render their action bars
    with (
        ui.context.client.layout,
        ui.dialog() as dialog,
        ui.card().classes("w-full max-w-2xl p-5 gap-4 pf-activity"),
    ):
        with ui.row().classes("w-full items-start no-wrap gap-3"):
            ui.icon(t["icon"] if t else "route", size="md").style(
                f"color: {t['color'] if t else '#6B7280'}"
            )
            with ui.column().classes("gap-0 flex-1 min-w-0"):
                ui.label(row["name"] or tr("Aktivität")).classes("text-lg font-medium").mark(
                    "activity-title"
                )
                ui.label(f"{tr(t['name'] if t else 'Sonstiges')} · {when}").classes(
                    "text-sm pf-muted"
                )
            ui.button(icon="close", on_click=dialog.close).props("flat round dense").classes(
                "text-grey-8"
            )
        ui.label(tr("Ohne Strecke – nicht auf der Karte, aber in der Statistik.")).classes(
            "text-xs pf-muted -mt-2"
        )
        with ui.row().classes("gap-x-8 gap-y-4"):
            _stat(tr("Dauer"), fmt.duration(row["duration_s"]))
            if row["moving_s"] and row["moving_s"] < (row["duration_s"] or 0) - 30:
                _stat(tr("in Bewegung"), fmt.duration(row["moving_s"]))
            if row["distance_m"]:
                _stat(tr("Distanz"), fmt.km(row["distance_m"]))
            if row["ascent_m"]:
                _stat(tr("Aufstieg"), fmt.meters(row["ascent_m"]))
            if row["calories"]:
                _stat(tr("Kalorien"), fmt.number(row["calories"], "kcal"))
            if row["avg_hr"]:
                hr = f"{round(row['avg_hr'])} / {fmt.number(row['max_hr'], 'bpm')}"
                _stat(tr("Ø / max Puls"), hr)
        with get_db().connect() as conn:
            gear = garmin_gear.for_activity(conn, user.id, activity_id)
        if gear:
            gear_rows(gear)
        if not garmin_metrics(row) and row["calories"] is None and row["avg_hr"] is None:
            ui.label(
                tr(
                    "Garmin hat zu dieser Aktivität noch keine Werte geliefert (Puls, Kalorien, "
                    "Trainingseffekt) – sie kommen mit dem nächsten Garmin-Sync."
                )
            ).classes("text-sm pf-muted").mark("activity-no-values")
        ui.link(tr("In Garmin Connect öffnen"), GARMIN_ACTIVITY_URL.format(activity_id),
                new_tab=True).classes("text-sm").mark("activity-garmin-link")  # fmt: skip
    dialog.on("hide", dialog.delete)
    dialog.open()


def metrics_for_item(user: User, activity_id: int | None) -> None:
    """In the detail dialog of a Garmin activity with a track (owner only, see caller)."""
    if activity_id is None:
        return
    row = _row(user.id, activity_id)
    if row is not None:
        garmin_metrics(row)
