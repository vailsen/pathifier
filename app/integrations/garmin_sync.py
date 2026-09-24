"""Garmin connection and sync per user.

- Connect: e-mail + password (+ MFA code) -> OAuth tokens, stored encrypted. The password is
  only held for the duration of the login call; the pending MFA state only in memory.
- Sync: list activities (newest first), download new ones as FIT into
  ``/data/users/<u>/garmin/<activityId>.fit`` (only the sync writes there), index them.
  The initial sync walks the whole history; later syncs stop at the first page with nothing new.
- Every failure ends up in ``garmin_state`` and never affects the rest of the app.
"""

import asyncio
import logging
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from nicegui import Event, background_tasks, run

from app.auth import secrets
from app.auth.users import get_user
from app.config import Settings, get_settings
from app.db import Database, get_db
from app.integrations.garmin import (
    PAGE_SIZE,
    Activity,
    ConnectBackend,
    GarminAuthError,
    GarminBackend,
    GarminClient,
    GarminError,
    GarminRateLimited,
    LoginSession,
    extract_fit,
)
from app.jobs import jobs
from app.library.ops import _atomic_write
from app.library.service import LibraryService, get_library_service

log = logging.getLogger(__name__)

LOGIN_TTL_S = 600
INDEX_EVERY = 25  # downloads between progressive index runs


@dataclass
class GarminStatus:
    connected: bool
    account: str | None = None
    state: str = "idle"  # idle | running | error | auth_error
    message: str | None = None
    last_sync_at: str | None = None
    initial_done: bool = False
    done: int = 0
    total: int = 0
    activities: int = 0


def garmin_dir(settings: Settings, username: str) -> Path:
    return settings.users_dir / username / "garmin"


class GarminService:
    def __init__(
        self, db: Database, settings: Settings, library: LibraryService, backend: GarminBackend
    ) -> None:
        self.db = db
        self.settings = settings
        self.library = library
        self.backend = backend
        self.changed: Event[int] = Event()  # user_id: status changed
        self._logins: dict[int, tuple[LoginSession, float, str]] = {}
        self._locks: dict[int, asyncio.Lock] = {}
        self._tasks: list[asyncio.Task] = []

    # ------------------------------------------------------------ state

    def status(self, user_id: int) -> GarminStatus:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM garmin_state WHERE user_id = ?", (user_id,)
            ).fetchone()
            connected = conn.execute(
                "SELECT 1 FROM credentials WHERE user_id = ? AND service = 'garmin'", (user_id,)
            ).fetchone()
            count = conn.execute(
                "SELECT count(*) FROM files WHERE owner_id = ? AND source = 'garmin'", (user_id,)
            ).fetchone()[0]
        if row is None:
            return GarminStatus(connected=bool(connected), activities=count)
        return GarminStatus(
            connected=bool(connected), account=row["account"], state=row["state"],
            message=row["message"], last_sync_at=row["last_sync_at"],
            initial_done=bool(row["initial_done"]), done=row["done"], total=row["total"],
            activities=count,
        )  # fmt: skip

    def _set_state(self, user_id: int, **fields: object) -> None:
        cols = ", ".join(fields)
        marks = ", ".join("?" for _ in fields)
        updates = ", ".join(f"{k} = excluded.{k}" for k in fields)
        with self.db.connect() as conn:
            conn.execute(
                f"INSERT INTO garmin_state (user_id, {cols}) VALUES (?, {marks}) "
                f"ON CONFLICT (user_id) DO UPDATE SET {updates}",
                (user_id, *fields.values()),
            )
        self.changed.emit(user_id)

    # ------------------------------------------------------------ connect

    def _drop_stale_logins(self) -> None:
        now = time.monotonic()
        for uid in [u for u, (_, t, _) in self._logins.items() if now - t > LOGIN_TTL_S]:
            del self._logins[uid]

    async def start_login(self, user_id: int, email: str, password: str) -> bool:
        """Returns True if Garmin wants an MFA code (then call ``finish_mfa``)."""
        self._drop_stale_logins()
        session = self.backend.new_login()
        needs_mfa = await run.io_bound(session.start, email.strip(), password)
        if needs_mfa:
            self._logins[user_id] = (session, time.monotonic(), email.strip())
            return True
        await self._connected(user_id, session, email.strip())
        return False

    async def finish_mfa(self, user_id: int, code: str) -> None:
        self._drop_stale_logins()
        pending = self._logins.get(user_id)
        if pending is None:
            raise GarminError("Die Anmeldung ist abgelaufen – bitte erneut starten.")
        session, _, email = pending
        await run.io_bound(session.finish_mfa, code)  # a wrong code keeps the session for a retry
        del self._logins[user_id]
        await self._connected(user_id, session, email)

    async def _connected(self, user_id: int, session: LoginSession, email: str) -> None:
        secrets.store(self.db, user_id, "garmin", session.tokens())
        self._set_state(user_id, account=email, state="idle", message=None)
        self.request_sync(user_id)

    def disconnect(self, user_id: int) -> None:
        """Forget the tokens. Downloaded activities stay (they are the user's data)."""
        secrets.delete(self.db, user_id, "garmin")
        self._logins.pop(user_id, None)
        self._set_state(user_id, state="idle", message="Verbindung getrennt.")

    # ------------------------------------------------------------ sync

    def request_sync(self, user_id: int) -> None:
        background_tasks.create(self.sync(user_id), name=f"garmin-sync-{user_id}")

    async def sync(self, user_id: int) -> None:
        lock = self._locks.setdefault(user_id, asyncio.Lock())
        if lock.locked():
            return  # a sync is running; it picks up everything new anyway
        async with lock:
            with jobs.track("garmin", "Garmin-Sync", user_id) as job:
                await self._sync_guarded(user_id)
                s = self.status(user_id)
                job.ok, job.message = s.state not in ("error", "auth_error"), s.message

    async def _sync_guarded(self, user_id: int) -> None:
        """Every failure ends up in garmin_state, never as an exception."""
        try:
            await self._sync(user_id)
        except GarminAuthError as e:
            self._set_state(user_id, state="auth_error", message=str(e))
        except GarminRateLimited as e:
            self._set_state(user_id, state="error", message=str(e))
        except (GarminError, secrets.SecretError) as e:
            self._set_state(user_id, state="error", message=str(e))
        except Exception:
            log.exception("Garmin sync for user %s failed", user_id)
            self._set_state(user_id, state="error", message="Sync fehlgeschlagen (siehe Log).")

    async def _sync(self, user_id: int) -> None:
        user = get_user(self.db, user_id)
        tokens = secrets.load(self.db, user_id, "garmin")
        if user is None or tokens is None:
            return
        self._set_state(user_id, state="running", message="Verbinde …", done=0, total=0)
        client: GarminClient = await run.io_bound(self.backend.from_tokens, tokens)
        status = self.status(user_id)

        # 1. list: all pages on the first sync, otherwise until a page brings nothing new
        with self.db.connect() as conn:
            known = {
                r[0]
                for r in conn.execute(
                    # failed ones count as known too: activities without a FIT (manual
                    # entries) would otherwise make every sync page through the whole history
                    "SELECT activity_id FROM garmin_activities "
                    "WHERE user_id = ? AND (downloaded = 1 OR error IS NOT NULL)",
                    (user_id,),
                )
            }
        listed: list[Activity] = []
        start = 0
        while True:
            self._set_state(user_id, message=f"Lese Aktivitätenliste ({len(listed)}) …")
            page = await run.io_bound(client.list_activities, start, PAGE_SIZE)
            listed.extend(page)
            fresh = [a for a in page if a.id not in known]
            if len(page) < PAGE_SIZE or (status.initial_done and not fresh):
                break
            start += PAGE_SIZE
        self._save_metadata(user_id, listed)

        # 2. download what is missing, oldest first (a broken-off initial sync resumes cleanly)
        folder = garmin_dir(self.settings, user.username)
        folder.mkdir(parents=True, exist_ok=True)
        todo = sorted(
            (a for a in listed if a.id not in known and not (folder / f"{a.id}.fit").exists()),
            key=lambda a: a.start_time or 0,
        )
        errors = 0
        self._set_state(user_id, total=len(todo), done=0, message=f"Lade {len(todo)} Aktivitäten …")
        for i, activity in enumerate(todo, 1):
            try:
                raw = await run.io_bound(client.download_original, activity.id)
                data = extract_fit(raw)
                await run.io_bound(_atomic_write, folder / f"{activity.id}.fit", data)
                self._mark(user_id, activity.id, downloaded=True, error=None)
            except (GarminAuthError, GarminRateLimited):
                raise
            except GarminError as e:
                errors += 1
                self._mark(user_id, activity.id, downloaded=False, error=str(e))
            self._set_state(user_id, done=i)
            if i % INDEX_EVERY == 0:
                self.library.request_scan(user_id)  # progressive: the map fills while syncing
            await asyncio.sleep(self.settings.garmin_download_delay_s)
        # files that exist but were never marked (e.g. after an interrupted sync)
        for a in listed:
            if a.id not in known and (folder / f"{a.id}.fit").exists():
                self._mark(user_id, a.id, downloaded=True, error=None)

        # 3. refreshed tokens back into storage, index, done
        secrets.store(self.db, user_id, "garmin", await run.io_bound(client.dump_tokens))
        await self.library.scan(user_id)
        message = f"{len(todo) - errors} neue Aktivitäten" if todo else "Alles aktuell"
        if errors:
            message += f", {errors} nicht ladbar (z. B. ohne GPS-Datei)"
        self._set_state(
            user_id, state="idle", message=message, initial_done=1,
            last_sync_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        )  # fmt: skip

    def _save_metadata(self, user_id: int, activities: list[Activity]) -> None:
        with self.db.connect() as conn:
            conn.executemany(
                "INSERT INTO garmin_activities (user_id, activity_id, name, type_key, start_time) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT (user_id, activity_id) DO UPDATE SET "
                "name = excluded.name, type_key = excluded.type_key, "
                "start_time = excluded.start_time",
                [(user_id, a.id, a.name, a.type_key, a.start_time) for a in activities],
            )

    def _mark(self, user_id: int, activity_id: int, *, downloaded: bool, error: str | None) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE garmin_activities SET downloaded = ?, error = ? "
                "WHERE user_id = ? AND activity_id = ?",
                (int(downloaded), error, user_id, activity_id),
            )

    # ------------------------------------------------------------ lifecycle

    async def _periodic(self) -> None:
        while True:
            await asyncio.sleep(self.settings.garmin_sync_interval_s)
            with self.db.connect() as conn:
                ids = [r[0] for r in conn.execute(
                    "SELECT user_id FROM credentials WHERE service = 'garmin'")]  # fmt: skip
            for user_id in ids:
                await self.sync(user_id)

    def start(self) -> None:
        if self.settings.garmin_sync_interval_s > 0:
            self._tasks.append(background_tasks.create(self._periodic(), name="garmin-periodic"))

    def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        self._tasks.clear()


@lru_cache(maxsize=1)
def get_garmin_service() -> GarminService:
    return GarminService(get_db(), get_settings(), get_library_service(), ConnectBackend())
