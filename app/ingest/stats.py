"""Per-track statistics. Thresholds are chosen for noisy consumer GPS data."""

import math
from dataclasses import dataclass

import numpy as np

from app.ingest.geometry import step_distances
from app.ingest.models import ParsedTrack

MOVING_MIN_SPEED_MS = 0.4  # below: standing (GPS jitter at rest is ~0.1-0.3 m/s)
MOVING_MAX_GAP_S = 300  # longer gaps between samples count as a pause
ASCENT_HYSTERESIS_M = 5.0  # climbs/descents smaller than this are noise


@dataclass
class TrackStats:
    distance_m: float
    start_time: float | None
    end_time: float | None
    duration_s: float | None
    moving_s: float | None
    ascent_m: float | None
    descent_m: float | None
    ele_min: float | None
    ele_max: float | None
    speed_avg: float | None
    hr_avg: float | None
    hr_max: float | None
    cadence_avg: float | None
    power_avg: float | None


def _opt(value: float) -> float | None:
    return None if value is None or math.isnan(value) else float(value)


def _nanmean(a: np.ndarray, *, positive: bool = False) -> float | None:
    values = a[~np.isnan(a)]
    if positive:
        values = values[values > 0]
    return float(values.mean()) if len(values) else None


def ascent_descent(ele: np.ndarray, threshold: float = ASCENT_HYSTERESIS_M) -> tuple[float, float]:
    values = ele[~np.isnan(ele)]
    if len(values) < 2:
        return 0.0, 0.0
    up = down = 0.0
    ref = float(values[0])
    for e in values[1:].tolist():
        diff = e - ref
        if diff >= threshold:
            up += diff
            ref = e
        elif diff <= -threshold:
            down -= diff
            ref = e
    return up, down


def compute_stats(track: ParsedTrack) -> TrackStats:
    steps = step_distances(track.lat, track.lon, track.segment_starts)
    distance = float(steps.sum())

    times = track.time
    valid = ~np.isnan(times)
    start = end = duration = moving = speed_avg = None
    if valid.sum() >= 2:
        start, end = float(times[valid][0]), float(times[valid][-1])
        duration = max(0.0, end - start)
        dt = np.diff(times)
        ok = ~np.isnan(dt) & (dt > 0) & (dt <= MOVING_MAX_GAP_S)
        speed = np.zeros_like(dt)
        speed[ok] = steps[ok] / dt[ok]
        moving = float(dt[ok & (speed >= MOVING_MIN_SPEED_MS)].sum())
        speed_avg = distance / moving if moving > 0 else None

    has_ele = bool((~np.isnan(track.ele)).any())
    up, down = ascent_descent(track.ele) if has_ele else (None, None)
    hr = track.hr[~np.isnan(track.hr)]
    return TrackStats(
        distance_m=distance,
        start_time=start,
        end_time=end,
        duration_s=duration,
        moving_s=moving,
        ascent_m=up,
        descent_m=down,
        ele_min=_opt(np.nanmin(track.ele)) if has_ele else None,
        ele_max=_opt(np.nanmax(track.ele)) if has_ele else None,
        speed_avg=speed_avg,
        hr_avg=_nanmean(track.hr, positive=True),
        hr_max=float(hr.max()) if len(hr) else None,
        cadence_avg=_nanmean(track.cadence, positive=True),
        power_avg=_nanmean(track.power),
    )


MIN_RECORDED_S = 60  # a recording lasts at least a minute
UNIFORM_SPEED_CV = 0.03  # planners write times at one constant speed; GPS never is that even


def is_recorded(track: ParsedTrack) -> bool:
    """Recorded (a real activity) or planned (a route drawn in a planner)?

    Planned: the file says so (GPX ``<rte>``, FIT course), most points have no time, the times
    span less than a minute, or every step was "walked" at the same speed – route planners
    (Komoot, Garmin courses, …) fill in times like that for their exports.
    """
    if track.planned:
        return False
    times = track.time
    valid = ~np.isnan(times)
    if valid.sum() < max(2, len(times) // 2):
        return False
    t = times[valid]
    if t[-1] - t[0] < MIN_RECORDED_S:
        return False
    steps = step_distances(track.lat, track.lon, track.segment_starts)
    dt = np.diff(times)
    ok = ~np.isnan(dt) & (dt > 0) & (steps > 1)
    if ok.sum() >= 20:
        speed = steps[ok] / dt[ok]
        if speed.std() / speed.mean() < UNIFORM_SPEED_CV:
            return False
    return True
