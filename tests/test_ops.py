import io
import shutil
import zipfile
from pathlib import Path

import pytest

from app.ingest.gpx import parse_gpx
from app.library import ops
from app.library.paths import PathError, resolve_rel

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    r = tmp_path / "library"
    (r / "Touren").mkdir(parents=True)
    shutil.copy(FIXTURES / "simple.gpx", r / "Touren" / "Runde.gpx")
    return r


def zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


@pytest.mark.parametrize(
    "rel", ["../x", "Touren/../../x", "..", ".hidden", "a/.stfolder", "a/b\x00c"]
)
def test_resolve_rejects_unsafe_paths(root: Path, rel: str) -> None:
    with pytest.raises(PathError):
        resolve_rel(root, rel)


def test_resolve_normalizes_into_root(root: Path) -> None:
    assert resolve_rel(root, "/etc") == root.resolve() / "etc"
    assert resolve_rel(root, "a//b/") == root.resolve() / "a" / "b"
    assert resolve_rel(root, "") == root.resolve()


def test_resolve_rejects_symlink_escape(root: Path, tmp_path: Path) -> None:
    (tmp_path / "outside").mkdir()
    (root / "link").symlink_to(tmp_path / "outside")
    with pytest.raises(PathError, match="außerhalb"):
        resolve_rel(root, "link")


def test_folder_crud(root: Path) -> None:
    assert ops.create_folder(root, "Touren", "Alpen") == "Touren/Alpen"
    with pytest.raises(ops.OpsError, match="existiert"):
        ops.create_folder(root, "Touren", "Alpen")
    with pytest.raises(PathError):
        ops.create_folder(root, "Touren", "a/b")
    assert ops.rename(root, "Touren/Alpen", "Berge") == "Touren/Berge"
    assert ops.move(root, ["Touren/Runde.gpx"], "Touren/Berge") == ["Touren/Berge/Runde.gpx"]
    with pytest.raises(ops.OpsError, match="in sich selbst"):
        ops.move(root, ["Touren"], "Touren/Berge")
    ops.delete(root, ["Touren/Berge"])
    assert not (root / "Touren" / "Berge").exists()
    with pytest.raises(ops.OpsError):
        ops.delete(root, [""])


def test_rename_keeps_extension(root: Path) -> None:
    assert ops.rename(root, "Touren/Runde.gpx", "Neue Runde") == "Touren/Neue Runde.gpx"


def test_upload_single_and_unique_names(root: Path) -> None:
    data = (FIXTURES / "simple.gpx").read_bytes()
    assert ops.save_upload(root, "Touren", "Runde.gpx", data) == ["Touren/Runde (2).gpx"]
    assert ops.save_upload(root, "", "C:\\Users\\x\\Tour: 1?.gpx", data) == ["Tour_ 1_.gpx"]
    with pytest.raises(ops.OpsError, match="nur GPX"):
        ops.save_upload(root, "", "notes.txt", b"x")


def test_zip_import_keeps_structure_and_skips_junk(root: Path) -> None:
    gpx = (FIXTURES / "simple.gpx").read_bytes()
    data = zip_bytes(
        {
            "Urlaub/2024/Tag 1.gpx": gpx,
            "Urlaub/route.kml": (FIXTURES / "tour.kml").read_bytes(),
            "../../evil.gpx": gpx,
            "__MACOSX/Urlaub/._Tag 1.gpx": b"junk",
            "Urlaub/.DS_Store": b"junk",
            "Urlaub/readme.txt": b"x",
        }
    )
    written = ops.save_upload(root, "Touren", "export.zip", data)
    assert sorted(written) == ["Touren/Urlaub/2024/Tag 1.gpx", "Touren/Urlaub/route.kml"]
    assert not (root.parent / "evil.gpx").exists()


def test_zip_without_tracks(root: Path) -> None:
    with pytest.raises(ops.OpsError, match="keine"):
        ops.save_upload(root, "", "x.zip", zip_bytes({"a.txt": b"x"}))
    with pytest.raises(ops.OpsError, match="Ungültige"):
        ops.save_upload(root, "", "x.zip", b"not a zip")


def test_gpx_write_back(root: Path) -> None:
    path = root / "Touren" / "Runde.gpx"
    ops.write_gpx_metadata(path, 2, "Neuer <Titel> & mehr", "Neue Beschreibung")
    ops.write_gpx_metadata(path, 3, "Route mit Name", "Route bekommt desc")
    ops.write_gpx_metadata(path, 0, "Parken", None)
    items = parse_gpx(path)
    assert items[2].name == "Neuer <Titel> & mehr" and items[2].description == "Neue Beschreibung"
    assert items[3].description == "Route bekommt desc"
    assert items[0].name == "Parken" and items[0].description is None
    text = path.read_text()
    # extensions, namespaces and points survive; desc sits after name as GPX requires
    assert "gpxtpx:hr" in text and "locus:icon" in text and 'creator="Locus Map 3"' in text
    assert text.index("<name>Route mit Name</name>") < text.index("<desc>Route bekommt desc</desc>")
    assert len(items[2].lat) == 6
    with pytest.raises(ops.OpsError):
        ops.write_gpx_metadata(path, 9, "x", None)
