"""Raster of a user's known ways (docs/ROUTING.md §7.3): ~25 m cells, value = number of
different tours through the cell. Built from the tours' stored overview geometry (Douglas-
Peucker at ``PATHIFIER_OVERVIEW_TOLERANCE_M``, 10 m by default: within GPS scatter of the full
track, but no file has to be parsed), own library + Garmin, recorded only, Garmin twins and
repeated start times once. Queries allow one cell of tolerance.
"""

import math
import sqlite3
from dataclasses import dataclass

import numpy as np

from app.ingest.geometry import decode_polyline
from app.library.repo import RECORDED_SQL

CELL_M = 25.0
STEP_M = 10.0  # sample spacing along a line
M_PER_DEG = 111320.0
OFFSET = 1 << 31


def _keys(lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
    iy = np.floor(lat * M_PER_DEG / CELL_M).astype(np.int64)
    row_lat = np.radians((iy + 0.5) * CELL_M / M_PER_DEG)
    ix = np.floor(lon * M_PER_DEG * np.cos(row_lat) / CELL_M).astype(np.int64)
    return (iy << 32) | (ix + OFFSET)


def _neighbours(keys: np.ndarray) -> list[np.ndarray]:
    """The 3x3 neighbourhood of each key (x and y +-1). Rows have different x scales, but at
    25 m and +-1 cell the error is far below a cell."""
    iy = keys >> 32
    ix = (keys & 0xFFFFFFFF) - OFFSET
    return [((iy + dy) << 32) | (ix + dx + OFFSET) for dy in (-1, 0, 1) for dx in (-1, 0, 1)]


def sample_line(coords: list[tuple[float, float]] | np.ndarray, step_m: float = STEP_M):
    """Points every ``step_m`` along a line [(lon, lat), ...] -> (lat[], lon[], seg_len[]),
    seg_len = the length each sample stands for."""
    c = np.asarray(coords, dtype=float)[:, :2]
    if len(c) == 0:
        return np.empty(0), np.empty(0), np.empty(0)
    if len(c) == 1:
        return c[:, 1], c[:, 0], np.zeros(1)
    lat0 = math.radians(float(c[:, 1].mean()))
    dx = np.diff(c[:, 0]) * M_PER_DEG * math.cos(lat0)
    dy = np.diff(c[:, 1]) * M_PER_DEG
    seg = np.hypot(dx, dy)
    n = np.maximum(1, np.ceil(seg / step_m)).astype(int)
    lats, lons, lens = [], [], []
    for i in range(len(seg)):
        t = np.arange(n[i]) / n[i]
        lons.append(c[i, 0] + (c[i + 1, 0] - c[i, 0]) * t)
        lats.append(c[i, 1] + (c[i + 1, 1] - c[i, 1]) * t)
        lens.append(np.full(n[i], seg[i] / n[i]))
    return np.concatenate(lats), np.concatenate(lons), np.concatenate(lens)


@dataclass
class KnownGrid:
    keys: np.ndarray  # sorted int64
    counts: np.ndarray  # uint16, tours per cell
    tours: int = 0

    @classmethod
    def empty(cls) -> "KnownGrid":
        return cls(np.empty(0, np.int64), np.empty(0, np.uint16), 0)

    def _hits(self, keys: np.ndarray) -> np.ndarray:
        """Highest count in the 3x3 neighbourhood of each key (0 = unknown)."""
        if not len(self.keys) or not len(keys):
            return np.zeros(len(keys), dtype=np.int64)
        best = np.zeros(len(keys), dtype=np.int64)
        for nb in _neighbours(keys):
            idx = np.searchsorted(self.keys, nb)
            idx = np.minimum(idx, len(self.keys) - 1)
            found = self.keys[idx] == nb
            best = np.maximum(best, np.where(found, self.counts[idx], 0))
        return best

    def known_length(self, coords) -> tuple[float, float]:
        """(metres on known ways, total metres) along a line [(lon, lat), ...]."""
        lat, lon, lens = sample_line(coords)
        if not len(lat):
            return 0.0, 0.0
        hits = self._hits(_keys(lat, lon))
        return float(lens[hits > 0].sum()), float(lens.sum())

    def frequent_cells(self, bbox: tuple[float, float, float, float], min_count: int = 2):
        """Centres [(lon, lat, count)] of cells with at least ``min_count`` tours in a box."""
        mask = self.counts >= min_count
        keys, counts = self.keys[mask], self.counts[mask]
        iy = keys >> 32
        ix = (keys & 0xFFFFFFFF) - OFFSET
        lat = (iy + 0.5) * CELL_M / M_PER_DEG
        lon = (ix + 0.5) * CELL_M / (M_PER_DEG * np.cos(np.radians(lat)))
        w, s, e, n = bbox
        sel = (lon >= w) & (lon <= e) & (lat >= s) & (lat <= n)
        return list(zip(lon[sel].tolist(), lat[sel].tolist(), counts[sel].tolist(), strict=True))


def tour_rows(conn: sqlite3.Connection, owner_id: int) -> list[sqlite3.Row]:
    """The user's recorded tours (library + Garmin, twins once, same start once)."""
    rows = conn.execute(
        "SELECT i.id, i.start_time, i.geom_overview FROM items i "
        "JOIN files f ON f.id = i.file_id "
        "WHERE i.owner_id = ? AND i.kind = 'track' AND f.status = 'ok' "
        f"AND i.geom_overview IS NOT NULL AND {RECORDED_SQL} = 1 "
        "AND NOT EXISTS (SELECT 1 FROM items d WHERE d.duplicate_of = i.id) "
        "ORDER BY i.start_time",
        (owner_id,),
    ).fetchall()
    seen, out = set(), []
    for r in rows:
        if r["start_time"] is not None:
            if r["start_time"] in seen:
                continue
            seen.add(r["start_time"])
        out.append(r)
    return out


def build(geoms: list[str]) -> KnownGrid:
    """From encoded overview polylines (one per tour). CPU work: call off the event loop."""
    per_tour = []
    for g in geoms:
        pts = decode_polyline(g)  # [(lat, lon)]
        if len(pts) < 2:
            continue
        lat, lon, _ = sample_line([(p[1], p[0]) for p in pts])
        per_tour.append(np.unique(_keys(lat, lon)))
    if not per_tour:
        return KnownGrid.empty()
    keys, counts = np.unique(np.concatenate(per_tour), return_counts=True)
    return KnownGrid(keys, np.minimum(counts, 65535).astype(np.uint16), len(per_tour))
