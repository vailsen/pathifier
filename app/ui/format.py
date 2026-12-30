"""Number and date formatting for the UI, in its language."""

from datetime import UTC, datetime

from app.config import local_tz
from app.i18n import SOURCE, current, tr


def _num(value: float, digits: int = 0) -> str:
    text = f"{value:,.{digits}f}"
    return text.replace(",", " ").replace(".", ",") if current() == SOURCE else text


def km(meters: float | None) -> str:
    return "–" if meters is None else f"{_num(meters / 1000, 1)} km"


def meters(value: float | None) -> str:
    return "–" if value is None else f"{_num(value)} m"


def duration(seconds: float | None) -> str:
    if seconds is None:
        return "–"
    h, m = divmod(round(seconds / 60), 60)  # 3 h 59.8 min is 4 h 00 min, never "3 h 60 min"
    return f"{h} h {m:02d} min" if h else f"{m} min"


def speed(ms: float | None) -> str:
    return "–" if ms is None else f"{_num(ms * 3.6, 1)} km/h"


def pace(kmh: float | None) -> str:
    """Tempo as runners read it: 5:23 /km (minutes per kilometre)."""
    if not kmh or kmh < 1:
        return "–"
    seconds = round(3600 / kmh)
    return f"{seconds // 60}:{seconds % 60:02d} /km"


def tempo(kmh: float | None, as_pace: bool) -> str:
    return pace(kmh) if as_pace else ("–" if kmh is None else f"{_num(kmh, 1)} km/h")


def decimal(value: float | None, digits: int = 1) -> str:
    return "–" if value is None else _num(value, digits)


def number(value: float | None, unit: str) -> str:
    return "–" if value is None else f"{_num(value)} {unit}"


def date_time(ts: float | None) -> str:
    if ts is None:
        return tr("ohne Datum")
    return datetime.fromtimestamp(ts, local_tz()).strftime(tr("%d.%m.%Y, %H:%M"))


def date(ts: float | None) -> str:
    if ts is None:
        return tr("ohne Datum")
    return datetime.fromtimestamp(ts, local_tz()).strftime(tr("%d.%m.%Y"))


def stamp(iso: str | None, empty: str = "") -> str:
    """A stored UTC time ("2025-05-01T10:00:00Z") in the local zone: 01.05.2025, 12:00."""
    if not iso:
        return empty
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return iso
    return (
        (dt if dt.tzinfo else dt.replace(tzinfo=UTC))
        .astimezone(local_tz())
        .strftime(tr("%d.%m.%Y, %H:%M"))
    )


def clock(seconds: float | None) -> str:
    """Stopwatch style for segment times: 6:32 or 1:02:10."""
    if seconds is None:
        return "–"
    h, rest = divmod(round(seconds), 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


# On foot, watches record the cadence as strides (one foot) per minute - Garmin shows steps,
# twice that; on a bike it is pedal revolutions per minute (only with a cadence sensor).
STEP_TYPES = frozenset({"hiking", "walking", "running", "trail_running"})


def cadence(value: float | None, type_key: str | None) -> tuple[str, str]:
    """(label, value) of an average cadence for this activity type."""
    if (type_key or "") in STEP_TYPES:
        return tr("Ø Schrittfrequenz"), number(
            value * 2 if value is not None else None, tr("Schritte/min")
        )
    return tr("Ø Trittfrequenz"), number(value, "U/min")
