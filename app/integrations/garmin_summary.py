"""Garmin's summary of each activity, also of those without a track (strength training,
treadmill, manual entries).

The activity list the sync reads anyway carries it, so it costs no extra request. The raw entry
is kept (``garmin_activities.summary``, the API is unofficial and its fields may change); the
columns hold what the app reads. Activities without a track count in the statistics and get a
detail view of their own, but never show up on the map.
"""

import json
import sqlite3
from pathlib import Path
from typing import Any

from app.i18n import tr
from app.ingest.types import map_activity_type

# 2: heart rate etc. from the indexed FIT where the summary lacks it; 3: items also by start
PAYLOAD_VERSION = 3
ZONES = 5

# Garmin's training effect labels ("primary benefit") -> German
EFFECTS = {
    "RECOVERY": "Erholung",
    "BASE": "Grundlage",
    "AEROBIC_BASE": "Grundlage",
    "TEMPO": "Tempo",
    "LACTATE_THRESHOLD": "Schwelle",
    "THRESHOLD": "Schwelle",
    "VO2MAX": "VO2max",
    "ANAEROBIC_CAPACITY": "Anaerob",
    "ANAEROBIC": "Anaerob",
    "SPEED": "Sprint",
    "SPRINT": "Sprint",
    "ANAEROBIC_SPEED": "Sprint",
    "NO_BENEFIT": "Kein Effekt",
}

# columns filled from the list entry (name -> Garmin's keys, the first one present wins)
_FIELDS: dict[str, tuple[str, ...]] = {
    "calories": ("calories",),
    "avg_hr": ("averageHR", "avgHr"),
    "max_hr": ("maxHR", "maxHr"),
    "training_load": ("activityTrainingLoad",),
    "te_aerobic": ("aerobicTrainingEffect",),
    "te_anaerobic": ("anaerobicTrainingEffect",),
    "intensity_moderate": ("moderateIntensityMinutes",),
    "intensity_vigorous": ("vigorousIntensityMinutes",),
    "moving_s": ("movingDuration",),
    "ascent_m": ("elevationGain",),
}
COLUMNS = (*_FIELDS, "te_label", "hr_zones", "sets", "reps")


def _num(value: Any) -> float | None:
    return float(value) if isinstance(value, int | float) and value >= 0 else None


def parse(raw: dict[str, Any] | None) -> dict[str, Any]:
    """The columns of one list entry (missing or odd values -> None, never an error)."""
    out: dict[str, Any] = dict.fromkeys(COLUMNS)
    if not isinstance(raw, dict):
        return out
    for column, keys in _FIELDS.items():
        out[column] = next((v for k in keys if (v := _num(raw.get(k))) is not None), None)
    label = raw.get("trainingEffectLabel")
    out["te_label"] = label if isinstance(label, str) and label else None
    zones = [_num(raw.get(f"hrTimeInZone_{i}")) for i in range(1, ZONES + 1)]
    if any(z is not None for z in zones):
        out["hr_zones"] = json.dumps([round(z or 0) for z in zones])
    sets = _num(raw.get("activeSets")) or _num(raw.get("totalSets"))
    out["sets"] = int(sets) if sets is not None else None
    reps = _num(raw.get("totalReps"))
    out["reps"] = int(reps) if reps is not None else None
    return out


def effect_name(label: str | None) -> str | None:
    if not label:
        return None
    return tr(EFFECTS.get(label.upper(), label.replace("_", " ").title()))


def exercise_sets(summary: str | None) -> list[dict[str, Any]]:
    """Strength training: sets per exercise from the raw entry (category, sets, reps, kg)."""
    try:
        raw = json.loads(summary or "null")
    except ValueError:
        return []
    out = []
    for e in (raw or {}).get("summarizedExerciseSets") or []:
        if not isinstance(e, dict) or not isinstance(e.get("category"), str):
            continue
        volume = _num(e.get("volume"))  # Garmin: grams x reps
        out.append({
            "category": e["category"], "sets": _num(e.get("sets")), "reps": _num(e.get("reps")),
            "volume_kg": volume / 1000 if volume else None,
        })  # fmt: skip
    return out


# a Garmin activity that has a track: its FIT/GPX was indexed (by activity id), or an item of
# the owner starts at the same time (an imported file not yet named by its id, a library copy)
HAS_TRACK_SQL = """(
    EXISTS (SELECT 1 FROM files f JOIN items i ON i.file_id = f.id
            WHERE f.owner_id = g.user_id AND f.source = 'garmin'
              AND f.garmin_activity_id = g.activity_id)
    OR EXISTS (SELECT 1 FROM items i WHERE i.owner_id = g.user_id AND i.kind = 'track'
               AND i.start_time BETWEEN g.start_time - 120 AND g.start_time + 120)
)"""

FIELDS = ["aid", "item", "type", "start", "dur", "moving", "dist", "asc", "name", "kcal",
          "hr", "hrmax", "load", "tea", "tean", "label", "zones", "imod", "ivig", "sets",
          "reps"]  # fmt: skip


def revision(conn: sqlite3.Connection, user_id: int) -> int:
    row = conn.execute(
        "SELECT summary_rev FROM garmin_state WHERE user_id = ?", (user_id,)
    ).fetchone()
    return row[0] if row else 0


def _round(v: float | None, digits: int = 0) -> float | int | None:
    if v is None:
        return None
    return round(v) if digits == 0 else round(v, digits)


def rows(conn: sqlite3.Connection, user_id: int) -> list[list[Any]]:
    """All of the user's Garmin activities with a start, newest first. ``item`` is the indexed
    activity (its type follows overrides) or None for one without a track. Values Garmin's
    summary lacks (not read yet, older watches) come from the indexed FIT where it has them:
    heart rate, calories, times - enough to estimate a load."""
    out = []
    for r in conn.execute(
        # the indexed item: by activity id, else (a file not named by its id, e.g. imported
        # from the export) the track of the owner starting at the same time
        "WITH m AS (SELECT g.activity_id AS aid, COALESCE("
        " (SELECT i2.id FROM files f JOIN items i2 ON i2.file_id = f.id "
        "  WHERE f.owner_id = g.user_id AND f.source = 'garmin' "
        "  AND f.garmin_activity_id = g.activity_id ORDER BY i2.idx_in_file LIMIT 1), "
        " (SELECT i3.id FROM items i3 WHERE i3.owner_id = g.user_id AND i3.kind = 'track' "
        "  AND i3.start_time BETWEEN g.start_time - 120 AND g.start_time + 120 LIMIT 1)"
        ") AS item_id FROM garmin_activities g WHERE g.user_id = :u) "
        "SELECT g.*, i.id AS item_id, t.key AS item_type, i.hr_avg AS i_hr, i.hr_max AS i_hrmax, "
        "i.calories AS i_kcal, i.duration_s AS i_dur, i.moving_s AS i_moving, "
        "i.ascent_m AS i_asc, "
        f"{HAS_TRACK_SQL} AS has_track "
        "FROM garmin_activities g JOIN m ON m.aid = g.activity_id "
        "LEFT JOIN items i ON i.id = m.item_id "
        "LEFT JOIN type_overrides o ON o.item_id = i.id "
        "LEFT JOIN activity_types t ON t.id = COALESCE(o.type_id, i.type_id) "
        "WHERE g.user_id = :u AND g.start_time IS NOT NULL ORDER BY g.start_time DESC",
        {"u": user_id},
    ):

        def pick(own: str, fallback: str, r: sqlite3.Row = r) -> Any:
            return r[own] if r[own] is not None else r[fallback]

        out.append([
            r["activity_id"],
            # no track: None; with a track, but indexed under another id (an imported file, a
            # library copy): 0 - then the map's item counts, this summary only adds its values
            r["item_id"] if r["item_id"] is not None else (0 if r["has_track"] else None),
            # the map's type (the user may have changed it), else Garmin's
            r["item_type"] or map_activity_type(r["type_key"]),
            _round(r["start_time"]), _round(pick("duration_s", "i_dur")),
            _round(pick("moving_s", "i_moving")), _round(r["distance_m"]),
            _round(pick("ascent_m", "i_asc")), r["name"], _round(pick("calories", "i_kcal")),
            _round(pick("avg_hr", "i_hr")), _round(pick("max_hr", "i_hrmax")),
            _round(r["training_load"], 1), _round(r["te_aerobic"], 1),
            _round(r["te_anaerobic"], 1), r["te_label"],
            json.loads(r["hr_zones"]) if r["hr_zones"] else None,
            _round(r["intensity_moderate"]), _round(r["intensity_vigorous"]), r["sets"],
            r["reps"],
        ])  # fmt: skip
    return out


def payload(conn: sqlite3.Connection, user_id: int) -> bytes:
    data = {"v": PAYLOAD_VERSION, "fields": FIELDS, "rows": rows(conn, user_id)}
    return json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode()


def has_activities(conn: sqlite3.Connection, user_id: int) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM garmin_activities WHERE user_id = ? LIMIT 1", (user_id,)
        ).fetchone()
        is not None
    )


# ------------------------------------------------------------------ from the FIT file

FIT_COLUMNS = ("calories", "avg_hr", "max_hr", "te_aerobic", "te_anaerobic", "training_load",
               "moving_s", "ascent_m", "hr_zones", "sets", "reps")  # fmt: skip


def fit_file(folder: Path, activity_id: int) -> Path | None:
    """The activity's FIT in the Garmin folder (after an edit in Garmin: ``.fit.orig``)."""
    for name in (f"{activity_id}.fit", f"{activity_id}.fit.orig"):
        if (folder / name).exists():
            return folder / name
    return None


def fit_candidates(conn: sqlite3.Connection, user_id: int, limit: int) -> list[int]:
    """Activities Garmin's list told nothing about (yet), whose FIT was not read so far."""
    return [
        r[0]
        for r in conn.execute(
            "SELECT activity_id FROM garmin_activities WHERE user_id = ? AND fit_read = 0 "
            "AND calories IS NULL AND avg_hr IS NULL ORDER BY start_time DESC LIMIT ?",
            (user_id, limit),
        )
    ]


def apply_fit(conn: sqlite3.Connection, user_id: int, activity_id: int, values: dict) -> None:
    """The FIT's values where the list had none (a later list summary still wins)."""
    cols = [c for c in FIT_COLUMNS if c in values]
    sets = "".join(f"{c} = COALESCE({c}, ?), " for c in cols)
    conn.execute(
        f"UPDATE garmin_activities SET {sets}fit_read = 1 WHERE user_id = ? AND activity_id = ?",
        (*(values[c] for c in cols), user_id, activity_id),
    )
    if cols:
        conn.execute(
            "UPDATE garmin_state SET summary_rev = summary_rev + 1 WHERE user_id = ?", (user_id,)
        )
