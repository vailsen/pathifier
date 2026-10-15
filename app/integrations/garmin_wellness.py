"""Garmin health values for the dashboard ("Gesundheit"): resting heart rate, weight, VO2max,
sleep score, blood pressure and steps - one value per metric and day.

HRV (heart rate variability at night, only newer watches) is fetched the same way; without
data the dashboard hides its widget.

Garmin has range endpoints for all of them (``KINDS``: days per request). The day's average
pulse was dropped: it needs one request per day, Garmin answers days without data with an
error, and it mostly says how much one trained that day.

The history fills in step by step: every sync first refreshes the last days (today's steps
grow, a weight can be entered later), then goes further back, all within a request budget
shared round robin by the sources. So a first sync shows recent values at once and never
hammers Garmin; the rest follows with the next syncs.

Parsing is defensive: the endpoints are unofficial and their JSON may change. Unknown shapes
yield no values, never an exception.
"""

import json
import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from app.config import local_tz

PAYLOAD_VERSION = 1
CALLS_PER_SYNC = 150  # requests per sync for all sources together (28 days ... 1 year each)
RECENT_DAYS = 7  # refreshed on every sync
HISTORY_MIN_DAYS = 365  # at least this far back, else back to the first activity ...
HISTORY_MAX_DAYS = 10 * 365  # ... but not further than this
# Garmin's HRV status came with the 2022 watches (Forerunner 255/955, Fenix 7, ...): no use
# asking for older nights - and a watch without it answers empty, so this bounds the cost
HRV_SINCE = date(2022, 1, 1)

Row = tuple[str, str, float]  # (day, metric, value)


def _day(value: Any) -> str | None:
    """'YYYY-MM-DD' from Garmin's calendarDate / local timestamp strings."""
    if not isinstance(value, str) or len(value) < 10:
        return None
    try:
        return date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        return None


def _num(value: Any, low: float = 0, high: float = 1e9) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if low < value < high else None


def _rows(raw: Any, key: str | None = None) -> list[dict]:
    if key is not None:
        raw = raw.get(key) if isinstance(raw, dict) else None
    return [r for r in raw if isinstance(r, dict)] if isinstance(raw, list) else []


def parse_steps(raw: Any) -> list[Row]:
    out: list[Row] = []
    for r in _rows(raw):
        day = _day(r.get("calendarDate"))
        steps = _num(r.get("totalSteps"), -1)
        if day and steps is not None:
            out.append((day, "steps", steps))
            goal = _num(r.get("stepGoal"))
            if goal is not None:
                out.append((day, "step_goal", goal))
    return out


def parse_rhr(raw: Any) -> list[Row]:
    out: list[Row] = []
    for r in _rows(raw):
        day, bpm = _day(r.get("calendarDate")), _num(r.get("value"), 15, 250)
        if day and bpm is not None:
            out.append((day, "rhr", bpm))
    return out


def parse_sleep(raw: Any) -> list[Row]:
    out: list[Row] = []
    for r in _rows(raw):
        day = _day(r.get("calendarDate"))
        values = r.get("values") if isinstance(r.get("values"), dict) else r
        score = values.get("sleepScore")
        if isinstance(score, dict):  # {"value": 81, ...} in some variants
            score = score.get("value")
        score = _num(score, 0, 101)
        if day and score is not None:
            out.append((day, "sleep", score))
            secs = _num(values.get("totalSleepTimeInSeconds"), 0, 86400)
            if secs is not None:
                out.append((day, "sleep_h", secs / 3600))
    return out


def parse_vo2max(raw: Any) -> list[Row]:
    out: list[Row] = []
    for r in _rows([raw] if isinstance(raw, dict) else raw):
        for key, metric in (("generic", "vo2max"), ("cycling", "vo2max_bike")):
            part = r.get(key)
            if not isinstance(part, dict):
                continue
            day = _day(part.get("calendarDate"))
            value = _num(part.get("vo2MaxPreciseValue"), 5, 100) or _num(
                part.get("vo2MaxValue"), 5, 100
            )
            if day and value is not None:
                out.append((day, metric, value))
    return out


# body composition from the same weighings (a smart scale; manual entries have only the weight):
# metric -> (Garmin field, lowest, highest, factor to the stored unit)
BODY = {
    "weight": ("weight", 1000, 500000, 0.001),  # grams -> kg
    "body_fat": ("bodyFat", 1, 80, 1.0),  # %
    "muscle": ("muscleMass", 5000, 150000, 0.001),  # grams -> kg
    "bone": ("boneMass", 500, 10000, 0.001),  # grams -> kg
    "bmi": ("bmi", 10, 70, 1.0),
    "body_water": ("bodyWater", 20, 85, 1.0),  # %
}


def parse_weight(raw: Any) -> list[Row]:
    """Weight and body composition: per day and value the day's last weighing that has it
    (Garmin stores grams)."""
    last: dict[tuple[str, str], tuple[float, float]] = {}
    for r in _rows(raw, "dateWeightList"):
        day = _day(r.get("calendarDate"))
        if not day:
            continue
        at = _num(r.get("date")) or _num(r.get("timestampGMT")) or 0
        for metric, (field, low, high, factor) in BODY.items():
            v = _num(r.get(field), low, high)
            if v is None:
                continue
            key = (day, metric)
            if key not in last or at >= last[key][0]:
                last[key] = (at, round(v * factor, 2))
    return [(day, metric, v) for (day, metric), (_, v) in sorted(last.items())]


def parse_hrv(raw: Any) -> list[Row]:
    """HRV status per night: the night's mean, the 7-day mean and the personal normal range
    ("balanced" baseline), all in ms."""
    out: list[Row] = []
    for r in _rows(raw, "hrvSummaries"):
        day = _day(r.get("calendarDate"))
        night = _num(r.get("lastNightAvg"), 1, 400)
        if not day or night is None:
            continue
        out.append((day, "hrv", night))
        week = _num(r.get("weeklyAvg"), 1, 400)
        if week is not None:
            out.append((day, "hrv_week", week))
        base = r.get("baseline") if isinstance(r.get("baseline"), dict) else {}
        low, high = _num(base.get("balancedLow"), 1, 400), _num(base.get("balancedUpper"), 1, 400)
        if low is not None and high is not None and low < high:
            out += [(day, "hrv_low", low), (day, "hrv_high", high)]
    return out


def parse_bp(raw: Any) -> list[Row]:
    """Mean of each day's measurements (systolic, diastolic, pulse)."""
    days: dict[str, list[tuple[float, float, float | None]]] = {}
    for summary in _rows(raw, "measurementSummaries"):
        for m in _rows(summary, "measurements"):
            day = _day(m.get("measurementTimestampLocal")) or _day(summary.get("startDate"))
            sys_, dia = _num(m.get("systolic"), 40, 300), _num(m.get("diastolic"), 20, 200)
            if day and sys_ is not None and dia is not None:
                days.setdefault(day, []).append((sys_, dia, _num(m.get("pulse"), 15, 250)))
    out: list[Row] = []
    for day, ms in sorted(days.items()):
        out.append((day, "bp_sys", sum(m[0] for m in ms) / len(ms)))
        out.append((day, "bp_dia", sum(m[1] for m in ms) / len(ms)))
        pulses = [m[2] for m in ms if m[2] is not None]
        if pulses:
            out.append((day, "bp_pulse", sum(pulses) / len(pulses)))
    return out


@dataclass(frozen=True)
class Kind:
    key: str
    chunk: int  # days per request
    metrics: tuple[str, ...]
    parse: Callable[[Any], list[Row]]


KINDS: dict[str, Kind] = {
    k.key: k
    for k in (
        Kind("steps", 28, ("steps", "step_goal"), parse_steps),
        Kind("rhr", 180, ("rhr",), parse_rhr),
        Kind("sleep", 28, ("sleep", "sleep_h"), parse_sleep),
        Kind("vo2max", 28, ("vo2max", "vo2max_bike"), parse_vo2max),
        Kind(
            "weight",
            365,
            ("weight", "body_fat", "muscle", "bone", "bmi", "body_water"),
            parse_weight,
        ),
        Kind("bp", 365, ("bp_sys", "bp_dia", "bp_pulse"), parse_bp),
        Kind("hrv", 28, ("hrv", "hrv_week", "hrv_low", "hrv_high"), parse_hrv),
    )
}
METRICS = tuple(m for k in KINDS.values() for m in k.metrics)
DECIMALS = {
    "weight": 1,
    "body_fat": 1,
    "muscle": 1,
    "bmi": 1,
    "body_water": 1,
    "bone": 1,
    "vo2max": 1,
    "vo2max_bike": 1,
    "sleep_h": 1,
}  # others: whole numbers


# ------------------------------------------------------------------ what to fetch


def history_start(kind: str, today: date, first_activity: date | None) -> date:
    """How far back a source goes: back to the first Garmin activity, at least a year, at most
    ten years; HRV not before it existed."""
    start = min(first_activity or today, today - timedelta(days=HISTORY_MIN_DAYS - 1))
    start = max(start, today - timedelta(days=HISTORY_MAX_DAYS - 1))
    return max(start, min(HRV_SINCE, today)) if kind == "hrv" else start


def requests(
    kind: Kind, fetched: tuple[date, date] | None, today: date, start: date
) -> Iterator[tuple[date, date]]:
    """The date ranges to fetch for one source, in order: the recent days (oldest first, so
    an interrupted run leaves no hole), then the history going back (newest first)."""
    if fetched is None:
        lo, oldest = max(start, today - timedelta(days=min(kind.chunk, RECENT_DAYS) - 1)), None
    else:
        oldest, newest = fetched
        lo = max(oldest, min(newest, today) - timedelta(days=RECENT_DAYS - 1))
    day = lo
    while day <= today:
        end = min(day + timedelta(days=kind.chunk - 1), today)
        yield day, end
        day = end + timedelta(days=1)
    end = (oldest or lo) - timedelta(days=1)
    while end >= start:
        begin = max(start, end - timedelta(days=kind.chunk - 1))
        yield begin, end
        end = begin - timedelta(days=1)


# ------------------------------------------------------------------ storage


def fetched_range(conn: sqlite3.Connection, user_id: int, kind: str) -> tuple[date, date] | None:
    row = conn.execute(
        "SELECT oldest, newest FROM garmin_wellness_state WHERE user_id = ? AND kind = ?",
        (user_id, kind),
    ).fetchone()
    return (date.fromisoformat(row[0]), date.fromisoformat(row[1])) if row else None


def store(
    conn: sqlite3.Connection, user_id: int, kind: Kind, start: date, end: date, rows: list[Row]
) -> bool:
    """Replace the source's values in [start, end] by ``rows`` and record the range as
    fetched. True (and a new revision) if the values changed or the history grew."""
    lo, hi = start.isoformat(), end.isoformat()
    marks = ",".join("?" for _ in kind.metrics)
    new = {(d, m): round(v, 3) for d, m, v in rows if lo <= d <= hi and m in kind.metrics}
    old = {
        (r[0], r[1]): r[2]
        for r in conn.execute(
            f"SELECT day, metric, value FROM garmin_wellness WHERE user_id = ? "
            f"AND metric IN ({marks}) AND day BETWEEN ? AND ?",
            (user_id, *kind.metrics, lo, hi),
        )
    }
    before = fetched_range(conn, user_id, kind.key)
    # new values, or the history went further back (the "still loading" hint changes)
    changed = new != old or before is None or start < before[0]
    if new != old:
        conn.execute(
            f"DELETE FROM garmin_wellness WHERE user_id = ? AND metric IN ({marks}) "
            f"AND day BETWEEN ? AND ?",
            (user_id, *kind.metrics, lo, hi),
        )
        conn.executemany(
            "INSERT INTO garmin_wellness (user_id, metric, day, value) VALUES (?, ?, ?, ?)",
            [(user_id, m, d, v) for (d, m), v in new.items()],
        )
    if changed:
        conn.execute(
            "INSERT INTO garmin_state (user_id, wellness_rev) VALUES (?, 1) ON CONFLICT "
            "(user_id) DO UPDATE SET wellness_rev = wellness_rev + 1",
            (user_id,),
        )
    conn.execute(
        "INSERT INTO garmin_wellness_state (user_id, kind, oldest, newest) VALUES (?, ?, ?, ?) "
        "ON CONFLICT (user_id, kind) DO UPDATE SET oldest = min(oldest, excluded.oldest), "
        "newest = max(newest, excluded.newest)",
        (user_id, kind.key, lo, hi),
    )
    return changed


def revision(conn: sqlite3.Connection, user_id: int) -> int:
    row = conn.execute(
        "SELECT wellness_rev FROM garmin_state WHERE user_id = ?", (user_id,)
    ).fetchone()
    return row[0] if row else 0


def pending(conn: sqlite3.Connection, user_id: int, today: date) -> dict[str, str]:
    """Metrics whose history is still being fetched: {metric: first day fetched so far}."""
    first = first_activity_day(conn, user_id, local_tz())
    out: dict[str, str] = {}
    for key, kind in KINDS.items():
        fetched = fetched_range(conn, user_id, key)
        if fetched and fetched[0] > history_start(key, today, first):
            out |= dict.fromkeys(kind.metrics, fetched[0].isoformat())
    return out


def payload(conn: sqlite3.Connection, user_id: int) -> bytes:
    """All of the user's values as one array per metric, index = days since ``start``
    (null where there is none): {v, start, days, series: {metric: [...]}, pending}."""
    waiting = pending(conn, user_id, datetime.now(local_tz()).date())
    rows = conn.execute(
        "SELECT metric, day, value FROM garmin_wellness WHERE user_id = ? ORDER BY day",
        (user_id,),
    ).fetchall()
    if not rows:
        empty = {"v": PAYLOAD_VERSION, "start": None, "days": 0, "series": {}, "pending": waiting}
        return json.dumps(empty).encode()
    first = date.fromisoformat(rows[0][1])
    days = (date.fromisoformat(rows[-1][1]) - first).days + 1
    series: dict[str, list] = {}
    for metric, day, value in rows:
        if metric not in METRICS:
            continue
        values = series.setdefault(metric, [None] * days)
        digits = DECIMALS.get(metric, 0)
        values[(date.fromisoformat(day) - first).days] = (
            round(value, digits) if digits else round(value)
        )
    data = {"v": PAYLOAD_VERSION, "start": first.isoformat(), "days": days, "series": series,
            "pending": waiting}  # fmt: skip
    return json.dumps(data, separators=(",", ":")).encode()


def first_activity_day(conn: sqlite3.Connection, user_id: int, tz: Any) -> date | None:
    row = conn.execute(
        "SELECT min(start_time) FROM garmin_activities WHERE user_id = ?", (user_id,)
    ).fetchone()
    return datetime.fromtimestamp(row[0], tz).date() if row and row[0] else None


def available(conn: sqlite3.Connection, user_id: int) -> bool:
    """Whether the dashboard offers the health widgets: Garmin connected or values stored."""
    return bool(
        conn.execute(
            "SELECT 1 FROM credentials WHERE user_id = ? AND service = 'garmin' "
            "UNION ALL SELECT 1 FROM garmin_wellness WHERE user_id = ? LIMIT 1",
            (user_id, user_id),
        ).fetchone()
    )
