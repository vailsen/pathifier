import zipfile
from pathlib import Path

import numpy as np
import pytest

from app.ingest.geometry import decode_polyline, encode_polyline, haversine, simplify
from app.ingest.gpx import parse_gpx
from app.ingest.models import ParsedPoi, ParsedTrack, ParseError
from app.ingest.pipeline import analyze_file, item_streams
from app.ingest.stats import ascent_descent
from app.ingest.symbols import SYMBOLS, glyph, map_symbol
from app.ingest.types import map_activity_type

FIXTURES = Path(__file__).parent / "fixtures"


def test_gpx_items_in_document_order() -> None:
    items = parse_gpx(FIXTURES / "simple.gpx")
    assert [i.kind for i in items] == ["poi", "poi", "track", "track"]
    poi, summit, track, route = items
    assert isinstance(poi, ParsedPoi) and poi.name == "Parkplatz Talstation"
    assert summit.raw_icon == "file:Locus.zip:summit.png"
    assert isinstance(track, ParsedTrack)
    assert track.name == "Rundweg & Gipfel" and track.raw_type == "hiking"
    assert track.segment_starts == [0, 4]
    assert np.nanmax(track.hr) == 140 and track.cadence[0] == 80
    assert isinstance(route, ParsedTrack) and np.isnan(route.time).all()


def test_gpx_stats() -> None:
    analysis = analyze_file(str(FIXTURES / "simple.gpx"))
    assert analysis.format == "gpx"
    track = analysis.items[2]
    # 2 x 111 m in segment 1, 111 m in segment 2; the jump between segments is not counted
    assert track.distance_m == pytest.approx(3 * 111.2, rel=0.01)
    assert track.duration_s == 3660
    # the 10 min standstill and the gap between segments are not moving time
    assert track.moving_s == 3 * 60
    # 800->810, 810->802 (down), 802->830, 830->840
    assert (track.ascent_m, track.descent_m) == (48, 8)
    assert track.hr_avg == pytest.approx(120)
    assert track.type_key == "hiking"
    assert analysis.items[0].icon == "Parking Area"
    assert analysis.items[1].icon == "Summit"
    route = analysis.items[3]
    assert route.start_time is None and route.moving_s is None and route.type_key == "other"


def test_kml_and_kmz(tmp_path: Path) -> None:
    analysis = analyze_file(str(FIXTURES / "tour.kml"))
    kinds = [(i.kind, i.name) for i in analysis.items]
    assert kinds == [("track", "Linie"), ("poi", "Hütte"), ("track", "Aufzeichnung")]
    assert analysis.items[1].icon == "Lodging"
    assert analysis.items[2].duration_s == 30
    kmz = tmp_path / "tour.kmz"
    with zipfile.ZipFile(kmz, "w") as zf:
        zf.write(FIXTURES / "tour.kml", "doc.kml")
    assert len(analyze_file(str(kmz)).items) == 3


def test_geojson() -> None:
    track, poi = analyze_file(str(FIXTURES / "ride.geojson")).items
    assert track.name == "Feierabendrunde" and track.type_key == "cycling"
    assert track.duration_s == 120
    assert poi.kind == "poi" and poi.name == "Biergarten" and poi.icon == "Restaurant"


def test_broken_file() -> None:
    with pytest.raises(ParseError, match="XML"):
        analyze_file(str(FIXTURES / "broken.gpx"))


def test_xml_entities_are_not_expanded(tmp_path: Path) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP-SECRET")
    evil = tmp_path / "evil.gpx"
    evil.write_text(
        f'<?xml version="1.0"?><!DOCTYPE gpx [<!ENTITY x SYSTEM "file://{secret}">]>'
        '<gpx xmlns="http://www.topografix.com/GPX/1/1"><wpt lat="1" lon="1"><name>&x;</name>'
        "</wpt></gpx>"
    )
    try:
        items = analyze_file(str(evil)).items
    except ParseError:
        return
    assert all("TOP-SECRET" not in (i.name or "") for i in items)


def test_polyline_roundtrip() -> None:
    lat = np.array([38.5, 40.7, 43.252])
    lon = np.array([-120.2, -120.95, -126.453])
    encoded = encode_polyline(lat, lon)
    assert encoded == "_p~iF~ps|U_ulLnnqC_mqNvxq`@"  # reference example from Google
    assert decode_polyline(encoded) == [(38.5, -120.2), (40.7, -120.95), (43.252, -126.453)]


def test_simplify_keeps_shape_within_tolerance() -> None:
    lat = 47 + np.linspace(0, 0.01, 200)
    lon = 11 + 0.00001 * np.sin(np.linspace(0, 20, 200))  # < 1 m wiggle
    s_lat, _ = simplify(lat, lon, 5.0)
    assert len(s_lat) == 2
    assert (s_lat[0], s_lat[-1]) == pytest.approx((lat[0], lat[-1]))


def test_haversine() -> None:
    # one degree of latitude ~ 111.2 km
    assert haversine(np.array([47.0]), np.array([11.0]), np.array([48.0]), np.array([11.0]))[
        0
    ] == pytest.approx(111_195, rel=1e-3)


def test_ascent_hysteresis() -> None:
    noisy = np.array([100, 101, 99, 102, 100, 110, 108, 111, 100.0])
    up, down = ascent_descent(noisy)
    assert (up, down) == (10.0, 10.0)


@pytest.mark.parametrize(
    ("raw", "key"),
    [("Hiking", "hiking"), ("mountain_biking", "mtb"), ("Road Biking", "cycling"),
     ("TRAIL-RUNNING", "trail_running"), ("", "other"), (None, "other"), ("xyz", "other")],
)  # fmt: skip
def test_activity_type_mapping(raw: str | None, key: str) -> None:
    assert map_activity_type(raw) == key


@pytest.mark.parametrize(
    ("raw", "symbol"),
    [
        (("Parking Area",), "Parking Area"),  # Garmin name, exact
        (("drinking water",), "Drinking Water"),  # case-insensitive
        (("file:Locus.zip:summit.png",), "Summit"),  # Locus icon path
        (("#hut",), "Lodging"),  # KML style id
        ((None, None, "Biergarten am See"), "Restaurant"),  # name as last resort
        (("Flag, Red",), "Flag, Blue"),
        ((None,), "Waypoint"),
        (("xyz",), "Waypoint"),
    ],
)
def test_garmin_symbol_mapping(raw: tuple, symbol: str) -> None:
    assert map_symbol(*raw) == symbol


def test_symbols_have_glyphs() -> None:
    assert len({s.key for s in SYMBOLS}) == len(SYMBOLS)
    assert glyph("Summit") == "landscape" and glyph(None) == "place" and glyph("??") == "place"


def test_item_streams() -> None:
    streams = item_streams(str(FIXTURES / "simple.gpx"), 2)
    assert streams["kind"] == "track"
    assert len(streams["lat"]) == 6
    assert streams["time"][0] == 0 and streams["time"][-1] == 3660
    assert streams["hr"][:3] == [100, 120, 140] and streams["hr"][3] is None
    assert streams["dist"][-1] == pytest.approx(3 * 111.2, rel=0.01)
    with pytest.raises(ParseError):
        item_streams(str(FIXTURES / "simple.gpx"), 9)
