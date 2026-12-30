"""Numbered SQL migrations (``migrations/NNNN_name.sql``), applied in order at startup."""

import logging
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from app.i18n import tr

log = logging.getLogger(__name__)

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_NAME_RE = re.compile(r"^(\d{4})_([a-z0-9_]+)\.sql$")


class MigrationError(RuntimeError):
    pass


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    path: Path


def discover_migrations(directory: Path = MIGRATIONS_DIR) -> list[Migration]:
    migrations: dict[int, Migration] = {}
    for path in sorted(directory.glob("*.sql")):
        match = _NAME_RE.match(path.name)
        if not match:
            raise MigrationError(tr("Ungültiger Migrationsname: {0}", path.name))
        version = int(match.group(1))
        if version in migrations:
            raise MigrationError(tr("Doppelte Migrationsnummer {0:04d}", version))
        migrations[version] = Migration(version, match.group(2), path)
    return [migrations[v] for v in sorted(migrations)]


def apply_migrations(conn: sqlite3.Connection, directory: Path = MIGRATIONS_DIR) -> list[int]:
    """Apply all pending migrations, each in its own transaction. Returns the applied versions."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        " version INTEGER PRIMARY KEY, name TEXT NOT NULL,"
        " applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')))"
    )
    applied = {row[0] for row in conn.execute("SELECT version FROM schema_migrations")}
    migrations = discover_migrations(directory)
    unknown = applied - {m.version for m in migrations}
    if unknown:
        raise MigrationError(
            tr("Datenbank kennt Migrationen, die dieser Version fehlen: {0}", sorted(unknown))
        )

    done: list[int] = []
    for migration in migrations:
        if migration.version in applied:
            continue
        sql = migration.path.read_text(encoding="utf-8")
        # version and name are validated by _NAME_RE, so formatting them in is safe
        script = (
            f"BEGIN;\n{sql}\n;\nINSERT INTO schema_migrations (version, name) "
            f"VALUES ({migration.version}, '{migration.name}');\nCOMMIT;"
        )
        try:
            conn.executescript(script)
        except sqlite3.Error as e:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise MigrationError(
                tr("Migration {0} fehlgeschlagen: {1}", migration.path.name, e)
            ) from e
        log.info("Migration %s angewendet", migration.path.name)
        done.append(migration.version)
    return done
