"""Data for the admin's system page: per-user service state, file errors, jobs, log, backups.
Everything here is read-only and cheap enough to be refreshed every few seconds."""

import sqlite3
from dataclasses import dataclass

from app.backup import BackupFile, list_backups
from app.config import Settings
from app.db import Database
from app.jobs import Job, LogLine, jobs, log_buffer

FILE_ERRORS_LIMIT = 200


@dataclass
class UserStatus:
    id: int
    username: str
    is_active: bool
    is_admin: bool
    auth_source: str
    last_login_at: str | None
    files: int = 0
    garmin_files: int = 0
    errors: int = 0
    conflicts: int = 0
    last_scan: Job | None = None
    scanning: bool = False
    garmin: dict | None = None  # state, message, last_sync_at (None: not connected)
    immich: dict | None = None


@dataclass
class FileProblem:
    username: str
    source: str
    rel_path: str
    status: str  # error | conflict
    error: str | None


@dataclass
class SystemStatus:
    users: list[UserStatus]
    problems: list[FileProblem]
    problem_count: int
    running: list[Job]
    history: list[Job]
    log: list[LogLine]
    backups: list[BackupFile]
    db_size: int
    wal_size: int
    items: int


def _states(conn: sqlite3.Connection, table: str, service: str) -> dict[int, dict]:
    rows = conn.execute(
        f"SELECT s.user_id, s.state, s.message, s.last_sync_at FROM {table} s "
        "JOIN credentials c ON c.user_id = s.user_id AND c.service = ?",
        (service,),
    )
    return {r[0]: {"state": r[1], "message": r[2], "last_sync_at": r[3]} for r in rows}


def system_status(
    db: Database, settings: Settings, scanning: set[int] | None = None
) -> SystemStatus:
    with db.connect() as conn:
        users = [
            UserStatus(
                r["id"],
                r["username"],
                bool(r["is_active"]),
                bool(r["is_admin"]),
                r["auth_source"],
                r["last_login_at"],
            )
            for r in conn.execute(
                "SELECT id, username, is_active, is_admin, auth_source, last_login_at FROM users "
                "ORDER BY username"
            )
        ]
        by_id = {u.id: u for u in users}
        for r in conn.execute(
            "SELECT owner_id, source, status, count(*) AS n FROM files "
            "GROUP BY owner_id, source, status"
        ):
            u = by_id.get(r["owner_id"])
            if u is None:
                continue
            if r["status"] == "error":
                u.errors += r["n"]
            elif r["status"] == "conflict":
                u.conflicts += r["n"]
            if r["source"] == "garmin":
                u.garmin_files += r["n"]
            else:
                u.files += r["n"]
        garmin = _states(conn, "garmin_state", "garmin")
        immich = _states(conn, "immich_state", "immich")
        problems = [
            FileProblem(r["username"], r["source"], r["rel_path"], r["status"], r["error"])
            for r in conn.execute(
                "SELECT u.username, f.source, f.rel_path, f.status, f.error FROM files f "
                "JOIN users u ON u.id = f.owner_id WHERE f.status IN ('error', 'conflict') "
                "ORDER BY f.status DESC, u.username, f.rel_path LIMIT ?",
                (FILE_ERRORS_LIMIT,),
            )
        ]
        problem_count = conn.execute(
            "SELECT count(*) FROM files WHERE status IN ('error', 'conflict')"
        ).fetchone()[0]
        items = conn.execute("SELECT count(*) FROM items").fetchone()[0]
    for u in users:
        u.last_scan = jobs.last("scan", u.id)
        u.scanning = u.id in (scanning or set())
        u.garmin, u.immich = garmin.get(u.id), immich.get(u.id)
    wal = settings.db_path.with_name(settings.db_path.name + "-wal")
    return SystemStatus(
        users=users, problems=problems, problem_count=problem_count,
        running=sorted(jobs.running.values(), key=lambda j: j.started),
        history=list(jobs.history)[:50], log=list(log_buffer.lines)[:100],
        backups=list_backups(settings.backup_dir),
        db_size=settings.db_path.stat().st_size if settings.db_path.exists() else 0,
        wal_size=wal.stat().st_size if wal.exists() else 0, items=items,
    )  # fmt: skip
