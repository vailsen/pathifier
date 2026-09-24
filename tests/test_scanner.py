import os
import shutil
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from app.auth import users
from app.db import Database
from app.library import repo
from app.library.scanner import ScanResult, scan_library, walk_library

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def pool() -> Iterator[ThreadPoolExecutor]:
    with ThreadPoolExecutor(2) as p:
        yield p


@pytest.fixture
def owner(db: Database) -> int:
    return users.create_user(db, "anna", "anna-password-1").id


@pytest.fixture
def root(tmp_path: Path) -> Path:
    r = tmp_path / "library"
    (r / "Touren" / "Alpen").mkdir(parents=True)
    shutil.copy(FIXTURES / "simple.gpx", r / "Touren" / "Alpen" / "Runde.gpx")
    shutil.copy(FIXTURES / "tour.kml", r / "Touren" / "tour.kml")
    return r


async def scan(db: Database, owner: int, root: Path, pool) -> ScanResult:
    return await scan_library(db, owner, root, pool, tolerance_m=10)


def items(db: Database, owner: int) -> dict[tuple[str, int], int]:
    """(rel_path, idx) -> item id"""
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT f.rel_path, i.idx_in_file, i.id FROM items i JOIN files f ON f.id = i.file_id "
            "WHERE i.owner_id = ?",
            (owner,),
        ).fetchall()
    return {(r[0], r[1]): r[2] for r in rows}


def revision(db: Database, owner: int) -> int:
    with db.connect() as conn:
        return repo.get_revision(conn, owner)


def tombstones(db: Database, owner: int) -> set[int]:
    with db.connect() as conn:
        rows = conn.execute("SELECT item_id FROM item_tombstones WHERE owner_id = ?", (owner,))
        return {r[0] for r in rows}


def test_walk_ignores_sync_artifacts(root: Path) -> None:
    (root / ".stfolder").mkdir()
    (root / ".stignore").write_text("")
    (root / "Touren" / ".syncthing.Runde.gpx.tmp").write_text("x")
    (root / "Touren" / "~syncthing~x.gpx.tmp").write_text("x")
    (root / "Touren" / "notes.txt").write_text("x")
    (root / "Touren" / "Runde.sync-conflict-20240101-120000-ABCDEF1.gpx").write_text("x")
    os.symlink(root / "Touren", root / "link")
    state = walk_library(root)
    assert set(state.files) == {
        "Touren/Alpen/Runde.gpx",
        "Touren/tour.kml",
        "Touren/Runde.sync-conflict-20240101-120000-ABCDEF1.gpx",
    }
    assert state.files["Touren/Runde.sync-conflict-20240101-120000-ABCDEF1.gpx"].conflict
    assert state.folders == {"Touren", "Touren/Alpen"}


async def test_initial_scan_and_noop(db: Database, owner: int, root: Path, pool) -> None:
    result = await scan(db, owner, root, pool)
    assert (result.added, result.errors) == (2, 0)
    assert len(items(db, owner)) == 4 + 3
    rev = revision(db, owner)
    again = await scan(db, owner, root, pool)
    assert not again.touched
    assert revision(db, owner) == rev  # ETag stays stable


async def test_edit_keeps_item_ids(db: Database, owner: int, root: Path, pool) -> None:
    await scan(db, owner, root, pool)
    before = items(db, owner)
    path = root / "Touren" / "Alpen" / "Runde.gpx"
    path.write_text(path.read_text().replace("Rundweg &amp; Gipfel", "Neuer Name"))
    result = await scan(db, owner, root, pool)
    assert result.changed == 1
    assert items(db, owner) == before
    with db.connect() as conn:
        name = conn.execute(
            "SELECT name FROM items WHERE id = ?", (before[("Touren/Alpen/Runde.gpx", 2)],)
        ).fetchone()[0]
    assert name == "Neuer Name"


async def test_move_keeps_ids_and_marks_items_changed(
    db: Database, owner: int, root: Path, pool
) -> None:
    await scan(db, owner, root, pool)
    before = items(db, owner)
    rev = revision(db, owner)
    (root / "Archiv").mkdir()
    (root / "Touren" / "Alpen" / "Runde.gpx").rename(root / "Archiv" / "Runde 2024.gpx")
    result = await scan(db, owner, root, pool)
    assert (result.moved, result.added, result.removed) == (1, 0, 0)
    after = items(db, owner)
    assert after[("Archiv/Runde 2024.gpx", 2)] == before[("Touren/Alpen/Runde.gpx", 2)]
    with db.connect() as conn:
        changed = conn.execute(
            "SELECT count(*) FROM items WHERE owner_id = ? AND updated_rev > ?", (owner, rev)
        ).fetchone()[0]
    assert changed == 4
    assert not tombstones(db, owner)


async def test_delete_writes_tombstones(db: Database, owner: int, root: Path, pool) -> None:
    await scan(db, owner, root, pool)
    before = items(db, owner)
    (root / "Touren" / "tour.kml").unlink()
    result = await scan(db, owner, root, pool)
    assert result.removed == 1
    gone = {v for k, v in before.items() if k[0] == "Touren/tour.kml"}
    assert tombstones(db, owner) == gone
    with db.connect() as conn:
        revs = {
            r[0]
            for r in conn.execute(
                "SELECT deleted_rev FROM item_tombstones WHERE owner_id=?", (owner,)
            )
        }
    assert revs == {revision(db, owner)}


async def test_shrinking_file_tombstones_removed_items(
    db: Database, owner: int, root: Path, pool
) -> None:
    await scan(db, owner, root, pool)
    before = items(db, owner)
    path = root / "Touren" / "Alpen" / "Runde.gpx"
    text = path.read_text()
    path.write_text(text[: text.index("  <rte>")] + "</gpx>\n")
    await scan(db, owner, root, pool)
    assert tombstones(db, owner) == {before[("Touren/Alpen/Runde.gpx", 3)]}


async def test_conflicts_and_errors(db: Database, owner: int, root: Path, pool) -> None:
    shutil.copy(
        FIXTURES / "simple.gpx", root / "Touren" / "Runde.sync-conflict-20240101-120000-ABCDEF1.gpx"
    )
    shutil.copy(FIXTURES / "broken.gpx", root / "Touren" / "kaputt.gpx")
    result = await scan(db, owner, root, pool)
    assert (result.conflicts, result.errors) == (1, 1)
    with db.connect() as conn:
        files = repo.library_files(conn, owner)
    assert files["Touren/Runde.sync-conflict-20240101-120000-ABCDEF1.gpx"].status == "conflict"
    assert files["Touren/kaputt.gpx"].status == "error"
    assert "XML" in (files["Touren/kaputt.gpx"].error or "")
    assert not any(k[0].endswith(("kaputt.gpx", "ABCDEF1.gpx")) for k in items(db, owner))
    # unchanged broken file is not re-parsed on every scan
    assert not (await scan(db, owner, root, pool)).touched


async def test_folders_tracked(db: Database, owner: int, root: Path, pool) -> None:
    await scan(db, owner, root, pool)
    (root / "Leer").mkdir()
    result = await scan(db, owner, root, pool)
    assert result.folders_changed and result.touched
    with db.connect() as conn:
        folders = {
            r[0] for r in conn.execute("SELECT rel_path FROM folders WHERE owner_id=?", (owner,))
        }
    assert folders == {"Touren", "Touren/Alpen", "Leer"}
