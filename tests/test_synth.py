import hashlib
import xml.etree.ElementTree as ET
from pathlib import Path

import fitdecode
import pytest

from tests.synth.fitwriter import crc16
from tests.synth.generator import Config, Summary, generate

GPX = "{http://www.topografix.com/GPX/1/1}"


@pytest.fixture(scope="module")
def dataset(tmp_path_factory: pytest.TempPathFactory) -> tuple[Config, Summary]:
    cfg = Config(out=tmp_path_factory.mktemp("synth"), tracks=40, activities=60, pois=90, seed=7)
    return cfg, generate(cfg, jobs=2)


def _fit_messages(path: Path) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    with fitdecode.FitReader(path, check_crc=fitdecode.CrcCheck.RAISE) as reader:
        for frame in reader:
            if isinstance(frame, fitdecode.FitDataMessage):
                values = {f.name: f.value for f in frame.fields}
                out.setdefault(frame.name, []).append(values)
    return out


def test_crc16_matches_fit_reference() -> None:
    # CRC-16/ARC check value
    assert crc16(b"123456789") == 0xBB3D


def test_counts(dataset: tuple[Config, Summary]) -> None:
    cfg, summary = dataset
    user = cfg.out / "users" / cfg.user
    assert len(list((user / "garmin").glob("*.fit"))) == cfg.activities == summary.fit_files
    assert summary.library_tracks == cfg.tracks
    assert summary.library_pois == cfg.pois
    assert summary.commutes == round(cfg.activities * cfg.commute_share)

    tracks = pois = files = 0
    for path in (user / "library").rglob("*"):
        if path.suffix not in (".gpx", ".kml") or "sync-conflict" in path.name:
            continue
        if path.name.startswith(".syncthing."):
            continue
        files += 1
        root = ET.parse(path).getroot()
        if path.suffix == ".kml":
            tracks += 1
            continue
        tracks += len(root.findall(f"{GPX}trk"))
        pois += len(root.findall(f"{GPX}wpt"))
    assert (files, tracks, pois) == (summary.library_files, cfg.tracks, cfg.pois)


def test_fit_files_decode(dataset: tuple[Config, Summary]) -> None:
    cfg, _ = dataset
    for path in sorted((cfg.out / "users" / cfg.user / "garmin").glob("*.fit"))[:10]:
        msgs = _fit_messages(path)
        [session] = msgs["session"]
        records = msgs["record"]
        assert len(records) > 20
        assert session["sport"] in {"running", "cycling", "walking", "hiking"}
        assert session["total_distance"] == pytest.approx(records[-1]["distance"], abs=0.02)
        assert session["start_time"] <= records[0]["timestamp"]
        assert 0 < session["max_speed"] < 25  # m/s
        assert all(-90 < r["position_lat"] / 2**31 * 180 < 90 for r in records)


def test_duplicates_match_their_activity(dataset: tuple[Config, Summary]) -> None:
    cfg, summary = dataset
    exports = sorted((cfg.out / "users" / cfg.user / "library" / "Garmin-Export").rglob("*.gpx"))
    exports = [p for p in exports if "sync-conflict" not in p.name]
    assert len(exports) == summary.duplicates > 0
    for gpx in exports:
        activity_id = gpx.stem.removeprefix("activity_")
        fit = cfg.out / "users" / cfg.user / "garmin" / f"{activity_id}.fit"
        records = _fit_messages(fit)["record"]
        points = ET.parse(gpx).getroot().findall(f"{GPX}trk/{GPX}trkseg/{GPX}trkpt")
        assert len(points) == len(records)
        first_time = points[0].find(f"{GPX}time").text
        assert first_time == records[0]["timestamp"].strftime("%Y-%m-%dT%H:%M:%SZ")


def test_commute_series_repeat_routes(dataset: tuple[Config, Summary]) -> None:
    cfg, _ = dataset
    starts: list[tuple[float, float]] = []
    for path in (cfg.out / "users" / cfg.user / "garmin").glob("*.fit"):
        msgs = _fit_messages(path)
        if (
            msgs["session"][0]["sub_sport"] == "generic"
            and msgs["session"][0]["sport"] == "cycling"
        ):
            r = msgs["record"][0]
            starts.append(
                (
                    round(r["position_lat"] / 2**31 * 180, 2),
                    round(r["position_long"] / 2**31 * 180, 2),
                )
            )
    # few distinct route ends (3 routes, both directions) for many commutes
    assert len(starts) >= 10
    assert len(set(starts)) <= 8


def test_syncthing_noise(dataset: tuple[Config, Summary]) -> None:
    cfg, _ = dataset
    lib = cfg.out / "users" / cfg.user / "library"
    assert (lib / ".stfolder").is_dir()
    assert len(list(lib.rglob("*.sync-conflict-*"))) == 1
    assert len(list(lib.rglob(".syncthing.*.tmp"))) == 1


def test_gpx_escapes_special_characters(dataset: tuple[Config, Summary]) -> None:
    cfg, _ = dataset
    descs = [
        el.text
        for p in (cfg.out / "users" / cfg.user / "library").rglob("*.gpx")
        if not p.name.startswith(".syncthing.")
        for el in ET.parse(p).getroot().iter(f"{GPX}desc")
    ]
    assert any(d and "<Mai>" in d and "&" in d for d in descs)


def _digest(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if p.is_file():
            h.update(str(p.relative_to(root)).encode())
            h.update(p.read_bytes())
    return h.hexdigest()


def test_deterministic(tmp_path: Path) -> None:
    kwargs = {"tracks": 8, "activities": 10, "pois": 12, "seed": 3}
    generate(Config(out=tmp_path / "a", **kwargs), jobs=2)
    generate(Config(out=tmp_path / "b", **kwargs), jobs=1)
    assert _digest(tmp_path / "a") == _digest(tmp_path / "b")
    generate(Config(out=tmp_path / "c", **{**kwargs, "seed": 4}), jobs=2)
    assert _digest(tmp_path / "a") != _digest(tmp_path / "c")
