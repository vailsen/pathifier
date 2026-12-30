"""Conversions for export: any track -> Garmin FIT course, Garmin FIT activity -> GPX."""

import math
from datetime import UTC, datetime
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

import numpy as np

from app.i18n import tr
from app.ingest.fitwrite import (
    SPORT_CYCLING,
    SPORT_HIKING,
    SPORT_RUNNING,
    SPORT_WALKING,
    CoursePoint,
    encode_course,
)
from app.ingest.geometry import step_distances
from app.ingest.models import ParsedPoi, ParsedTrack, ParseError
from app.ingest.pipeline import parse_path

MAX_COURSE_POINTS = 3000
# assumed pace for tracks without timestamps (courses need times)
_SPEED_KMH = {"hiking": 4.0, "walking": 4.5, "running": 10.0, "trail_running": 8.0,
              "cycling": 20.0, "mtb": 14.0}  # fmt: skip
_FIT_SPORT = {
    "hiking": SPORT_HIKING, "walking": SPORT_WALKING, "running": SPORT_RUNNING,
    "trail_running": SPORT_RUNNING, "cycling": SPORT_CYCLING, "mtb": SPORT_CYCLING,
}  # fmt: skip


def load_track(path: Path, idx: int) -> ParsedTrack:
    items = parse_path(path)
    if not 0 <= idx < len(items) or isinstance(items[idx], ParsedPoi):
        raise ParseError(tr("Kein Track."))
    track = items[idx]
    assert isinstance(track, ParsedTrack)
    return track


TIMED_MAX_POINTS = 4000  # enough to place a photo on the track to a few metres


def timed_points(path: str, idx: int) -> np.ndarray | None:
    """[[time, lat, lon], ...] of a track's points with a time (at most TIMED_MAX_POINTS),
    or None without (enough) times - for placing photos without GPS. Runs in the process pool."""
    try:
        track = load_track(Path(path), idx)
    except (ParseError, OSError):
        return None
    ok = ~np.isnan(track.time)
    if ok.sum() < 2:
        return None
    pts = np.column_stack([track.time[ok], track.lat[ok], track.lon[ok]])
    if len(pts) > TIMED_MAX_POINTS:
        step = math.ceil(len(pts) / TIMED_MAX_POINTS)
        pts = pts[np.unique(np.concatenate([np.arange(0, len(pts), step), [len(pts) - 1]]))]
    return pts


def to_course(track: ParsedTrack, name: str, type_key: str | None) -> bytes:
    lat, lon, ele, times = track.lat, track.lon, track.ele, track.time
    if len(lat) > MAX_COURSE_POINTS:
        # every k-th point (and the last): 3000 points are plenty for navigation
        step = math.ceil(len(lat) / MAX_COURSE_POINTS)
        idx = np.unique(np.concatenate([np.arange(0, len(lat), step), [len(lat) - 1]]))
        lat, lon, ele, times = lat[idx], lon[idx], ele[idx], times[idx]
    dist = np.concatenate([[0.0], np.cumsum(step_distances(lat, lon, [0]))])
    if np.isnan(times).any():
        speed = _SPEED_KMH.get(type_key or "", 5.0) / 3.6
        t0 = datetime(2024, 1, 1, tzinfo=UTC).timestamp()
        times = t0 + dist / speed
    points = [
        CoursePoint(float(times[i]), float(lat[i]), float(lon[i]),
                    None if math.isnan(ele[i]) else float(ele[i]), float(dist[i]))
        for i in range(len(lat))
    ]  # fmt: skip
    return encode_course(points, name or "Pathifier", _FIT_SPORT.get(type_key or "", 0))


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def to_gpx(track: ParsedTrack, name: str | None, type_key: str | None) -> bytes:
    """GPX 1.1 with Garmin TrackPointExtension (hr, cad, power) - readable by Locus."""
    out = [
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<gpx version="1.1" creator="Pathifier" xmlns="http://www.topografix.com/GPX/1/1" '
        'xmlns:gpxtpx="http://www.garmin.com/xmlschemas/TrackPointExtension/v1">\n  <trk>\n'
    ]
    if name:
        out.append(f"    <name>{escape(name)}</name>\n")
    if type_key:
        out.append(f"    <type>{escape(type_key)}</type>\n")
    starts = set(track.segment_starts)
    for i in range(len(track)):
        if i in starts:
            out.append(("    </trkseg>\n" if i else "") + "    <trkseg>\n")
        attrs = f"lat={quoteattr(f'{track.lat[i]:.7f}')} lon={quoteattr(f'{track.lon[i]:.7f}')}"
        line = f"      <trkpt {attrs}>"
        if not math.isnan(track.ele[i]):
            line += f"<ele>{track.ele[i]:.1f}</ele>"
        if not math.isnan(track.time[i]):
            line += f"<time>{_iso(track.time[i])}</time>"
        ext = ""
        if not math.isnan(track.hr[i]):
            ext += f"<gpxtpx:hr>{int(track.hr[i])}</gpxtpx:hr>"
        if not math.isnan(track.cadence[i]):
            ext += f"<gpxtpx:cad>{int(track.cadence[i])}</gpxtpx:cad>"
        if not math.isnan(track.power[i]):
            ext += f"<gpxtpx:power>{int(track.power[i])}</gpxtpx:power>"
        if ext:
            tpx = f"<gpxtpx:TrackPointExtension>{ext}</gpxtpx:TrackPointExtension>"
            line += f"<extensions>{tpx}</extensions>"
        out.append(line + "</trkpt>\n")
    out.append("    </trkseg>\n  </trk>\n</gpx>\n")
    return "".join(out).encode()
