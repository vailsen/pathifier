"""Duplicates inside one user's library: the same tour or POI in two places.

Not to be confused with Garmin twins (``dedup.py``): a library copy of a Garmin activity is
expected and handled quietly. These are files the user probably copied or imported twice.

- Tracks: same geometry and start time; or, for recordings, a start within a minute and a
  length within 3 % (the same tour from two devices or exports).
- POIs: same name at the same spot (about a metre).
"""

import sqlite3
from collections import defaultdict
from dataclasses import dataclass

from app.library.repo import RECORDED_SQL

MAX_START_DIFF_S = 60
MAX_DIST_RATIO = 1.03


@dataclass(frozen=True)
class Duplicate:
    item_id: int
    rel_path: str
    name: str | None


def find_duplicates(conn: sqlite3.Connection, owner_id: int) -> dict[int, list[Duplicate]]:
    """item id -> the other items it duplicates (library files of one owner)."""
    rows = conn.execute(
        "SELECT i.id, i.kind, i.name, i.start_time, i.distance_m, i.geom_overview, i.lon, i.lat, "
        f"f.rel_path, {RECORDED_SQL} AS recorded FROM items i JOIN files f ON f.id = i.file_id "
        "WHERE i.owner_id = ? AND f.source = 'library' AND f.status = 'ok'",
        (owner_id,),
    ).fetchall()
    groups: list[list[sqlite3.Row]] = []
    exact: dict[tuple, list[sqlite3.Row]] = defaultdict(list)
    for r in rows:
        if r["kind"] == "track" and r["geom_overview"]:
            start = round(r["start_time"]) if r["start_time"] is not None else None
            exact[("t", r["geom_overview"], start)].append(r)
        elif r["kind"] == "poi" and r["lon"] is not None:
            name = (r["name"] or "").strip().casefold()
            exact[("p", round(r["lon"], 5), round(r["lat"], 5), name)].append(r)
    groups.extend(g for g in exact.values() if len(g) > 1)

    # the same recording from two sources: start within a minute, about the same length
    timed = sorted(
        (r for r in rows if r["kind"] == "track" and r["recorded"] and r["start_time"] is not None
         and r["distance_m"]),
        key=lambda r: r["start_time"],
    )  # fmt: skip
    for i, a in enumerate(timed):
        for b in timed[i + 1 :]:
            if b["start_time"] - a["start_time"] > MAX_START_DIFF_S:
                break
            longer, shorter = (
                max(a["distance_m"], b["distance_m"]),
                min(a["distance_m"], b["distance_m"]),
            )
            if longer / shorter <= MAX_DIST_RATIO:
                groups.append([a, b])

    result: dict[int, list[Duplicate]] = defaultdict(list)
    for group in groups:
        for r in group:
            for other in group:
                if other["id"] != r["id"] and all(
                    d.item_id != other["id"] for d in result[r["id"]]
                ):
                    result[r["id"]].append(Duplicate(other["id"], other["rel_path"], other["name"]))
    return dict(result)
