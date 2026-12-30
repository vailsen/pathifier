"""File -> item records. ``analyze_file`` is the worker entry point (runs in a process pool)."""

import hashlib
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from app.i18n import tr
from app.ingest.fit import parse_fit
from app.ingest.geojson import parse_geojson
from app.ingest.geometry import encode_polyline, simplify, step_distances
from app.ingest.gpx import parse_gpx
from app.ingest.kml import parse_kml, parse_kmz
from app.ingest.models import ParsedItem, ParsedPoi, ParsedTrack, ParseError
from app.ingest.stats import compute_stats, is_recorded
from app.ingest.symbols import map_symbol
from app.ingest.types import map_activity_type

FORMATS = {
    ".gpx": "gpx", ".kml": "kml", ".kmz": "kmz", ".geojson": "geojson", ".json": "geojson",
    ".fit": "fit",
}  # fmt: skip
OVERVIEW_TOLERANCE_M = 10.0


def file_format(path: Path | str) -> str | None:
    return FORMATS.get(Path(path).suffix.lower())


def parse_path(path: Path) -> list[ParsedItem]:
    fmt = file_format(path)
    if fmt == "gpx":
        return parse_gpx(path)
    if fmt == "kml":
        return parse_kml(path)
    if fmt == "kmz":
        return parse_kmz(path)
    if fmt == "geojson":
        return parse_geojson(path)
    if fmt == "fit":
        return parse_fit(path)
    raise ParseError(tr("Nicht unterstütztes Format: {0}", path.suffix))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class ItemRecord:
    """One row of ``items`` (without ids)."""

    kind: str
    name: str | None
    description: str | None
    type_key: str | None
    icon: str | None
    start_time: float | None = None
    end_time: float | None = None
    duration_s: float | None = None
    moving_s: float | None = None
    distance_m: float | None = None
    ascent_m: float | None = None
    descent_m: float | None = None
    ele_min: float | None = None
    ele_max: float | None = None
    hr_avg: float | None = None
    hr_max: float | None = None
    speed_avg: float | None = None
    power_avg: float | None = None
    cadence_avg: float | None = None
    calories: float | None = None
    lon_min: float | None = None
    lat_min: float | None = None
    lon_max: float | None = None
    lat_max: float | None = None
    geom_overview: str | None = None
    lon: float | None = None
    lat: float | None = None
    n_points: int = 0
    recorded: int | None = None  # tracks: 1 recorded activity, 0 planned route


def item_record(item: ParsedItem, tolerance_m: float = OVERVIEW_TOLERANCE_M) -> ItemRecord:
    if isinstance(item, ParsedPoi):
        return ItemRecord(
            kind="poi",
            name=item.name,
            description=item.description,
            type_key=None,
            icon=map_symbol(item.raw_icon, item.raw_type, item.name),
            start_time=item.time,
            lon=item.lon,
            lat=item.lat,
            ele_min=item.ele,
            ele_max=item.ele,
            lon_min=item.lon,
            lon_max=item.lon,
            lat_min=item.lat,
            lat_max=item.lat,
            n_points=1,
        )
    assert isinstance(item, ParsedTrack)
    stats = compute_stats(item)
    s_lat, s_lon = simplify(item.lat, item.lon, tolerance_m)
    record = ItemRecord(
        kind="track",
        name=item.name,
        description=item.description,
        type_key=map_activity_type(item.raw_type),
        icon=None,
        start_time=stats.start_time,
        end_time=stats.end_time,
        duration_s=stats.duration_s,
        moving_s=stats.moving_s,
        distance_m=stats.distance_m,
        ascent_m=stats.ascent_m,
        descent_m=stats.descent_m,
        ele_min=stats.ele_min,
        ele_max=stats.ele_max,
        hr_avg=stats.hr_avg,
        hr_max=stats.hr_max,
        speed_avg=stats.speed_avg,
        power_avg=stats.power_avg,
        cadence_avg=stats.cadence_avg,
        lon_min=float(np.min(item.lon)),
        lat_min=float(np.min(item.lat)),
        lon_max=float(np.max(item.lon)),
        lat_max=float(np.max(item.lat)),
        geom_overview=encode_polyline(s_lat, s_lon),
        n_points=len(item),
        recorded=int(is_recorded(item)),
    )
    for key, value in item.overrides.items():
        setattr(record, key, value)
    if "start_time" in item.overrides and record.duration_s is not None:
        record.end_time = record.start_time + record.duration_s
    return record


@dataclass
class FileAnalysis:
    format: str
    items: list[ItemRecord]


def analyze_file(path: str, tolerance_m: float = OVERVIEW_TOLERANCE_M) -> FileAnalysis:
    p = Path(path)
    fmt = file_format(p)
    if fmt is None:
        raise ParseError(tr("Nicht unterstütztes Format: {0}", p.suffix))
    return FileAnalysis(fmt, [item_record(i, tolerance_m) for i in parse_path(p)])


def _clean(values: np.ndarray, digits: int) -> list[float | None]:
    return [None if math.isnan(v) else round(v, digits) for v in values.tolist()]


def item_streams(path: str, idx: int) -> dict:
    """Full-resolution geometry and streams of one item, for the detail dialog."""
    items = parse_path(Path(path))
    if not 0 <= idx < len(items):
        raise ParseError(tr("Item nicht mehr in der Datei vorhanden."))
    item = items[idx]
    if isinstance(item, ParsedPoi):
        return {"kind": "poi", "lat": item.lat, "lon": item.lon, "ele": item.ele}
    steps = step_distances(item.lat, item.lon, item.segment_starts)
    dist = np.concatenate([[0.0], np.cumsum(steps)])
    t0 = item.time[~np.isnan(item.time)]
    rel_time = item.time - t0[0] if len(t0) else item.time
    speed = np.full(len(item), np.nan)
    if len(t0) >= 2:
        dt = np.diff(item.time)
        dd = np.diff(dist)
        with np.errstate(divide="ignore", invalid="ignore"):
            raw = np.where(dt > 0, dd / dt, np.nan)
        # 5-sample moving average against GPS jitter
        kernel = np.ones(5) / 5
        filled = np.nan_to_num(raw, nan=0.0)
        speed[1:] = np.convolve(filled, kernel, mode="same")
        speed[1:][np.isnan(raw)] = np.nan
    return {
        "kind": "track",
        "lat": _clean(item.lat, 6),
        "lon": _clean(item.lon, 6),
        "dist": _clean(dist, 1),
        "time": _clean(rel_time, 0),
        "start": float(t0[0]) if len(t0) else None,
        "ele": _clean(item.ele, 1),
        "hr": _clean(item.hr, 0),
        "cadence": _clean(item.cadence, 0),
        "power": _clean(item.power, 0),
        "speed": _clean(speed * 3.6, 1),
        "segments": item.segment_starts,
    }
