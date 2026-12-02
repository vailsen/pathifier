from pathlib import Path

import pytest

from app.ingest.fit import fit_activity_type, parse_fit
from app.ingest.fitwrite import (
    SPORT_CYCLING,
    SUB_MOUNTAIN,
    FitRecord,
    FitSummary,
    encode_activity,
)
from app.ingest.models import ParseError
from app.ingest.pipeline import analyze_file

T0 = 1_720_000_000.0


def fit_file(tmp_path: Path, records: list[FitRecord], **summary: float) -> Path:
    start = summary.pop("start_ts", T0)
    s = FitSummary(
        sport=summary.pop("sport", SPORT_CYCLING),
        sub_sport=summary.pop("sub_sport", SUB_MOUNTAIN),
        start_ts=start,
        end_ts=start + 600,
        timer_s=500,
        distance_m=2000,
        ascent_m=123,
        descent_m=120,
        calories=321,
        avg_speed=4.0,
        max_speed=9.0,
        avg_hr=140,
        max_hr=170,
    )
    path = tmp_path / "a.fit"
    path.write_bytes(encode_activity(records, s, serial=1))
    return path


def rec(i: int, lat: float = 47.0) -> FitRecord:
    return FitRecord(T0 + i * 60, lat + i * 0.001, 11.0, 500 + i, i * 111.0, 2.0, 130, 80, 200)


def test_fit_track_with_session_totals(tmp_path: Path) -> None:
    path = fit_file(tmp_path, [rec(i) for i in range(5)])
    [track] = parse_fit(path)
    assert len(track) == 5 and track.raw_type == "mtb"
    assert track.hr[0] == 130 and track.power[0] == 200
    record = analyze_file(str(path)).items[0]
    # device totals win over values computed from the points
    assert record.distance_m == 2000 and record.ascent_m == 123 and record.calories == 321
    assert record.moving_s == 500 and record.duration_s == 600
    assert record.start_time == T0 and record.end_time == T0 + 600
    assert record.type_key == "mtb"
    assert analyze_file(str(path)).format == "fit"


def test_session_start_must_fit_the_records(tmp_path: Path) -> None:
    # an eTrex 35 via Garmin Connect: the session says 23:50, the points were recorded hours
    # earlier - the recorded (GPS) time wins, so list, filters and the detail chart agree
    path = fit_file(tmp_path, [rec(i) for i in range(5)], start_ts=T0 + 5 * 3600 + 50 * 60)
    record = analyze_file(str(path)).items[0]
    assert record.start_time == T0
    # a session started a few minutes before the first fix keeps its own start
    path = fit_file(tmp_path, [rec(i) for i in range(5)], start_ts=T0 - 240)
    assert analyze_file(str(path)).items[0].start_time == T0 - 240


def test_broken_fit(tmp_path: Path) -> None:
    path = tmp_path / "broken.fit"
    path.write_bytes(b"not a fit file at all")
    with pytest.raises(ParseError):
        parse_fit(path)


@pytest.mark.parametrize(
    ("sport", "sub", "key"),
    [("running", "trail", "trail_running"), ("cycling", "trail", "cycling"),
     ("cycling", "mountain", "mtb"), ("cycling", "road", "cycling"), ("hiking", None, "hiking"),
     ("alpine_skiing", None, "ski"), ("training", "strength_training", "other"),
     (17, None, "other")],
)  # fmt: skip
def test_fit_activity_types(sport: object, sub: object, key: str) -> None:
    assert fit_activity_type(sport, sub) == key
