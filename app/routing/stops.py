"""When a place to eat counts as a stop ("Einkehr") on a route - the same rule as
``stopsAlong``/``countStops`` in pathifier_hills.js (shared vectors:
tests/fixtures/stops_rule.json).

A place counts if it lies within ``NEAR_M`` of the route, not right after the start (at least
``START_MIN_M`` or ``START_SHARE`` of the length; close to the end is fine), and stops are
counted as breaks: one more only ``gap`` metres after the previous one (three inns in one
village are one break).
"""

import math

import numpy as np

NEAR_M = 150.0
START_MIN_M = 2000.0
START_SHARE = 0.1
GAP_MIN_M = 1500.0
R = 6371008.8


def _xy(coords: list[tuple], lat0: float) -> np.ndarray:
    a = np.asarray([c[:2] for c in coords], dtype=float)
    k = math.cos(math.radians(lat0))
    return np.column_stack((np.radians(a[:, 0]) * R * k, np.radians(a[:, 1]) * R))


def stops_along(coords: list[tuple], stops: list[tuple], near: float = NEAR_M
                ) -> list[tuple[float, int]]:  # fmt: skip
    """[(metres along the route, index into stops)] of the stops within ``near``, in order."""
    if len(coords) < 2 or not stops:
        return []
    lat0 = coords[0][1]
    p = _xy(coords, lat0)
    seg = p[1:] - p[:-1]
    seg_len = np.hypot(seg[:, 0], seg[:, 1])
    cum = np.concatenate(([0.0], np.cumsum(seg_len)))
    lo, hi = p.min(axis=0) - near, p.max(axis=0) + near
    out = []
    q_all = _xy(stops, lat0)
    for i, q in enumerate(q_all):
        if not (lo[0] <= q[0] <= hi[0] and lo[1] <= q[1] <= hi[1]):
            continue
        t = np.clip(((q - p[:-1]) * seg).sum(axis=1) / np.maximum(seg_len**2, 1e-9), 0, 1)
        foot = p[:-1] + seg * t[:, None]
        d = np.hypot(foot[:, 0] - q[0], foot[:, 1] - q[1])
        k = int(np.argmin(d))
        if d[k] <= near:
            out.append((float(cum[k] + t[k] * seg_len[k]), i))
    out.sort()
    return out


def count_stops(coords: list[tuple], stops: list[tuple], want: int) -> int:
    """Breaks the route has at the places in ``stops`` (see the module doc)."""
    if want <= 0 or len(coords) < 2:
        return 0
    p = _xy(coords, coords[0][1])
    total = float(np.hypot(*(p[1:] - p[:-1]).T).sum())
    first = max(START_MIN_M, START_SHARE * total)
    gap = max(GAP_MIN_M, 0.5 * total / (want + 1))
    n, last = 0, -math.inf
    for d, _ in stops_along(coords, stops):
        if d >= first and d - last >= gap:
            n += 1
            last = d
    return n
