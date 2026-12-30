"""GeoJSON: LineString/MultiLineString as tracks, Point as POI.

Supports per-point times via ``properties.coordinateProperties.times`` (togeojson style).
"""

import json
import math
from pathlib import Path
from typing import Any

from app.i18n import tr
from app.ingest.gpx import parse_time
from app.ingest.models import ParsedItem, ParsedPoi, ParseError, track_from_points

NAN = math.nan


def _point(coord: Any, time: Any = None) -> tuple[float, ...] | None:
    try:
        lon, lat = float(coord[0]), float(coord[1])
        ele = float(coord[2]) if len(coord) > 2 and coord[2] is not None else NAN
    except (TypeError, ValueError, IndexError):
        return None
    t = parse_time(time) if isinstance(time, str) else NAN
    return (lat, lon, ele, t, NAN, NAN, NAN)


def _text(props: dict, *keys: str) -> str | None:
    for key in keys:
        value = props.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _feature(feature: dict) -> list[ParsedItem]:
    geom = feature.get("geometry") or {}
    props = feature.get("properties") or {}
    name = _text(props, "name", "title")
    desc = _text(props, "desc", "description")
    raw_type = _text(props, "type", "activity", "sport")
    kind = geom.get("type")
    coords = geom.get("coordinates") or []
    times = (props.get("coordinateProperties") or {}).get("times") or []
    if kind == "Point":
        p = _point(coords)
        if p is None:
            return []
        return [
            ParsedPoi(
                name,
                desc,
                raw_type,
                _text(props, "icon", "sym", "marker-symbol"),
                p[0],
                p[1],
                None if math.isnan(p[2]) else p[2],
                None,
            )
        ]
    if kind in ("LineString", "MultiLineString"):
        lines = [coords] if kind == "LineString" else coords
        line_times = [times] if kind == "LineString" else times
        segments = []
        for i, line in enumerate(lines):
            lt = line_times[i] if i < len(line_times) and isinstance(line_times[i], list) else []
            seg = [_point(c, lt[j] if j < len(lt) else None) for j, c in enumerate(line)]
            segments.append([p for p in seg if p])
        track = track_from_points(name, desc, raw_type, segments)
        return [track] if track else []
    if kind == "GeometryCollection":
        out: list[ParsedItem] = []
        for g in geom.get("geometries") or []:
            out.extend(_feature({"geometry": g, "properties": props}))
        return out
    return []


def parse_geojson(source: Path | bytes) -> list[ParsedItem]:
    try:
        raw = source if isinstance(source, bytes) else source.read_bytes()
        data = json.loads(raw)
    except (ValueError, UnicodeDecodeError) as e:
        raise ParseError(tr("Ungültiges JSON: {0}", e)) from e
    if not isinstance(data, dict):
        raise ParseError(tr("Kein GeoJSON-Objekt."))
    if data.get("type") == "FeatureCollection":
        features = data.get("features") or []
    elif data.get("type") == "Feature":
        features = [data]
    else:
        features = [{"geometry": data, "properties": {}}]
    items: list[ParsedItem] = []
    for f in features:
        if isinstance(f, dict):
            items.extend(_feature(f))
    return items
