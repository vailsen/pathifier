"""GPX in the library vs. FIT from Garmin: the same tour is shown and counted once.

A library track is a twin of a Garmin activity of the same owner if it starts within three
minutes, lasts about as long and starts at the same place. The library copy wins: it carries
the user's title, folder, notes and shares, and it is what others see. The Garmin twin stays in
the Garmin tree (marked "in der Bibliothek") but is left out of the map and the statistics.
``items.duplicate_of`` sits on the library item and points to its Garmin twin.
"""

import bisect
import math
import sqlite3

from app.ingest.geometry import decode_polyline
from app.library.repo import RECORDED_SQL

MAX_START_DIFF_S = 180
MAX_DURATION_RATIO = 1.15
MAX_START_DIST_M = 300


def _first_point(geom: str | None) -> tuple[float, float] | None:
    if not geom:
        return None
    # the first point of an encoded polyline sits in its first few characters
    points = decode_polyline(geom[:24])
    return points[0] if points else None


def _dist_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat = math.radians((a[0] + b[0]) / 2)
    return 6_371_000 * math.hypot(
        math.radians(b[0] - a[0]), math.radians(b[1] - a[1]) * math.cos(lat)
    )


def _similar_duration(a: float | None, b: float | None) -> bool:
    if not a or not b:
        return True  # unknown duration does not veto the match
    return max(a, b) / min(a, b) <= MAX_DURATION_RATIO


def find_duplicates(conn: sqlite3.Connection, owner_id: int) -> dict[int, int]:
    """library item id -> Garmin item id"""
    rows = conn.execute(
        "SELECT i.id, f.source, i.start_time, i.duration_s, i.geom_overview FROM items i "
        "JOIN files f ON f.id = i.file_id WHERE i.owner_id = ? AND i.kind = 'track' "
        f"AND i.start_time IS NOT NULL AND {RECORDED_SQL} = 1",  # planned times are made up
        (owner_id,),
    ).fetchall()
    garmin = sorted((r for r in rows if r["source"] == "garmin"), key=lambda r: r["start_time"])
    starts = [r["start_time"] for r in garmin]
    result: dict[int, int] = {}
    for lib in (r for r in rows if r["source"] == "library"):
        lo = bisect.bisect_left(starts, lib["start_time"] - MAX_START_DIFF_S)
        hi = bisect.bisect_right(starts, lib["start_time"] + MAX_START_DIFF_S)
        best, best_diff = None, None
        p = _first_point(lib["geom_overview"])
        for g in garmin[lo:hi]:
            if not _similar_duration(lib["duration_s"], g["duration_s"]):
                continue
            q = _first_point(g["geom_overview"])
            if p and q and _dist_m(p, q) > MAX_START_DIST_M:
                continue
            diff = abs(g["start_time"] - lib["start_time"])
            if best_diff is None or diff < best_diff:
                best, best_diff = g["id"], diff
        if best is not None:
            result[lib["id"]] = best
    return result


def link_duplicates(conn: sqlite3.Connection, owner_id: int, rev: int) -> int:
    """Store the current duplicate links; returns how many items changed."""
    wanted = find_duplicates(conn, owner_id)
    current = {
        r[0]: r[1]
        for r in conn.execute(
            "SELECT id, duplicate_of FROM items WHERE owner_id = ? AND duplicate_of IS NOT NULL",
            (owner_id,),
        )
    }
    changes = {
        i: wanted.get(i) for i in set(wanted) | set(current) if wanted.get(i) != current.get(i)
    }
    conn.executemany(
        "UPDATE items SET duplicate_of = ?, updated_rev = ? WHERE id = ?",
        [(target, rev, item) for item, target in changes.items()],
    )
    # the Garmin side's "has a library twin" flag changed too (old and new twins)
    twins = {t for i in changes for t in (current.get(i), wanted.get(i)) if t is not None}
    conn.executemany("UPDATE items SET updated_rev = ? WHERE id = ?", [(rev, t) for t in twins])
    return len(changes)
