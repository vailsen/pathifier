"""Segments: a stretch between two points (A → B) and how each tour did on it.

An *effort* is a pass of a recorded track first near A, then near B. Its metrics come from the
full-resolution file (time, distance, climb, heart rate, power between the two passes). With
several passes (laps) the fastest counts. Runs in a worker process: it parses files.
"""

import math
import os
from collections import OrderedDict
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from app.ingest.geometry import decode_polyline, step_distances
from app.ingest.models import ParsedTrack
from app.ingest.pipeline import parse_path
from app.ingest.stats import ascent_descent

NEAR_M = 50.0  # a track passes A or B if its line comes this close (GPS noise, road width)
CANDIDATE_M = 120.0  # prefilter on the simplified overview geometry (10 m tolerance + slack)
MAX_DETOUR = 1.6  # an effort may be at most this much longer than A→B along the reference
EFFORT_VERSION = 1  # part of the cached efforts' signature: raise when the metrics change


@dataclass(frozen=True)
class Effort:
    start: float  # unix time at A
    elapsed_s: float
    distance_m: float
    ascent_m: float
    descent_m: float
    speed_kmh: float | None
    hr_avg: float | None
    power_avg: float | None
    passes: int  # how many times the track did the segment

    def json(self) -> dict:
        return asdict(self)


def _xy(lat: np.ndarray, lon: np.ndarray, lat0: float, lon0: float) -> tuple[np.ndarray, ...]:
    k = math.cos(math.radians(lat0))
    return (
        np.radians(lon - lon0) * k * 6_371_000,
        np.radians(lat - lat0) * 6_371_000,
    )


def _dist_to(lat: np.ndarray, lon: np.ndarray, p: tuple[float, float]) -> np.ndarray:
    x, y = _xy(lat, lon, p[0], p[1])
    return np.hypot(x, y)


def _passes(d: np.ndarray, near: float) -> list[int]:
    """Index of the closest point of each separate approach within ``near``."""
    inside = d <= near
    out: list[int] = []
    i, n = 0, len(d)
    while i < n:
        if inside[i]:
            j = i
            while j < n and inside[j]:
                j += 1
            out.append(i + int(np.argmin(d[i:j])))
            i = j
        else:
            i += 1
    return out


def near_on_overview(geom: str | None, a: tuple[float, float], b: tuple[float, float]) -> bool:
    """Cheap prefilter: does the simplified geometry come near both A and B?"""
    if not geom:
        return False
    pts = np.asarray(decode_polyline(geom))
    if len(pts) < 2:
        return False
    lat, lon = pts[:, 0], pts[:, 1]
    # overview vertices can be far apart on straight stretches: allow half the longest step
    reach = CANDIDATE_M + _max_step(lat, lon)
    return bool(_dist_to(lat, lon, a).min() <= reach and _dist_to(lat, lon, b).min() <= reach)


def _max_step(lat: np.ndarray, lon: np.ndarray) -> float:
    x, y = _xy(lat, lon, float(lat[0]), float(lon[0]))
    steps = np.hypot(np.diff(x), np.diff(y))
    return float(steps.max() / 2) if len(steps) else 0.0


def _segment_distance(
    lat: np.ndarray, lon: np.ndarray, p: tuple[float, float], starts: list[int]
) -> tuple[np.ndarray, np.ndarray]:
    """Distance from ``p`` to each line segment between consecutive points, and where on the
    segment (0..1) the closest point lies. Sparse recordings (smart recording, one point every
    100 m) pass close to A and B between their points, not at them."""
    x, y = _xy(lat, lon, p[0], p[1])
    dx, dy = np.diff(x), np.diff(y)
    len2 = dx * dx + dy * dy
    with np.errstate(divide="ignore", invalid="ignore"):
        t = np.clip(np.where(len2 > 0, -(x[:-1] * dx + y[:-1] * dy) / len2, 0.0), 0.0, 1.0)
    d = np.hypot(x[:-1] + t * dx, y[:-1] + t * dy)
    for s in starts[1:]:  # the gap between recording segments (timer stopped) is no path
        if 0 < s <= len(d):
            d[s - 1] = np.inf
    return d, t


def best_effort(
    track: ParsedTrack, a: tuple[float, float], b: tuple[float, float], ref_m: float
) -> Effort | None:
    if len(track) < 2 or np.isnan(track.time).all():
        return None
    da, ta = _segment_distance(track.lat, track.lon, a, track.segment_starts)
    db, tb = _segment_distance(track.lat, track.lon, b, track.segment_starts)
    pa, pb = _passes(da, NEAR_M), _passes(db, NEAR_M)
    if not pa or not pb:
        return None
    steps = step_distances(track.lat, track.lon, track.segment_starts)
    cum = np.concatenate([[0.0], np.cumsum(steps)])
    time = track.time

    def at(i: int, t: float) -> tuple[float, float]:
        """(distance along the track, time) at fraction t of segment i."""
        t0, t1 = time[i], time[i + 1]
        when = t0 + t * (t1 - t0) if not (np.isnan(t0) or np.isnan(t1)) else np.nan
        return cum[i] + t * steps[i], when

    found: list[tuple[int, int, float, float, float]] = []  # ia, ib, dist, t_a, elapsed
    for ia in pa:
        dist_a, time_a = at(ia, ta[ia])
        for ib in pb:
            dist_b, time_b = at(ib, tb[ib])
            if dist_b <= dist_a:
                continue  # B before A: the other direction (or an earlier lap)
            length = dist_b - dist_a
            if ref_m and length > ref_m * MAX_DETOUR + 2 * NEAR_M:
                break  # took a long way round (or passed A, went elsewhere, came back to B)
            if np.isnan(time_a) or np.isnan(time_b) or time_b <= time_a:
                break
            found.append((ia, ib, length, float(time_a), float(time_b - time_a)))
            break
    if not found:
        return None
    ia, ib, dist, start, elapsed = min(found, key=lambda f: f[4])
    inner = slice(ia + 1, ib + 1)  # the recorded points between A and B
    up, down = ascent_descent(track.ele[inner]) if ib > ia else (0.0, 0.0)
    hr, power = track.hr[inner], track.power[inner]
    hr_ok, pw_ok = hr[~np.isnan(hr) & (hr > 0)], power[~np.isnan(power)]
    return Effort(
        start=start,
        elapsed_s=elapsed,
        distance_m=float(dist),
        ascent_m=float(up),
        descent_m=float(down),
        speed_kmh=dist / elapsed * 3.6 if elapsed > 0 else None,
        hr_avg=float(hr_ok.mean()) if len(hr_ok) else None,
        power_avg=float(pw_ok.mean()) if len(pw_ok) else None,
        passes=len(found),
    )


# parsed files per worker process: clicking A and B again (or another segment) on the same
# group does not parse everything again. Keyed by path + size + mtime, so edits are seen.
_PARSED: OrderedDict[tuple[str, int, int], list] = OrderedDict()
PARSED_CACHE = 120


def _parsed(path: str) -> list:
    st = os.stat(path)
    key = (path, st.st_size, st.st_mtime_ns)
    hit = _PARSED.get(key)
    if hit is not None:
        _PARSED.move_to_end(key)
        return hit
    items = parse_path(Path(path))
    _PARSED[key] = items
    while len(_PARSED) > PARSED_CACHE:
        _PARSED.popitem(last=False)
    return items


def compute_efforts(
    jobs: list[tuple[int, str, int]], a: tuple[float, float], b: tuple[float, float], ref_m: float
) -> dict[int, dict | None]:
    """(item id, file path, index in file) -> effort as dict, or None. Worker-process entry."""
    out: dict[int, dict | None] = {}
    for item_id, path, idx in jobs:
        try:
            items = _parsed(path)
        except Exception:  # unreadable now: no effort, the others still count
            out[item_id] = None
            continue
        item = items[idx] if 0 <= idx < len(items) else None
        effort = best_effort(item, a, b, ref_m) if isinstance(item, ParsedTrack) else None
        out[item_id] = effort.json() if effort else None
    return out


def _along(x: np.ndarray, y: np.ndarray, cum: np.ndarray, px: float, py: float) -> float:
    """Distance along the polyline (x, y) to the point on it closest to (px, py)."""
    dx, dy = np.diff(x), np.diff(y)
    seg2 = dx * dx + dy * dy
    with np.errstate(divide="ignore", invalid="ignore"):
        t = np.clip(np.where(seg2 > 0, ((px - x[:-1]) * dx + (py - y[:-1]) * dy) / seg2, 0), 0, 1)
    qx, qy = x[:-1] + t * dx, y[:-1] + t * dy
    k = int(np.argmin(np.hypot(qx - px, qy - py)))
    return float(cum[k] + t[k] * math.sqrt(seg2[k]))


def reference_length(geom: str, a: tuple[float, float], b: tuple[float, float]) -> float:
    """Length A → B along a (simplified) reference geometry; straight line as fallback."""
    pts = np.asarray(decode_polyline(geom)) if geom else np.empty((0, 2))
    straight = float(_dist_to(np.array([a[0]]), np.array([a[1]]), b)[0])
    if len(pts) < 2:
        return straight
    lat0, lon0 = float(pts[0, 0]), float(pts[0, 1])
    x, y = _xy(pts[:, 0], pts[:, 1], lat0, lon0)
    cum = np.concatenate([[0.0], np.cumsum(np.hypot(np.diff(x), np.diff(y)))])
    (ax,), (ay,) = _xy(np.array([a[0]]), np.array([a[1]]), lat0, lon0)
    (bx,), (by,) = _xy(np.array([b[0]]), np.array([b[1]]), lat0, lon0)
    along = _along(x, y, cum, ax, ay), _along(x, y, cum, bx, by)
    if along[1] <= along[0]:
        return straight  # drawn against the track's direction
    return max(straight, along[1] - along[0])
