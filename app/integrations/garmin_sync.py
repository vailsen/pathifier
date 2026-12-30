"""Garmin connection and sync per user.

- Connect: e-mail + password (+ MFA code) -> OAuth tokens, stored encrypted. The password is
  only held for the duration of the login call; the pending MFA state only in memory.
- Sync: list activities (newest first), download new ones as FIT into
  ``/data/users/<u>/garmin/<activityId>.fit`` (only the sync writes there), index them.
  The initial sync walks the whole history; later syncs stop at the first page with nothing new.
- Every failure ends up in ``garmin_state`` and never affects the rest of the app.
"""

import asyncio
import json
import logging
import shutil
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from nicegui import Event, background_tasks, run

from app.auth import secrets
from app.auth.users import get_user
from app.config import Settings, get_settings, local_tz
from app.db import Database, get_db
from app.i18n import tr
from app.ingest.fit import fit_summary
from app.integrations import garmin_gear as gg
from app.integrations import garmin_import as gi
from app.integrations import garmin_summary as gs
from app.integrations import garmin_wellness as gw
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
from app.integrations.garmin_import import ImportResult
from app.jobs import jobs
from app.library import repo
from app.library.garmin_index import refresh_garmin_titles
from app.library.ops import _atomic_write
from app.library.service import LibraryService, get_library_service

log = logging.getLogger(__name__)

LOGIN_TTL_S = 600
INDEX_EVERY = 25  # downloads between progressive index runs
REFETCH_PER_SYNC = 20  # edited activities fetched again per sync (the rest next time)
# the whole activity list (to see renamed/re-typed/edited older activities): on every sync the
# user starts, else at most this often - it costs one request per 100 activities
FULL_LIST_EVERY_S = 24 * 3600
IMPORT_BATCH = 25  # export files analysed per worker call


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


def _stored(folder: Path, activity_id: int) -> Path | None:
    """The stored file of an activity: the original FIT, or GPX after an edit in Garmin."""
    for suffix in (".fit", ".gpx"):
        if (path := folder / f"{activity_id}{suffix}").exists():
            return path
    return None


def _changed(now: float | None, before: float | None, abs_tol: float, rel_tol: float) -> bool:
    if now is None or before is None:
        return False
    return abs(now - before) > max(abs_tol, rel_tol * before)


def _check_gpx(data: bytes) -> None:
    """Garmin's GPX must hold a track with points, else the stored file stays as it is."""
    from app.ingest.gpx import parse_gpx
    from app.ingest.models import ParsedTrack

    try:
        items = parse_gpx(data)
    except Exception as e:  # any parser failure: keep what we have
        raise GarminError(tr("Garmin hat keine lesbare GPX-Datei geliefert.")) from e
    if not any(isinstance(i, ParsedTrack) and len(i.lat) >= 2 for i in items):
        raise GarminError(tr("Garmin liefert für diese Aktivität keine Strecke."))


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
            raise GarminError(tr("Die Anmeldung ist abgelaufen – bitte erneut starten."))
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
        self._set_state(user_id, state="idle", message=tr("Verbindung getrennt."))

    # ------------------------------------------------------------ sync

    def request_sync(self, user_id: int, full: bool = True) -> None:
        """A sync the user asked for (button, new connection): reads the whole activity list,
        so changes made in Garmin Connect to older activities arrive, too."""
        background_tasks.create(self.sync(user_id, full=full), name=f"garmin-sync-{user_id}")

    async def sync(self, user_id: int, full: bool = False) -> None:
        lock = self._locks.setdefault(user_id, asyncio.Lock())
        if lock.locked():
            return  # a sync is running; it picks up everything new anyway
        async with lock:
            with jobs.track("garmin", tr("Garmin-Sync"), user_id) as job:
                await self._sync_guarded(user_id, full)
                s = self.status(user_id)
                job.ok, job.message = s.state not in ("error", "auth_error"), s.message

    async def _sync_guarded(self, user_id: int, full: bool = False) -> None:
        """Every failure ends up in garmin_state, never as an exception."""
        try:
            await self._sync(user_id, full)
        except GarminAuthError as e:
            self._set_state(user_id, state="auth_error", message=str(e))
        except GarminRateLimited as e:
            self._set_state(user_id, state="error", message=str(e))
        except (GarminError, secrets.SecretError) as e:
            self._set_state(user_id, state="error", message=str(e))
        except Exception:
            log.exception("Garmin sync for user %s failed", user_id)
            self._set_state(user_id, state="error", message=tr("Sync fehlgeschlagen (siehe Log)."))

    async def _sync(self, user_id: int, full: bool = False) -> None:
        user = get_user(self.db, user_id)
        tokens = secrets.load(self.db, user_id, "garmin")
        if user is None or tokens is None:
            return
        self._set_state(user_id, state="running", message=tr("Verbinde …"), done=0, total=0)
        client: GarminClient = await run.io_bound(self.backend.from_tokens, tokens)
        status = self.status(user_id)

        # 1. list: all pages on the first sync, when asked for and once a day (renamed or
        # edited older activities); otherwise until a page brings nothing new
        full = full or not status.initial_done or self._full_list_due(user_id)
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
            self._set_state(user_id, message=tr("Lese Aktivitätenliste ({0}) …", len(listed)))
            page = await run.io_bound(client.list_activities, start, PAGE_SIZE)
            listed.extend(page)
            fresh = [a for a in page if a.id not in known]
            if len(page) < PAGE_SIZE or (not full and not fresh):
                break
            start += PAGE_SIZE
        self._save_metadata(user_id, listed)
        if full:
            self._set_state(user_id, full_list_at=time.time())

        # 2. download what is missing, oldest first (a broken-off initial sync resumes cleanly)
        folder = garmin_dir(self.settings, user.username)
        folder.mkdir(parents=True, exist_ok=True)
        todo = sorted(
            (a for a in listed if a.id not in known and _stored(folder, a.id) is None),
            key=lambda a: a.start_time or 0,
        )
        # activities that came in with the data export: rename, do not download again
        adopted = await run.io_bound(
            self._adopt_imported, user_id, folder, todo, known | {a.id for a in listed}
        )
        for aid in adopted:
            self._mark(user_id, aid, downloaded=True, error=None)
        todo = [a for a in todo if a.id not in adopted]
        errors = 0
        self._set_state(
            user_id,
            total=len(todo),
            done=0,
            message=tr(
                "Lade {0} Aktivitäten …",
                len(todo),
            ),
        )
        for i, activity in enumerate(todo, 1):
            try:
                raw = await run.io_bound(client.download_original, activity.id)
                data = extract_fit(raw)
                await run.io_bound(_atomic_write, folder / f"{activity.id}.fit", data)
                self._mark(user_id, activity.id, downloaded=True, error=None, fetched=activity)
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
            if a.id not in known and _stored(folder, a.id) is not None:
                self._mark(user_id, a.id, downloaded=True, error=None)

        # 2b. activities edited in Garmin Connect since we fetched them (e.g. trimmed)
        edited = await run.io_bound(self._edited, user_id, listed)
        updated = 0
        for activity in edited[:REFETCH_PER_SYNC]:
            self._set_state(
                user_id,
                message=tr(
                    "Aktualisiere „{0}“ …",
                    activity.name or activity.id,
                ),
            )
            try:
                await self._refetch(user_id, client, folder, activity)
                updated += 1
            except (GarminAuthError, GarminRateLimited):
                raise
            except GarminError as e:
                log.info("Garmin activity %s not refetched: %s", activity.id, e)
                self._set_fetched(user_id, activity)  # do not try again until it changes again
            await asyncio.sleep(self.settings.garmin_download_delay_s)

        # 3. index (the map first), health values for the dashboard, refreshed tokens back
        await self.library.scan(user_id)
        # renamed/re-typed in Garmin Connect: no new file, only the listing knows
        retitled = await self._apply_titles(user_id)
        await self._fill_from_fit(user_id, folder)
        wellness_note = await self._sync_wellness(user_id, client)
        gear_note = await self._sync_gear(user_id, client, force=full)
        secrets.store(self.db, user_id, "garmin", await run.io_bound(client.dump_tokens))
        message = tr("{0} neue Aktivitäten", len(todo) - errors) if todo else tr("Alles aktuell")
        if updated:
            message += tr(", {0} in Garmin bearbeitete aktualisiert", updated)
        if retitled:
            message += tr(", {0} Titel/Typen aus Garmin übernommen", retitled)
        if errors:
            message += tr(", {0} nicht ladbar (z. B. ohne GPS-Datei)", errors)
        if wellness_note:
            message += f" · {wellness_note}"
        if gear_note:
            message += f" · {gear_note}"
        self._set_state(
            user_id, state="idle", message=message, initial_done=1,
            last_sync_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        )  # fmt: skip

    async def _sync_wellness(self, user_id: int, client: GarminClient) -> str | None:
        """Health values for the dashboard (``garmin_wellness``): the recent days, then a bit
        more history, within a request budget shared round robin by the sources. A source that
        fails is skipped until the next sync; nothing here fails the activity sync
        except an expired login. Returns a note for the status message, if any."""
        self._set_state(user_id, message=tr("Lade Gesundheitswerte …"))
        today = datetime.now(local_tz()).date()
        with self.db.connect() as conn:
            first = gw.first_activity_day(conn, user_id, local_tz())
            queues = {
                key: gw.requests(kind, gw.fetched_range(conn, user_id, key), today,
                                 gw.history_start(key, today, first))
                for key, kind in gw.KINDS.items()
            }  # fmt: skip
        calls = 0
        while queues:
            for key in list(queues):
                span = next(queues[key], None) if calls < gw.CALLS_PER_SYNC else None
                if span is None:
                    queues.pop(key)
                    continue
                calls += 1
                try:
                    raw = await run.io_bound(client.wellness, key, *span)
                except GarminAuthError:
                    raise
                except GarminRateLimited:
                    return tr("Gesundheitswerte: Garmin bremst, Rest beim nächsten Sync")
                except GarminError as e:
                    log.info("Garmin wellness %s for user %s skipped: %s", key, user_id, e)
                    queues.pop(key)
                    continue
                kind = gw.KINDS[key]
                rows = kind.parse(raw)
                with self.db.transaction() as conn:
                    gw.store(conn, user_id, kind, *span, rows)
                await asyncio.sleep(self.settings.garmin_download_delay_s)
        return None

    async def _sync_gear(
        self, user_id: int, client: GarminClient, force: bool = False
    ) -> str | None:
        """Equipment and which activity used it (``garmin_gear``), once a day: the list, then the
        activities of each piece. Never fails the sync except for an expired login; a change
        reaches the map with the next revision."""
        with self.db.connect() as conn:
            if not force and not gg.due(conn, user_id):
                return None
        self._set_state(user_id, message=tr("Lade Ausrüstung …"))
        try:
            gear = gg.parse_gear(await run.io_bound(client.gear))
        except GarminAuthError:
            raise
        except GarminError as e:
            log.info("Garmin gear for user %s skipped: %s", user_id, e)
            return None
        now = time.time()
        with self.db.transaction() as conn:
            before = gg.catalogue(conn, user_id)
            todo = gg.store_gear(conn, user_id, gear, now)
            changed = gg.catalogue(conn, user_id) != before  # renamed, new, retired, gone
        for piece in todo:
            try:
                acts = gg.parse_activities(await run.io_bound(client.gear_activities, piece.uuid))
            except GarminAuthError:
                raise
            except GarminRateLimited:
                return tr("Ausrüstung: Garmin bremst, Rest beim nächsten Sync")
            except GarminError as e:
                log.info("Garmin gear %s skipped: %s", piece.uuid, e)
                continue
            with self.db.transaction() as conn:
                changed = gg.store_activities(conn, user_id, piece, acts, now) or changed
            await asyncio.sleep(self.settings.garmin_download_delay_s)
        if changed:  # the map's filter and the items' equipment: a new revision
            with self.db.transaction() as conn:
                rev = repo.bump_revision(conn, user_id)
                conn.execute(
                    "UPDATE items SET updated_rev = ? WHERE owner_id = ? AND (duplicate_of "
                    "IS NOT NULL OR file_id IN (SELECT id FROM files WHERE source = 'garmin'))",
                    (rev, user_id),
                )
        return None

    # ------------------------------------------------------------ export import

    def import_dir(self, username: str) -> Path:
        """Drop folder for big exports (Syncthing, SMB ...): ``/data/users/<u>/garmin-import``."""
        return self.settings.users_dir / username / "garmin-import"

    def request_import(self, user_id: int, sources: list[Path], cleanup: list[Path]) -> None:
        background_tasks.create(
            self.import_export(user_id, sources, cleanup), name=f"garmin-import-{user_id}"
        )

    async def import_export(
        self, user_id: int, sources: list[Path], cleanup: list[Path] | None = None
    ) -> ImportResult | None:
        """Import Garmin's data export (ZIPs, folders, FIT files) into the Garmin store.
        Waits for a running sync; works without a Garmin connection."""
        lock = self._locks.setdefault(user_id, asyncio.Lock())
        async with lock:
            with jobs.track("garmin-import", tr("Garmin-Export importieren"), user_id) as job:
                staging = self.settings.data_dir / "tmp" / f"garmin-import-{uuid.uuid4().hex}"
                try:
                    result = await self._import(user_id, sources, staging)
                except Exception as e:
                    log.exception("Garmin-Export-Import für %s fehlgeschlagen", user_id)
                    self._set_state(
                        user_id,
                        state="error",
                        message=tr(
                            "Import fehlgeschlagen: {0}",
                            e,
                        ),
                    )
                    job.ok, job.message = False, str(e)
                    return None
                finally:
                    for path in [staging, *(cleanup or [])]:
                        await run.io_bound(shutil.rmtree, path, ignore_errors=True)
                job.message = result.message
                return result

    async def _import(self, user_id: int, sources: list[Path], staging: Path) -> ImportResult:
        user = get_user(self.db, user_id)
        assert user is not None
        store = garmin_dir(self.settings, user.username)
        store.mkdir(parents=True, exist_ok=True)
        self._set_state(user_id, state="running", message=tr("Entpacke Garmin-Export …"),
                        done=0, total=0)  # fmt: skip
        fits, activities = await run.io_bound(gi.collect, sources, staging)
        result = ImportResult(activities=activities)
        # titles and types first: the map is indexed while importing (see request_scan below)
        self._save_export_metadata(user_id, activities, store)
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT f.garmin_activity_id, i.start_time FROM files f "
                "LEFT JOIN items i ON i.file_id = f.id "
                "WHERE f.owner_id = ? AND f.source = 'garmin'",
                (user_id,),
            ).fetchall()
        present_ids = {r[0] for r in rows if r[0] is not None}
        present_ids |= {int(p.stem) for p in store.glob("*.fit") if p.stem.isdigit()}
        present = gi._Starts([(r[1], r[0]) for r in rows if r[1] is not None])
        summary = gi._Starts([(a.start_time, a.id) for a in activities if a.start_time])
        summary_ids = {a.id for a in activities}
        total = len(fits)
        loop = asyncio.get_running_loop()
        for start in range(0, total, IMPORT_BATCH):
            batch = fits[start : start + IMPORT_BATCH]
            analysed = await loop.run_in_executor(
                self.library.pool, gi.analyze_batch, [str(p) for p in batch]
            )

            def place_batch(batch=batch, analysed=analysed) -> None:
                for path, info in zip(batch, analysed, strict=True):
                    if "error" in info:
                        result.failed += 1
                    elif info.get("skip"):
                        result.no_gps += 1
                    elif gi.place(path, info["start"], store, summary, summary_ids, present,
                                  present_ids):  # fmt: skip
                        result.imported += 1
                    else:
                        result.known += 1

            await run.io_bound(place_batch)
            done = min(total, start + IMPORT_BATCH)
            self._set_state(user_id, message=tr("Importiere Garmin-Export … {0}/{1}", done, total),
                            done=done, total=total)  # fmt: skip
            if result.imported and (start // IMPORT_BATCH) % 10 == 9:
                self.library.request_scan(user_id)  # the map fills while importing
        self._save_export_metadata(user_id, activities, store)  # imported ids: downloaded
        await self.library.scan(user_id)
        await self._apply_titles(user_id)  # also for activities indexed before
        self._set_state(user_id, state="idle", message=result.message, done=0, total=0)
        return result

    def _save_export_metadata(
        self, user_id: int, activities: list[gi.ExportActivity], store: Path
    ) -> None:
        """Garmin's titles and types from the export; ids whose file is there count as
        downloaded (the sync does not fetch them again)."""
        with self.db.connect() as conn:
            conn.executemany(
                "INSERT INTO garmin_activities (user_id, activity_id, name, type_key, start_time, "
                "downloaded) VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (user_id, activity_id) DO "
                "UPDATE SET name = COALESCE(excluded.name, name), "
                "type_key = COALESCE(excluded.type_key, type_key), "
                "start_time = COALESCE(excluded.start_time, start_time), "
                "downloaded = MAX(downloaded, excluded.downloaded)",
                [(user_id, a.id, a.name, a.type_key, a.start_time,
                  int((store / f"{a.id}.fit").exists())) for a in activities],
            )  # fmt: skip

    def _adopt_imported(
        self, user_id: int, folder: Path, todo: list[Activity], garmin_ids: set[int]
    ) -> set[int]:
        """Imported files not named by a Garmin activity id (``import-…`` or a number from the
        export that is no activity id): rename to the activity starting at the same time
        instead of downloading it again."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT f.rel_path, i.start_time FROM files f JOIN items i ON i.file_id = f.id "
                "WHERE f.owner_id = ? AND f.source = 'garmin' AND i.start_time IS NOT NULL",
                (user_id,),
            ).fetchall()
        ids = {str(i) for i in garmin_ids}
        loose = gi._Starts([(r[1], i) for i, r in enumerate(rows) if Path(r[0]).stem not in ids])
        adopted: set[int] = set()
        for a in todo:
            hit = loose.near(a.start_time) if a.start_time else None
            if hit is None:
                continue
            src, dest = folder / rows[hit[1]][0], folder / f"{a.id}.fit"
            if src.exists() and not dest.exists():
                src.rename(dest)
                adopted.add(a.id)
                loose.items.remove(hit)
                loose.keys.remove(hit[0])
        return adopted

    def _save_metadata(self, user_id: int, activities: list[Activity]) -> None:
        """Titles, types and Garmin's summary of every listed activity (``garmin_summary``);
        the summary revision moves only when something changed."""
        cols = ("name", "type_key", "start_time", "duration_s", "distance_m", "summary",
                *gs.COLUMNS)  # fmt: skip
        values = []
        for a in activities:
            summary = json.dumps(a.raw, separators=(",", ":"), sort_keys=True) if a.raw else None
            parsed = gs.parse(a.raw) if a.raw else dict.fromkeys(gs.COLUMNS)
            values.append((user_id, a.id, a.name, a.type_key, a.start_time, a.duration_s,
                           a.distance_m, summary, *(parsed[c] for c in gs.COLUMNS)))  # fmt: skip
        # without a summary (an activity's details only): keep the one already there
        keep = {"summary", *gs.COLUMNS}
        sets = ", ".join(
            f"{c} = COALESCE(excluded.{c}, {c})" if c in keep else f"{c} = excluded.{c}"
            for c in cols
        )
        # a summary value the list leaves out (filled from the FIT) is no change
        changed_if = " OR ".join(
            f"(excluded.{c} IS NOT NULL AND {c} IS NOT excluded.{c})"
            if c in keep
            else f"{c} IS NOT excluded.{c}"
            for c in cols
        )
        with self.db.connect() as conn:
            before = conn.total_changes
            conn.executemany(
                f"INSERT INTO garmin_activities (user_id, activity_id, {', '.join(cols)}) "
                f"VALUES ({', '.join('?' for _ in range(len(cols) + 2))}) "
                f"ON CONFLICT (user_id, activity_id) DO UPDATE SET {sets} WHERE {changed_if}",
                values,
            )
            if conn.total_changes != before:
                conn.execute(
                    "INSERT INTO garmin_state (user_id, summary_rev) VALUES (?, 1) "
                    "ON CONFLICT (user_id) DO UPDATE SET summary_rev = summary_rev + 1",
                    (user_id,),
                )

    def _mark(
        self, user_id: int, activity_id: int, *, downloaded: bool, error: str | None,
        fetched: Activity | None = None,
    ) -> None:  # fmt: skip
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE garmin_activities SET downloaded = ?, error = ? "
                "WHERE user_id = ? AND activity_id = ?",
                (int(downloaded), error, user_id, activity_id),
            )
        if fetched is not None:
            self._set_fetched(user_id, fetched)

    def _set_fetched(self, user_id: int, activity: Activity) -> None:
        """Remember Garmin's summary as of our download: a later change means an edit."""
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE garmin_activities SET fetched_duration_s = ?, fetched_distance_m = ? "
                "WHERE user_id = ? AND activity_id = ?",
                (activity.duration_s, activity.distance_m, user_id, activity.id),
            )

    # ------------------------------------------------------------ edited activities

    def _edited(self, user_id: int, listed: list[Activity]) -> list[Activity]:
        """Listed activities that were edited in Garmin Connect after we fetched them.

        With a remembered summary: Garmin's elapsed time or distance changed. Without one
        (fetched before this was tracked, or from the data export): our file runs clearly
        longer than Garmin says - trimming only ever shortens. Unchanged ones get their
        summary remembered as the baseline."""
        with self.db.connect() as conn:
            state = {
                r["activity_id"]: r
                for r in conn.execute(
                    "SELECT activity_id, fetched_duration_s, fetched_distance_m "
                    "FROM garmin_activities WHERE user_id = ? AND downloaded = 1",
                    (user_id,),
                )
            }
            local = {
                r[0]: r[1]
                for r in conn.execute(
                    "SELECT f.garmin_activity_id, MAX(i.duration_s) FROM files f "
                    "JOIN items i ON i.file_id = f.id WHERE f.owner_id = ? "
                    "AND f.source = 'garmin' AND f.garmin_activity_id IS NOT NULL "
                    "GROUP BY f.garmin_activity_id",
                    (user_id,),
                )
            }
        edited: list[Activity] = []
        baseline: list[Activity] = []
        for a in listed:
            row = state.get(a.id)
            if row is None or (a.duration_s is None and a.distance_m is None):
                continue
            if row["fetched_duration_s"] is not None or row["fetched_distance_m"] is not None:
                if _changed(a.duration_s, row["fetched_duration_s"], 30, 0.02) or _changed(
                    a.distance_m, row["fetched_distance_m"], 50, 0.02
                ):
                    edited.append(a)
            elif (
                a.duration_s is not None
                and (ours := local.get(a.id)) is not None
                and ours - a.duration_s > max(600.0, 0.1 * a.duration_s)
            ):
                edited.append(a)
            else:
                baseline.append(a)
        for a in baseline:
            self._set_fetched(user_id, a)
        return edited

    async def _refetch(
        self, user_id: int, client: GarminClient, folder: Path, activity: Activity
    ) -> None:
        """Replace the stored activity with Garmin's current version (GPX, incl. edits). The
        index row is renamed along, so the item keeps its id (notes, styles, groups)."""
        raw = await run.io_bound(client.download_gpx, activity.id)
        await run.io_bound(_check_gpx, raw)
        async with self.library.exclusive(user_id):
            await run.io_bound(self._swap, user_id, folder, activity.id, raw)
        self._set_fetched(user_id, activity)

    def _swap(self, user_id: int, folder: Path, activity_id: int, gpx: bytes) -> None:
        old = _stored(folder, activity_id)
        _atomic_write(folder / f"{activity_id}.gpx", gpx)
        with self.db.transaction() as conn:
            if old is not None and old.suffix == ".fit":
                conn.execute(
                    "UPDATE OR IGNORE files SET rel_path = ?, format = 'gpx', sha256 = NULL, "
                    "status = 'pending' WHERE owner_id = ? AND source = 'garmin' AND rel_path = ?",
                    (f"{activity_id}.gpx", user_id, old.name),
                )
            else:
                conn.execute(
                    "UPDATE files SET sha256 = NULL, status = 'pending' WHERE owner_id = ? "
                    "AND source = 'garmin' AND rel_path = ?",
                    (user_id, f"{activity_id}.gpx"),
                )
        if old is not None and old.suffix == ".fit":
            old.replace(old.with_name(old.name + ".orig"))  # the original stays, unindexed

    async def refetch_activity(self, user_id: int, activity_id: int) -> str:
        """Fetch one activity again as Garmin shows it now (button in the Garmin panel)."""
        if self.status(user_id).state == "running":
            return tr("Der Garmin-Sync läuft gerade – bitte danach erneut versuchen.")
        user = get_user(self.db, user_id)
        tokens = secrets.load(self.db, user_id, "garmin")
        if user is None or tokens is None:
            return tr("Nicht mit Garmin verbunden.")
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT name, type_key, start_time, duration_s, distance_m "
                "FROM garmin_activities WHERE user_id = ? AND activity_id = ?",
                (user_id, activity_id),
            ).fetchone()
        activity = Activity(activity_id, *(tuple(row) if row else (None, None, None, None, None)))
        error = ""
        try:
            client: GarminClient = await run.io_bound(self.backend.from_tokens, tokens)
            # title and type as they are now (e.g. corrected in Garmin Connect afterwards)
            current = await run.io_bound(client.get_activity, activity_id)
            if current is not None and current.id == activity_id:
                self._save_metadata(user_id, [current])
                activity = current
            try:
                await self._refetch(user_id, client, garmin_dir(self.settings, user.username),
                                    activity)  # fmt: skip
            except (GarminAuthError, GarminRateLimited):
                raise
            except GarminError as e:
                error = str(e)  # no new track - title and type are updated all the same
            secrets.store(self.db, user_id, "garmin", await run.io_bound(client.dump_tokens))
        except GarminError as e:
            return str(e)
        await self.library.scan(user_id)
        await self._apply_titles(user_id)
        return error

    def _full_list_due(self, user_id: int) -> bool:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT full_list_at FROM garmin_state WHERE user_id = ?", (user_id,)
            ).fetchone()
        return not row or row[0] is None or time.time() - row[0] > FULL_LIST_EVERY_S

    async def _fill_from_fit(self, user_id: int, folder: Path, limit: int = 300) -> int:
        """Values Garmin's list lacks (e.g. before it was stored, indoor activities) from the
        activities' own FIT files, read in the worker pool. Returns how many were read."""
        with self.db.connect() as conn:
            ids = gs.fit_candidates(conn, user_id, limit)
        loop = asyncio.get_running_loop()
        done = 0
        for aid in ids:
            path = gs.fit_file(folder, aid)
            if path is None:
                continue  # no file (yet): perhaps with the next sync
            values = await loop.run_in_executor(self.library.pool, fit_summary, str(path))
            with self.db.connect() as conn:
                gs.apply_fit(conn, user_id, aid, values)
            done += 1
        return done

    async def _apply_titles(self, user_id: int) -> int:
        """Titles/types from ``garmin_activities`` onto the indexed items - also when the file
        itself did not change (renamed or re-typed in Garmin Connect). Returns how many
        items changed."""
        with self.db.transaction() as conn:
            rev = repo.get_revision(conn) + 1  # the revision only moves on real changes
            changed = refresh_garmin_titles(conn, user_id, rev)
            if changed:
                repo.bump_revision(conn, user_id)
        if changed:
            self.library.changed.emit(user_id, rev)
        return changed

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
