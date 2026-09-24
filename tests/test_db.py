from pathlib import Path

import pytest

from app.db import Database
from app.db.migrate import MigrationError, apply_migrations, discover_migrations


def test_init_creates_wal_db_and_is_idempotent(tmp_path: Path) -> None:
    db = Database(tmp_path / "sub" / "index.sqlite")
    assert db.init() == [m.version for m in discover_migrations()]
    assert db.init() == []
    with db.connect() as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"users", "schema_migrations"} <= tables


def test_migrations_applied_in_order(tmp_path: Path) -> None:
    mig = tmp_path / "mig"
    mig.mkdir()
    (mig / "0002_second.sql").write_text("INSERT INTO t VALUES (2);")
    (mig / "0001_first.sql").write_text("CREATE TABLE t (v INTEGER);")
    db = Database(tmp_path / "x.sqlite")
    with db.connect() as conn:
        assert apply_migrations(conn, mig) == [1, 2]
        assert conn.execute("SELECT v FROM t").fetchall()[0][0] == 2


def test_failed_migration_is_rolled_back(tmp_path: Path) -> None:
    mig = tmp_path / "mig"
    mig.mkdir()
    (mig / "0001_ok.sql").write_text("CREATE TABLE a (v INTEGER);")
    (mig / "0002_broken.sql").write_text("CREATE TABLE b (v INTEGER); SELECT * FROM nope;")
    db = Database(tmp_path / "x.sqlite")
    with db.connect() as conn:
        with pytest.raises(MigrationError, match="0002_broken"):
            apply_migrations(conn, mig)
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        versions = [r[0] for r in conn.execute("SELECT version FROM schema_migrations")]
    assert "a" in tables and "b" not in tables
    assert versions == [1]


@pytest.mark.parametrize("name", ["1_short.sql", "0001-dash.sql", "0001_Upper.sql"])
def test_invalid_migration_names(tmp_path: Path, name: str) -> None:
    (tmp_path / name).write_text("")
    with pytest.raises(MigrationError, match="Ungültiger"):
        discover_migrations(tmp_path)


def test_duplicate_versions(tmp_path: Path) -> None:
    (tmp_path / "0001_a.sql").write_text("")
    (tmp_path / "0001_b.sql").write_text("")
    with pytest.raises(MigrationError, match="Doppelte"):
        discover_migrations(tmp_path)


def test_db_newer_than_code_is_rejected(tmp_path: Path) -> None:
    mig = tmp_path / "mig"
    mig.mkdir()
    (mig / "0001_a.sql").write_text("")
    db = Database(tmp_path / "x.sqlite")
    with db.connect() as conn:
        apply_migrations(conn, mig)
        conn.execute("INSERT INTO schema_migrations (version, name) VALUES (7, 'future')")
        with pytest.raises(MigrationError, match=r"\[7\]"):
            apply_migrations(conn, mig)
