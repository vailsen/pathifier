"""Recurring routes (commute, home loop): groups of very similar recorded tours.

Members are the owner's recorded tracks: library tracks and Garmin activities, where a Garmin
activity with a library twin is represented by its library copy. Planned routes take no part.

Two activities belong to the same series if start and end are close (same direction: the way
to work and the way back are two series), the distance is similar and the shapes match (mean
distance of 16 points resampled along both routes). Series need at least ``MIN_MEMBERS``
activities. On recompute, series keep their id, name and hidden flag by member overlap.
"""

import math
import re
import sqlite3
from dataclasses import dataclass

import numpy as np

from app.ingest.geometry import decode_polyline
from app.library.repo import RECORDED_SQL

MIN_MEMBERS = 3
ENDPOINT_M = 300.0
SHAPE_M = 250.0
DIST_RATIO = 1.15
SAMPLES = 16
CELL_DEG = 0.01  # spatial hash for candidate lookup (~1 km)


@dataclass
class _Route:
    item_id: int
    type_key: str | None
    dist: float
    xy: np.ndarray  # SAMPLES x 2, metres relative to ``origin``
    origin: tuple[float, float]  # (lat, lon) of the first point


def _resample(points: list[tuple[float, float]]) -> np.ndarray | None:
    if len(points) < 2:
        return None
    arr = np.asarray(points)
    lat0 = math.radians(arr[0, 0])
    xy = np.column_stack(
        [np.radians(arr[:, 1]) * math.cos(lat0) * 6_371_000, np.radians(arr[:, 0]) * 6_371_000]
    )
    xy -= xy[0]  # relative to the start (the route's origin)
    seg = np.hypot(*np.diff(xy, axis=0).T)
    cum = np.concatenate([[0], np.cumsum(seg)])
    if cum[-1] <= 0:
        return None
    at = np.linspace(0, cum[-1], SAMPLES)
    return np.column_stack([np.interp(at, cum, xy[:, 0]), np.interp(at, cum, xy[:, 1])])


def _shape_distance(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.mean(np.hypot(*(a - b).T)))


def _same_route(a: _Route, b: _Route) -> bool:
    if max(a.dist, b.dist) / max(1.0, min(a.dist, b.dist)) > DIST_RATIO:
        return False
    # same direction only: the way to work and the way home are two groups
    return (
        np.hypot(*(a.xy[0] - b.xy[0])) <= ENDPOINT_M
        and np.hypot(*(a.xy[-1] - b.xy[-1])) <= ENDPOINT_M
        and _shape_distance(a.xy, b.xy) <= SHAPE_M
    )


def _cell(lat: float, lon: float) -> tuple[int, int]:
    return (math.floor(lat / CELL_DEG), math.floor(lon / CELL_DEG))


def cluster_routes(conn: sqlite3.Connection, owner_id: int) -> list[list[int]]:
    rows = conn.execute(
        "SELECT i.id, i.distance_m, i.geom_overview, t.key AS type_key FROM items i "
        "JOIN files f ON f.id = i.file_id LEFT JOIN activity_types t ON t.id = i.type_id "
        "WHERE i.owner_id = ? AND i.kind = 'track' AND f.status = 'ok' "
        "AND i.geom_overview IS NOT NULL AND i.start_time IS NOT NULL "
        f"AND {RECORDED_SQL} = 1 "
        "AND NOT EXISTS (SELECT 1 FROM items d WHERE d.duplicate_of = i.id) "
        "ORDER BY i.start_time",
        (owner_id,),
    ).fetchall()
    clusters: list[list[_Route]] = []
    # both endpoints of each cluster's first route go into the grid (direction-agnostic)
    grid: dict[tuple[int, int], list[int]] = {}
    for r in rows:
        points = decode_polyline(r["geom_overview"])
        xy = _resample(points)
        if xy is None:
            continue
        route = _Route(r["id"], r["type_key"], r["distance_m"] or 0.0, xy, points[0])
        start, end = points[0], points[-1]
        candidates: set[int] = set()
        for p in (start, end):
            cy, cx = _cell(*p)
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    candidates.update(grid.get((cy + dy, cx + dx), ()))
        for ci in sorted(candidates):
            if _same_route(route, _in_frame_of(clusters[ci][0], route)):
                clusters[ci].append(route)
                break
        else:
            clusters.append([route])
            idx = len(clusters) - 1
            for p in (start, end):
                grid.setdefault(_cell(*p), []).append(idx)
    return [[r.item_id for r in c] for c in clusters if len(c) >= MIN_MEMBERS]


def _in_frame_of(ref: _Route, route: _Route) -> _Route:
    """``ref`` with its samples expressed relative to ``route.origin``."""
    lat0 = math.radians(route.origin[0])
    dx = math.radians(ref.origin[1] - route.origin[1]) * math.cos(lat0) * 6_371_000
    dy = math.radians(ref.origin[0] - route.origin[0]) * 6_371_000
    return _Route(ref.item_id, ref.type_key, ref.dist, ref.xy + np.array([dx, dy]), route.origin)


def _default_name(conn: sqlite3.Connection, members: list[int]) -> str:
    row = conn.execute(
        f"SELECT t.name, AVG(i.distance_m) AS d FROM items i "
        f"LEFT JOIN activity_types t ON t.id = i.type_id WHERE i.id IN "
        f"({','.join('?' for _ in members)}) GROUP BY t.name ORDER BY count(*) DESC LIMIT 1",
        members,
    ).fetchone()
    km = f"{(row['d'] or 0) / 1000:.1f}".replace(".", ",")
    return f"{row['name'] or 'Strecke'} · {km} km{_direction(conn, members[0])}"


COMPASS = ("Norden", "Nordosten", "Osten", "Südosten", "Süden", "Südwesten", "Westen",
           "Nordwesten")  # fmt: skip
OLD_DEFAULT = re.compile(r"^.+ · \d+,\d km$")  # names from before groups had a direction


def _direction(conn: sqlite3.Connection, item_id: int) -> str:
    """ " · nach Nordosten" from start to finish, " · Runde" for loops."""
    row = conn.execute("SELECT geom_overview FROM items WHERE id = ?", (item_id,)).fetchone()
    points = decode_polyline(row[0]) if row and row[0] else []
    if len(points) < 2:
        return ""
    (lat0, lon0), (lat1, lon1) = points[0], points[-1]
    dy = math.radians(lat1 - lat0) * 6_371_000
    dx = math.radians(lon1 - lon0) * math.cos(math.radians(lat0)) * 6_371_000
    if math.hypot(dx, dy) < ENDPOINT_M:
        return " · Runde"
    bearing = math.degrees(math.atan2(dx, dy)) % 360
    return f" · nach {COMPASS[round(bearing / 45) % 8]}"


def detect_series(conn: sqlite3.Connection, owner_id: int, rev: int) -> int:
    """Recompute the owner's series; returns the number of items whose series changed."""
    clusters = cluster_routes(conn, owner_id)
    old: dict[int, set[int]] = {}
    for r in conn.execute(
        "SELECT s.id, m.item_id FROM series s LEFT JOIN series_members m ON m.series_id = s.id "
        "WHERE s.owner_id = ?",
        (owner_id,),
    ):
        old.setdefault(r["id"], set())
        if r["item_id"] is not None:
            old[r["id"]].add(r["item_id"])
    kept: set[int] = set()
    changed_items: set[int] = set()
    for members in clusters:
        mset = set(members)
        match = max(
            (sid for sid in old if sid not in kept and old[sid] & mset),
            key=lambda sid: len(old[sid] & mset),
            default=None,
        )
        if match is None:
            match = conn.execute(
                "INSERT INTO series (owner_id, name) VALUES (?, ?) RETURNING id",
                (owner_id, _default_name(conn, members)),
            ).fetchone()[0]
            before: set[int] = set()
        else:
            before = old[match]
            # an untouched name from before directions: name it again (with its direction)
            name = conn.execute("SELECT name FROM series WHERE id = ?", (match,)).fetchone()[0]
            if OLD_DEFAULT.match(name or ""):
                conn.execute("UPDATE series SET name = ? WHERE id = ?",
                             (_default_name(conn, members), match))  # fmt: skip
        kept.add(match)
        if before != mset:
            conn.execute("DELETE FROM series_members WHERE series_id = ?", (match,))
            conn.executemany(
                "INSERT INTO series_members (series_id, item_id) VALUES (?, ?)",
                [(match, i) for i in members],
            )
            changed_items |= before ^ mset
    for sid in set(old) - kept:
        changed_items |= old[sid]
        # a group others were merged into stays (empty) as long as it has parts
        if conn.execute("SELECT 1 FROM series WHERE merged_into = ?", (sid,)).fetchone():
            conn.execute("DELETE FROM series_members WHERE series_id = ?", (sid,))
        else:
            conn.execute("DELETE FROM series WHERE id = ?", (sid,))
    if changed_items:
        conn.executemany(
            "UPDATE items SET updated_rev = ? WHERE id = ?", [(rev, i) for i in changed_items]
        )
    return len(changed_items)
