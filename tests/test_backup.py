import sqlite3
import sys
from pathlib import Path

import pytest

from app import backup
from app.auth import users
from app.backup import BackupService, list_backups, snapshot
from app.config import get_settings
from app.db import Database
from app.jobs import jobs


def rows(path: Path, sql: str) -> list:
    conn = sqlite3.connect(path)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def test_snapshot_is_consistent_and_rotated(db: Database, tmp_path: Path) -> None:
    users.create_user(db, "anna", "password-1234")
    # a write in progress is not in the copy; committed data is (WAL included)
    writer = sqlite3.connect(db.path, isolation_level=None)
    writer.execute("BEGIN IMMEDIATE")
    writer.execute("INSERT INTO groups (name) VALUES ('uncommitted')")
    dest = tmp_path / "backups"
    first = snapshot(db.path, dest, keep=2)
    writer.execute("ROLLBACK")
    writer.close()
    assert rows(first.path, "SELECT username FROM users") == [("anna",)]
    assert rows(first.path, "SELECT count(*) FROM groups") == [(0,)]
    assert rows(first.path, "PRAGMA integrity_check") == [("ok",)]
    assert rows(first.path, "PRAGMA journal_mode") == [("delete",)]  # one self-contained file
    assert not list(dest.glob("*.tmp")) and not list(dest.glob("*-wal"))

    made = [first] + [snapshot(db.path, dest, keep=2) for _ in range(3)]
    kept = list_backups(dest)
    assert [f.path for f in kept] == [made[-1].path, made[-2].path]  # newest two


async def test_service_records_jobs(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    service = BackupService(get_settings())
    f = await service.run()
    assert f is not None and f.path.parent == get_settings().backup_dir
    job = jobs.last("backup")
    assert job and job.ok and f.path.name in (job.message or "")

    def broken(*_a: object) -> None:
        raise backup.BackupError("Platte voll")

    monkeypatch.setattr(backup, "snapshot", broken)
    assert await service.run() is None
    assert service.last_error == "Platte voll"
    job = jobs.last("backup")
    assert job and job.ok is False and job.message == "Platte voll"


def test_cli(db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    monkeypatch.setattr(sys, "argv", ["app.backup", "--dest", str(tmp_path / "x"), "--keep", "1"])
    backup.main()
    out = capsys.readouterr().out
    assert "index-" in out and len(list_backups(tmp_path / "x")) == 1
