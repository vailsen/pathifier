"""Fitness on the home loops: the same route again and again (a group of similar tours, see
``series``), so speed per heartbeat compares like with like - no lab test needed.

Per tour: metres per heartbeat = moving speed (m/min) / average heart rate (beats/min). On the
same loop a rising value means the same pace costs fewer beats. Groups are private (they hold
Garmin data): only the owner's own.
"""

import sqlite3
from collections import Counter

from app.i18n import group_name
from app.library import repo
from app.library.styles import Resolver, load_links, load_styles, load_visibility

MIN_TOURS = 4  # tours with heart rate a group needs for a trend
TOP = 6
SAME_START_S = 120  # a Garmin activity and its library copy: one point


def loop_fitness(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    """The groups with the most tours with heart rate: [{id, name, type, points: [[start,
    metres per beat, item id]]}], points oldest first."""
    resolver = Resolver(
        load_styles(conn, {user_id}), load_visibility(conn, user_id), load_links(conn, {user_id}),
        viewer=user_id,
    )  # fmt: skip
    rows = conn.execute(
        "SELECT m.series_id, s.name AS series_name, i.id, i.file_id, f.rel_path, i.start_time, "
        "i.distance_m, COALESCE(i.moving_s, i.duration_s) AS moving, i.hr_avg, t.key AS type "
        "FROM merged_members m JOIN series s ON s.id = m.series_id "
        "JOIN items i ON i.id = m.item_id JOIN files f ON f.id = i.file_id "
        "LEFT JOIN type_overrides o ON o.item_id = i.id "
        "LEFT JOIN activity_types t ON t.id = COALESCE(o.type_id, i.type_id) "
        "WHERE s.owner_id = ? AND s.merged_into IS NULL AND s.hidden = 0 AND i.owner_id = ? "
        "AND i.hr_avg > 0 AND i.distance_m > 0 AND COALESCE(i.moving_s, i.duration_s) > 0 "
        f"AND i.start_time IS NOT NULL AND {repo.RECORDED_SQL} = 1 "
        "ORDER BY i.start_time",
        (user_id, user_id),
    ).fetchall()
    groups: dict[int, dict] = {}
    for r in rows:
        if resolver.hidden(user_id, r["rel_path"], r["file_id"], r["id"]):
            continue
        new = {"id": r["series_id"], "name": r["series_name"], "types": Counter(), "points": []}
        g = groups.setdefault(r["series_id"], new)
        if g["points"] and r["start_time"] - g["points"][-1][0] < SAME_START_S:
            continue  # the same tour twice (a Garmin activity and its library copy)
        per_beat = r["distance_m"] / r["moving"] * 60 / r["hr_avg"]  # (m/min) / (beats/min)
        g["points"].append([round(r["start_time"]), round(per_beat, 3), r["id"]])
        g["types"][r["type"] or "other"] += 1
    out = [
        {
            "id": g["id"],
            "name": group_name(g["name"]),
            "type": g["types"].most_common(1)[0][0],
            "points": g["points"],
        }
        for g in groups.values()
        if len(g["points"]) >= MIN_TOURS
    ]
    out.sort(key=lambda g: -len(g["points"]))
    return out[:TOP]
