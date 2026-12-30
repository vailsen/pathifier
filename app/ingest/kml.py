"""KML/KMZ: Placemarks with Point, LineString, MultiGeometry and gx:Track."""

import math
import zipfile
from pathlib import Path

from lxml import etree

from app.i18n import tr
from app.ingest.gpx import parse_time
from app.ingest.models import ParsedItem, ParsedPoi, ParseError, track_from_points
from app.ingest.xmlsafe import child_text, local, parse_xml

NAN = math.nan
MAX_KMZ_KML_BYTES = 100 * 1024 * 1024


def _coords(text: str | None) -> list[tuple[float, ...]]:
    points = []
    for token in (text or "").split():
        parts = token.split(",")
        try:
            lon, lat = float(parts[0]), float(parts[1])
            ele = float(parts[2]) if len(parts) > 2 else NAN
        except (ValueError, IndexError):
            continue
        points.append((lat, lon, ele, NAN, NAN, NAN, NAN))
    return points


def _gx_track(el: etree._Element) -> list[tuple[float, ...]]:
    times = [parse_time(w.text) for w in el if local(w.tag) == "when"]
    coords = [w.text for w in el if local(w.tag) == "coord"]
    points = []
    for i, text in enumerate(coords):
        parts = (text or "").split()
        try:
            lon, lat = float(parts[0]), float(parts[1])
            ele = float(parts[2]) if len(parts) > 2 else NAN
        except (ValueError, IndexError):
            continue
        points.append((lat, lon, ele, times[i] if i < len(times) else NAN, NAN, NAN, NAN))
    return points


def _placemark(pm: etree._Element) -> list[ParsedItem]:
    name, desc = child_text(pm, "name"), child_text(pm, "description")
    style = child_text(pm, "styleUrl")
    segments: list[list[tuple[float, ...]]] = []
    items: list[ParsedItem] = []
    for geom in pm.iter():
        kind = local(geom.tag)
        if kind == "LineString":
            segments.append(_coords(child_text(geom, "coordinates")))
        elif kind == "Track":
            segments.append(_gx_track(geom))
        elif kind == "Point":
            coords = _coords(child_text(geom, "coordinates"))
            if coords:
                lat, lon, ele = coords[0][:3]
                items.append(
                    ParsedPoi(
                        name, desc, None, style, lat, lon, None if math.isnan(ele) else ele, None
                    )
                )
    track = track_from_points(name, desc, None, segments) if segments else None
    return ([track] if track else []) + items


def parse_kml(source: Path | bytes) -> list[ParsedItem]:
    root = parse_xml(source)
    if local(root.tag) != "kml":
        raise ParseError(tr("Keine KML-Datei (Wurzelelement ist nicht <kml>)."))
    items: list[ParsedItem] = []
    for el in root.iter():
        if local(el.tag) == "Placemark":
            items.extend(_placemark(el))
    return items


def parse_kmz(path: Path) -> list[ParsedItem]:
    try:
        with zipfile.ZipFile(path) as zf:
            names = [n for n in zf.namelist() if n.lower().endswith(".kml")]
            if not names:
                raise ParseError(tr("KMZ enthält keine KML-Datei."))
            name = "doc.kml" if "doc.kml" in names else names[0]
            info = zf.getinfo(name)
            if info.file_size > MAX_KMZ_KML_BYTES:
                raise ParseError(tr("KML in der KMZ ist zu groß."))
            with zf.open(info) as fh:
                # file_size in the header can lie; never read more than the limit
                data = fh.read(MAX_KMZ_KML_BYTES + 1)
    except (zipfile.BadZipFile, OSError) as e:
        raise ParseError(tr("Ungültige KMZ-Datei: {0}", e)) from e
    if len(data) > MAX_KMZ_KML_BYTES:
        raise ParseError(tr("KML in der KMZ ist zu groß."))
    return parse_kml(data)
