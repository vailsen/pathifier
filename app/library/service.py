"""Keeps the index in sync with the disk: watcher (inotify) + mandatory polling rescan (NFS)."""

import asyncio
import contextlib
import logging
import multiprocessing
from collections.abc import AsyncIterator
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from nicegui import Event, background_tasks
from watchfiles import Change, awatch

from app.auth.users import User, get_user, list_users
from app.config import Settings, get_settings
from app.db import Database, get_db
from app.i18n import tr
from app.jobs import Job, jobs
from app.library import repo
from app.library.garmin_index import garmin_enricher
from app.library.paths import is_ignored, library_root
from app.library.postprocess import derived_stale, postprocess
from app.library.scanner import ScanResult, scan_library

log = logging.getLogger(__name__)


@dataclass
class ScanStatus:
    running: bool = False
    done: int = 0
    total: int = 0


def _summary(*results: ScanResult) -> str:
    total = ScanResult()
    for r in results:
        for k in ("added", "changed", "moved", "removed", "errors", "conflicts"):
            setattr(total, k, getattr(total, k) + getattr(r, k))
    parts = [f"{n} {label}" for n, label in (
        (total.added, tr("neu")), (total.changed, tr("geändert")), (total.moved, tr("verschoben")),
        (total.removed, tr("entfernt")), (total.errors, tr("Fehler")),
        (total.conflicts, tr("Konflikte")),
    ) if n]  # fmt: skip
    return ", ".join(parts) or tr("keine Änderungen")


class LibraryService:
    def __init__(self, db: Database, settings: Settings) -> None:
        self.db = db
        self.settings = settings
        self.changed: Event[int, int] = Event()  # owner_id, revision
        self.progress: Event[int, ScanStatus] = Event()
        self.status: dict[int, ScanStatus] = {}
        self._locks: dict[int, asyncio.Lock] = {}
        self._pending: set[int] = set()
        self._tasks: list[asyncio.Task] = []
        self._pool: ProcessPoolExecutor | None = None

    @property
    def pool(self) -> ProcessPoolExecutor:
        if self._pool is None:
            # spawn: forking a process with a running event loop and threads is unsafe
            self._pool = ProcessPoolExecutor(
                max_workers=self.settings.workers, mp_context=multiprocessing.get_context("spawn")
            )
        return self._pool

    def root_for(self, username: str) -> Path:
        return library_root(self.settings, username)

    @contextlib.asynccontextmanager
    async def exclusive(self, owner_id: int) -> AsyncIterator[None]:
        """No scan of this owner runs meanwhile (for swapping files and their index rows)."""
        async with self._locks.setdefault(owner_id, asyncio.Lock()):
            yield

    async def scan(self, owner_id: int) -> ScanResult | None:
        """Scan one user's library. Concurrent requests coalesce into one follow-up scan;
        callers always return after a scan that started after their call has finished."""
        lock = self._locks.setdefault(owner_id, asyncio.Lock())
        if lock.locked():
            self._pending.add(owner_id)
            async with lock:  # the running scan loops once more for us before releasing
                return None
        result = None
        async with lock:
            while True:
                self._pending.discard(owner_id)
                result = await self._scan_once(owner_id)
                if owner_id not in self._pending:
                    break
        return result

    async def _scan_once(self, owner_id: int) -> ScanResult | None:
        user = get_user(self.db, owner_id)
        if user is None:
            return None
        with jobs.track("scan", tr("Bibliothek einlesen"), owner_id) as job:
            result = await self._scan_user(user, job)
        return result

    async def _scan_user(self, user: User, job: Job) -> ScanResult | None:
        owner_id = user.id
        status = self.status.setdefault(owner_id, ScanStatus())
        status.running, status.done, status.total = True, 0, 0

        def on_progress(done: int, total: int) -> None:
            status.done, status.total = done, total
            self.progress.emit(owner_id, status)

        try:
            result = await scan_library(
                self.db,
                owner_id,
                self.root_for(user.username),
                self.pool,
                tolerance_m=self.settings.overview_tolerance_m,
                on_progress=on_progress,
            )
            garmin_root = self.settings.users_dir / user.username / "garmin"
            garmin = ScanResult()
            if garmin_root.is_dir():  # only the Garmin sync creates it
                with self.db.connect() as conn:
                    enrich = garmin_enricher(conn, owner_id)
                garmin = await scan_library(
                    self.db,
                    owner_id,
                    garmin_root,
                    self.pool,
                    tolerance_m=self.settings.overview_tolerance_m,
                    on_progress=on_progress,
                    source="garmin",
                    enrich=enrich,
                )
            derived = 0
            with self.db.connect() as conn:
                stale = derived_stale(conn, owner_id)  # computed by an older version
            if result.touched or garmin.touched or stale:
                derived = await asyncio.get_running_loop().run_in_executor(
                    self.pool, postprocess, str(self.db.path), owner_id, True
                )
        except Exception as e:
            log.exception("Scan für %s fehlgeschlagen", user.username)
            job.ok, job.message = False, f"{type(e).__name__}: {e}"
            return None
        finally:
            status.running = False
            self.progress.emit(owner_id, status)
        for source, r in ((tr("Bibliothek"), result), ("Garmin", garmin)):
            if r.touched:
                log.info(
                    "Scan %s/%s: +%d ~%d →%d -%d, %d Fehler, %d Konflikte",
                    user.username, source, r.added, r.changed, r.moved, r.removed, r.errors,
                    r.conflicts,
                )  # fmt: skip
        job.message = _summary(result, garmin)  # file errors are listed on the system page
        if result.touched or garmin.touched or derived:
            with self.db.connect() as conn:
                rev = repo.get_revision(conn)
            self.changed.emit(owner_id, rev)
        return result

    def request_scan(self, owner_id: int) -> None:
        background_tasks.create(self.scan(owner_id), name=f"scan-{owner_id}")

    async def scan_all(self) -> None:
        for user in list_users(self.db):
            if user.is_active:
                await self.scan(user.id)

    async def _poll(self) -> None:
        while True:
            await asyncio.sleep(self.settings.rescan_interval_s)
            await self.scan_all()

    async def _watch(self) -> None:
        users_dir = self.settings.users_dir
        users_dir.mkdir(parents=True, exist_ok=True)

        def relevant(_: Change, path: str) -> bool:
            return not is_ignored(Path(path).name)

        async for changes in awatch(users_dir, watch_filter=relevant, debounce=1500):
            names = set()
            for _, path in changes:
                parts = Path(path).relative_to(users_dir).parts
                if len(parts) >= 2 and parts[1] == "library":
                    names.add(parts[0])
            for user in list_users(self.db):
                if user.username in names:
                    self.request_scan(user.id)

    def start(self) -> None:
        self._tasks.append(background_tasks.create(self.scan_all(), name="initial-scan"))
        if self.settings.rescan_interval_s > 0:
            self._tasks.append(background_tasks.create(self._poll(), name="rescan-poll"))
        if self.settings.watch:
            self._tasks.append(background_tasks.create(self._watch(), name="library-watch"))

    def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        self._tasks.clear()
        if self._pool is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)
            self._pool = None


@lru_cache(maxsize=1)
def get_library_service() -> LibraryService:
    return LibraryService(get_db(), get_settings())
