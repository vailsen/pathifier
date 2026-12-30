"""Garmin FIT activities (records + session totals) via fitdecode."""

import io
import json
import math
from pathlib import Path
from typing import Any

import fitdecode

from app.i18n import tr
from app.ingest.models import ParsedItem, ParseError, track_from_points

NAN = math.nan
SEMICIRCLE_DEG = 180 / 2**31

# FIT sport / sub_sport (as decoded by fitdecode) -> Pathifier activity type
_SUB_SPORT_TYPES = {
    "mountain": "mtb", "downhill": "mtb", "e_bike_mountain": "mtb",
    "trail": "trail_running",
    "backcountry": "ski", "skate_skiing": "ski",
    "open_water": "water", "lap_swimming": "water",
}  # fmt: skip
_SPORT_TYPES = {
    "running": "running", "cycling": "cycling", "e_biking": "cycling",
    "hiking": "hiking", "mountaineering": "hiking", "walking": "walking",
    "alpine_skiing": "ski", "cross_country_skiing": "ski", "snowboarding": "ski",
    "snowshoeing": "hiking", "swimming": "water", "rowing": "water", "paddling": "water",
    "kayaking": "water", "stand_up_paddleboarding": "water", "sailing": "water",
}  # fmt: skip


def fit_activity_type(sport: Any, sub_sport: Any) -> str:
    # "trail" is a sub-sport of running and of cycling; only running maps to trail running
    trail_ok = sub_sport != "trail" or sport == "running"
    if isinstance(sub_sport, str) and sub_sport in _SUB_SPORT_TYPES and trail_ok:
        return _SUB_SPORT_TYPES[sub_sport]
    if isinstance(sport, str):
        return _SPORT_TYPES.get(sport, "other")
    return "other"


START_SLACK_S = 600  # the session may start this long before its first record (no GPS yet)


def _num(value: Any) -> float:
    return float(value) if isinstance(value, int | float) else NAN


def _ts(value: Any) -> float:
    return value.timestamp() if hasattr(value, "timestamp") else NAN


def parse_fit(source: Path | bytes) -> list[ParsedItem]:
    points: list[tuple[float, ...]] = []
    segments: list[list[tuple[float, ...]]] = []
    session: dict[str, Any] = {}
    file_type: object = None
    course_name: str | None = None
    first_ts = last_ts = NAN  # every record's time, with or without a position
    try:
        reader = fitdecode.FitReader(
            source if isinstance(source, Path) else io.BytesIO(source),
            check_crc=fitdecode.CrcCheck.WARN,
            error_handling=fitdecode.ErrorHandling.WARN,
        )
        with reader:
            for frame in reader:
                if not isinstance(frame, fitdecode.FitDataMessage):
                    continue
                if frame.name == "record":
                    values = {f.name: f.value for f in frame.fields}
                    ts = _ts(values.get("timestamp"))
                    if not math.isnan(ts):
                        first_ts = ts if math.isnan(first_ts) else min(first_ts, ts)
                        last_ts = ts if math.isnan(last_ts) else max(last_ts, ts)
                    lat, lon = values.get("position_lat"), values.get("position_long")
                    if not isinstance(lat, int) or not isinstance(lon, int):
                        continue  # indoor records or GPS dropouts
                    ele = values.get("enhanced_altitude", values.get("altitude"))
                    points.append((
                        lat * SEMICIRCLE_DEG, lon * SEMICIRCLE_DEG, _num(ele),
                        _ts(values.get("timestamp")), _num(values.get("heart_rate")),
                        _num(values.get("cadence")), _num(values.get("power")),
                    ))  # fmt: skip
                elif frame.name == "event":
                    values = {f.name: f.value for f in frame.fields}
                    # a stopped timer ends a segment (the gap is not part of the distance)
                    if values.get("event") == "timer" and values.get("event_type") in (
                        "stop_all", "stop"
                    ) and points:  # fmt: skip
                        segments.append(points)
                        points = []
                elif frame.name == "file_id":
                    file_type = frame.get_value("type", fallback=None)
                elif frame.name == "course":
                    course_name = frame.get_value("name", fallback=None)
                elif frame.name == "session" and not session:
                    session = {f.name: f.value for f in frame.fields}
    except (fitdecode.FitError, EOFError, OSError, ValueError) as e:
        raise ParseError(tr("Ungültige FIT-Datei: {0}", e)) from e
    if points:
        segments.append(points)
    if not session and not any(segments):
        raise ParseError(tr("Die FIT-Datei enthält keine Aktivität."))

    sport, sub_sport = session.get("sport"), session.get("sub_sport")
    track = track_from_points(
        course_name if isinstance(course_name, str) else None, None,
        fit_activity_type(sport, sub_sport), segments,
    )  # fmt: skip
    if track is None:
        return []  # indoor activity without positions: nothing to draw
    if file_type in ("course", 6):  # a course (e.g. our own FIT export) is a plan
        track.planned = True
    overrides = {
        "distance_m": session.get("total_distance"),
        "duration_s": session.get("total_elapsed_time"),
        "moving_s": session.get("total_timer_time"),
        "ascent_m": session.get("total_ascent"),
        "descent_m": session.get("total_descent"),
        "calories": session.get("total_calories"),
        "hr_avg": session.get("avg_heart_rate"),
        "hr_max": session.get("max_heart_rate"),
        "cadence_avg": session.get("avg_cadence"),
        "power_avg": session.get("avg_power"),
        "speed_avg": session.get("enhanced_avg_speed", session.get("avg_speed")),
    }
    track.overrides = {k: float(v) for k, v in overrides.items() if isinstance(v, int | float)}
    start = _ts(session.get("start_time"))
    # The session's start must fit the recorded times (GPS time of every record). Some devices
    # write another moment there (an eTrex 35 via Garmin Connect: 23:50 for a walk recorded
    # 18:00-19:07); then the records win, else list, filters and detail chart disagree.
    if (
        not math.isnan(start)
        and not math.isnan(first_ts)
        and not (first_ts - START_SLACK_S <= start <= last_ts)
    ):
        start = first_ts
    if not math.isnan(start):
        track.overrides["start_time"] = start
    return [track]


def _zones(values: Any) -> list[float] | None:
    """Garmin's time in heart rate zones (s) as zones 1-5. FIT often adds the time below
    zone 1 in front (6 values): it counts as zone 1."""
    if not isinstance(values, list | tuple):
        return None
    z = [float(v) if isinstance(v, int | float) else 0.0 for v in values]
    if len(z) == 6:
        z = [z[0] + z[1], *z[2:]]
    return z if len(z) == 5 and sum(z) > 0 else None


def fit_summary(source: Path | bytes | str) -> dict[str, Any]:
    """What Garmin's activity list says about an activity, read from its own FIT file (session
    totals, training effect, heart rate zones, strength sets) - also for indoor activities
    without positions. Unknown or missing fields are left out."""
    session: dict[str, Any] = {}
    zones: list[float] | None = None
    sets = reps = 0
    path = Path(source) if isinstance(source, str) else source
    try:
        reader = fitdecode.FitReader(
            path if isinstance(path, Path) else io.BytesIO(path),
            check_crc=fitdecode.CrcCheck.WARN,
            error_handling=fitdecode.ErrorHandling.WARN,
        )
        with reader:
            for frame in reader:
                if not isinstance(frame, fitdecode.FitDataMessage):
                    continue
                if frame.name == "session" and not session:
                    session = {f.name: f.value for f in frame.fields}
                elif frame.name == "time_in_zone" and zones is None:
                    values = {f.name: f.value for f in frame.fields}
                    if values.get("reference_mesg") in ("session", 18):
                        zones = _zones(values.get("time_in_hr_zone"))
                elif frame.name == "set":
                    values = {f.name: f.value for f in frame.fields}
                    if values.get("set_type") in ("active", 1):
                        sets += 1
                        r = values.get("repetitions")
                        reps += int(r) if isinstance(r, int | float) else 0
    except (fitdecode.FitError, EOFError, OSError, ValueError):
        return {}

    def num(key: str) -> float | None:
        v = session.get(key)
        return float(v) if isinstance(v, int | float) and v >= 0 else None

    out: dict[str, Any] = {
        "calories": num("total_calories"), "avg_hr": num("avg_heart_rate"),
        "max_hr": num("max_heart_rate"), "te_aerobic": num("total_training_effect"),
        "te_anaerobic": num("total_anaerobic_training_effect"),
        "training_load": num("training_load_peak"), "moving_s": num("total_timer_time"),
        "ascent_m": num("total_ascent"),
    }  # fmt: skip
    zones = zones or _zones(session.get("time_in_hr_zone"))
    if zones:
        out["hr_zones"] = json.dumps([round(z) for z in zones])
    if sets:
        out["sets"], out["reps"] = sets, reps or None
    return {k: v for k, v in out.items() if v is not None}
