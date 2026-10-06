"""Garmin FIT activities (records + session totals) via fitdecode."""

import io
import math
from pathlib import Path
from typing import Any

import fitdecode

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
        raise ParseError(f"Ungültige FIT-Datei: {e}") from e
    if points:
        segments.append(points)
    if not session and not any(segments):
        raise ParseError("Die FIT-Datei enthält keine Aktivität.")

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
    if not math.isnan(start):
        track.overrides["start_time"] = start
    return [track]
