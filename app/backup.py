"""Consistent SQLite snapshots of ``index.sqlite`` (notes, styles, shares, tokens … live only
there). Uses SQLite's online backup API, so the copy is consistent even while Pathifier
writes – never copy the live file (or its -wal) by hand.

    uv run python -m app.backup                 # one snapshot into $PATHIFIER_DATA_DIR/backups
    uv run python -m app.backup --dest /mnt/nas --keep 30

The running app also takes one every ``PATHIFIER_BACKUP_INTERVAL`` seconds (default daily)
and keeps the newest ``PATHIFIER_BACKUP_KEEP``. A file backup of the data directory (e.g.
Proxmox Backup Server) then always contains a consistent database copy.
"""

import argparse
import asyncio
import logging
import os
import sqlite3
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from nicegui import background_tasks, run

from app.config import Settings, get_settings
from app.i18n import tr
from app.jobs import jobs

log = logging.getLogger(__name__)
PATTERN = "index-*.sqlite"


class BackupError(RuntimeError):
    pass


@dataclass(frozen=True)
class BackupFile:
    path: Path
    size: int
    mtime: float


def list_backups(dest: Path) -> list[BackupFile]:
    """Newest first."""
    if not dest.is_dir():
        return []
    files = [BackupFile(p, p.stat().st_size, p.stat().st_mtime) for p in dest.glob(PATTERN)]
    return sorted(files, key=lambda f: _order(f.path.name), reverse=True)


def _order(name: str) -> tuple[str, int]:
    """index-20260924-085646.sqlite < index-20260924-085646-2.sqlite (same second)."""
    stem = name.removeprefix("index-").removesuffix(".sqlite")
    stamp, _, n = stem[:15], stem[15:16], stem[16:]
    return stamp, int(n) if n.isdigit() else 1


def snapshot(db_path: Path, dest: Path, keep: int) -> BackupFile:
    """Write a checked snapshot, then drop the oldest beyond ``keep``."""
    dest.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    # several in one second: numbered after the highest existing one, never a freed lower name
    same = [_order(p.name)[1] for p in dest.glob(f"index-{stamp}*.sqlite")]
    n = max(same, default=0) + 1
    target = dest / (f"index-{stamp}.sqlite" if n == 1 else f"index-{stamp}-{n}.sqlite")
    tmp = target.with_suffix(".sqlite.tmp")
    try:
        src = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True, timeout=30)
        dst = sqlite3.connect(tmp)
        try:
            src.backup(dst)
            result = dst.execute("PRAGMA quick_check").fetchone()[0]
            if result != "ok":
                raise BackupError(tr("Prüfung der Kopie fehlgeschlagen: {0}", result))
            dst.execute("PRAGMA journal_mode = DELETE")  # a single self-contained file
        finally:
            dst.close()
            src.close()
        os.replace(tmp, target)
    except sqlite3.Error as e:
        raise BackupError(tr("Sicherung fehlgeschlagen: {0}", e)) from e
    finally:
        tmp.unlink(missing_ok=True)
    for old in list_backups(dest)[keep:]:
        old.path.unlink(missing_ok=True)
    return BackupFile(target, target.stat().st_size, target.stat().st_mtime)


class BackupService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.last_error: str | None = None
        self._task: asyncio.Task | None = None
        self._lock = asyncio.Lock()

    def backups(self) -> list[BackupFile]:
        return list_backups(self.settings.backup_dir)

    async def run(self) -> BackupFile | None:
        async with self._lock:
            with jobs.track("backup", tr("Datenbank sichern")) as job:
                try:
                    f = await run.io_bound(
                        snapshot, self.settings.db_path, self.settings.backup_dir,
                        self.settings.backup_keep,
                    )  # fmt: skip
                except BackupError as e:
                    log.error("%s", e)
                    self.last_error = str(e)
                    job.ok, job.message = False, str(e)
                    return None
                self.last_error = None
                job.message = f"{f.path.name} ({f.size // 1024} KB)"
                log.info("Sicherung %s", job.message)
                return f

    async def _periodic(self) -> None:
        interval = self.settings.backup_interval_s
        newest = next(iter(self.backups()), None)
        # due right after a restart if the last snapshot is older than the interval
        wait = 60 if newest is None else max(60, interval - (time.time() - newest.mtime))
        while True:
            await asyncio.sleep(wait)
            await self.run()
            wait = interval

    def start(self) -> None:
        if self.settings.backup_interval_s > 0:
            self._task = background_tasks.create(self._periodic(), name="backup-periodic")

    def stop(self) -> None:
        if self._task:
            self._task.cancel()
            self._task = None


@lru_cache(maxsize=1)
def get_backup_service() -> BackupService:
    return BackupService(get_settings())


def main() -> None:
    settings = get_settings()
    parser = argparse.ArgumentParser(description=tr("Konsistente Sicherung von index.sqlite"))
    parser.add_argument("--dest", type=Path, default=settings.backup_dir)
    parser.add_argument("--keep", type=int, default=settings.backup_keep)
    args = parser.parse_args()
    f = snapshot(settings.db_path, args.dest, max(1, args.keep))
    print(f"{f.path} ({f.size // 1024} KB)")


if __name__ == "__main__":
    main()
