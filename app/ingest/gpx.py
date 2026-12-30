"""GPX 1.0/1.1 incl. Garmin TrackPointExtension (hr, cad, power) and Locus extensions."""

import math
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

from lxml import etree

from app.i18n import tr
from app.ingest.models import ParsedItem, ParsedPoi, ParseError, track_from_points
from app.ingest.xmlsafe import child_text, local, parse_xml

NAN = math.nan


def parse_time(text: str | None) -> float:
    if not text:
        return NAN
    try:
        return datetime.fromisoformat(text.strip().replace("Z", "+00:00")).timestamp()
    except ValueError:
        return NAN


def _float(text: str | None) -> float:
    try:
        return float(text) if text else NAN
    except ValueError:
        return NAN


def _point(el: etree._Element) -> tuple[float, ...] | None:
    try:
        lat, lon = float(el.get("lat", "")), float(el.get("lon", ""))
    except ValueError:
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    ele = time = hr = cad = power = NAN
    for child in el:
        name = local(child.tag)
        if name == "ele":
            ele = _float(child.text)
        elif name == "time":
            time = parse_time(child.text)
        elif name == "extensions":
            for ext in child.iter():
                ext_name = local(ext.tag)
                if ext_name == "hr":
                    hr = _float(ext.text)
                elif ext_name in ("cad", "cadence"):
                    cad = _float(ext.text)
                elif ext_name in ("power", "PowerInWatts"):
                    power = _float(ext.text)
    return (lat, lon, ele, time, hr, cad, power)


def _activity_type(el: etree._Element) -> str | None:
    raw = child_text(el, "type")
    if raw:
        return raw
    for child in el:
        if local(child.tag) == "extensions":
            for ext in child.iter():
                if local(ext.tag) in ("activity", "type") and ext is not child and ext.text:
                    return ext.text.strip()
    return None


def _poi_icon(el: etree._Element) -> str | None:
    sym = child_text(el, "sym")
    for child in el:
        if local(child.tag) == "extensions":
            for ext in child.iter():
                if local(ext.tag) == "icon" and ext.text:
                    return f"{sym or ''} {ext.text.strip()}".strip()
    return sym


def iter_items(root: etree._Element) -> Iterator[tuple[etree._Element, ParsedItem]]:
    """(element, item) pairs in document order; the position is the item's idx_in_file.

    GPX write-back uses the same iterator, so both always agree on which element is which item.
    """
    for el in root:
        name = local(el.tag)
        if name == "wpt":
            point = _point(el)
            if point is None:
                continue
            yield (
                el,
                ParsedPoi(
                    name=child_text(el, "name"),
                    description=child_text(el, "desc") or child_text(el, "cmt"),
                    raw_type=child_text(el, "type"),
                    raw_icon=_poi_icon(el),
                    lat=point[0],
                    lon=point[1],
                    ele=None if math.isnan(point[2]) else point[2],
                    time=None if math.isnan(point[3]) else point[3],
                ),
            )
        elif name in ("trk", "rte"):
            if name == "trk":
                segments = [
                    [p for p in (_point(pt) for pt in seg if local(pt.tag) == "trkpt") if p]
                    for seg in el
                    if local(seg.tag) == "trkseg"
                ]
            else:
                segments = [[p for p in (_point(pt) for pt in el if local(pt.tag) == "rtept") if p]]
            track = track_from_points(
                child_text(el, "name"), child_text(el, "desc"), _activity_type(el), segments
            )
            if track is not None:
                if name == "rte":
                    track.planned = True  # a route is a plan, even with times
                yield el, track


def gpx_root(source: Path | bytes) -> etree._Element:
    root = parse_xml(source)
    if local(root.tag) != "gpx":
        raise ParseError(tr("Keine GPX-Datei (Wurzelelement ist nicht <gpx>)."))
    return root


def parse_gpx(source: Path | bytes) -> list[ParsedItem]:
    return [item for _, item in iter_items(gpx_root(source))]
