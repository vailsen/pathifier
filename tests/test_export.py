from pathlib import Path

import fitdecode
import numpy as np

from app.ingest.export import load_track, to_course, to_gpx
from app.ingest.gpx import parse_gpx
from app.ingest.models import ParsedTrack

FIXTURES = Path(__file__).parent / "fixtures"


def messages(data: bytes) -> dict[str, list[dict]]:
    import io

    out: dict[str, list[dict]] = {}
    with fitdecode.FitReader(io.BytesIO(data), check_crc=fitdecode.CrcCheck.RAISE) as r:
        for frame in r:
            if isinstance(frame, fitdecode.FitDataMessage):
                out.setdefault(frame.name, []).append({f.name: f.value for f in frame.fields})
    return out


def test_course_from_gpx_with_times() -> None:
    track = load_track(FIXTURES / "simple.gpx", 2)
    data = to_course(track, "Rundweg & Gipfel – ein sehr langer Name", "hiking")
    msgs = messages(data)
    assert msgs["file_id"][0]["type"] == "course"
    course = msgs["course"][0]
    assert course["sport"] == "hiking"
    assert course["name"] == "Rundweg & Gipfe"  # FIT course names: 15 bytes
    records = msgs["record"]
    assert len(records) == len(track)
    assert records[0]["position_lat"] / 2**31 * 180 == pytest_approx(47.5)
    assert msgs["lap"][0]["total_distance"] == pytest_approx(records[-1]["distance"])


def pytest_approx(x: float):
    import pytest

    return pytest.approx(x, abs=1e-4)


def test_course_without_times_gets_synthetic_pace() -> None:
    route = load_track(FIXTURES / "simple.gpx", 3)  # <rte> without timestamps
    records = messages(to_course(route, "Route", "cycling"))["record"]
    t0, t1 = records[0]["timestamp"], records[-1]["timestamp"]
    km = records[-1]["distance"] / 1000
    assert abs((t1 - t0).total_seconds() / 3600 - km / 20) < 0.01  # 20 km/h


def test_long_course_is_thinned() -> None:
    n = 10_000
    lat = 47 + np.linspace(0, 0.1, n)
    nan = np.full(n, np.nan)
    track = ParsedTrack(None, None, None, lat, np.full(n, 11.0), nan, nan, nan, nan, nan)
    records = messages(to_course(track, "Lang", None))["record"]
    assert len(records) <= 3001 and records[-1]["position_lat"] / 2**31 * 180 == pytest_approx(47.1)


def test_fit_to_gpx_roundtrip(tmp_path: Path) -> None:
    track = load_track(FIXTURES / "simple.gpx", 2)
    path = tmp_path / "x.gpx"
    path.write_bytes(to_gpx(track, "Titel <mit> & Zeichen", "mtb"))
    [back] = parse_gpx(path)
    assert back.name == "Titel <mit> & Zeichen" and back.raw_type == "mtb"
    assert back.segment_starts == track.segment_starts
    assert np.allclose(back.lat, track.lat) and back.hr[1] == 120 and back.cadence[0] == 80
