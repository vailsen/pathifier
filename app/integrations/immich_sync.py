"""Immich connection and photo index per user.

- Connect: server address + API key. The key is tested and then stored encrypted.
- Index: time, position and kind of every photo/video, so tours find their photos with a
  local query (and the photo layer needs no request to Immich). Incremental syncs ask for
  ``updatedAfter`` the last seen change; a daily full sync also drops permanently deleted ones.
- Photos belong to the *viewer*: a shared tour shows the viewer's own photos of that time.
- Every failure ends up in ``immich_state`` and never affects the rest of the app.
"""

import asyncio
import logging
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache

from nicegui import Event, background_tasks

from app.auth import secrets
from app.config import Settings, get_settings, local_tz
from app.db import Database, get_db
from app.i18n import tr
from app.integrations.immich import (
    Asset,
    ImmichAuthError,
    ImmichClient,
    ImmichError,
    normalize_url,
    parse_asset,
)
from app.jobs import jobs

log = logging.getLogger(__name__)

FULL_SYNC_EVERY_S = 24 * 3600
MARGIN_S = 10 * 60  # photos shortly before the start / after the end still belong to the tour
BATCH = 500


@dataclass
class ImmichStatus:
    connected: bool
    url: str | None = None  # what the server talks to (often a fast LAN address)
    link_url: str | None = None  # what the browser opens ("In Immich öffnen")
    public_url: str | None = None  # the user's own link address, if set
    account: str | None = None
    state: str = "idle"  # idle | running | error | auth_error
    message: str | None = None
    last_sync_at: str | None = None
    photos: int = 0
    located: int = 0
    videos: int = 0
    videos_located: int = 0


@dataclass(frozen=True)
class Photo:
    id: int  # local id (immich_assets.id)
    asset_id: str
    taken_at: float
    lat: float | None
    lon: float | None
    kind: str
    name: str | None


def photos_between(conn: sqlite3.Connection, user_id: int, start: float, end: float) -> list[Photo]:
    rows = conn.execute(
        "SELECT id, asset_id, taken_at, lat, lon, kind, name FROM immich_assets "
        "WHERE user_id = ? AND taken_at BETWEEN ? AND ? ORDER BY taken_at, id",
        (user_id, start - MARGIN_S, end + MARGIN_S),
    )
    return [Photo(*r) for r in rows]


def photos_of_day(conn: sqlite3.Connection, user_id: int, photo_id: int) -> tuple[list[Photo], int]:
    """(all of the viewer's photos taken on the same day as ``photo_id``, its index) - for the
    viewer opened from a map photo without a tour. Empty if it is not the viewer's photo."""
    row = conn.execute(
        "SELECT taken_at FROM immich_assets WHERE id = ? AND user_id = ?", (photo_id, user_id)
    ).fetchone()
    if row is None:
        return [], 0
    day = datetime.fromtimestamp(row[0], local_tz()).replace(hour=0, minute=0, second=0,
                                                             microsecond=0)  # fmt: skip
    start, end = day.timestamp(), (day + timedelta(days=1)).timestamp()  # 23/25 h on DST days
    rows = conn.execute(
        "SELECT id, asset_id, taken_at, lat, lon, kind, name FROM immich_assets "
        "WHERE user_id = ? AND taken_at >= ? AND taken_at < ? ORDER BY taken_at, id",
        (user_id, start, end),
    ).fetchall()
    photos = [Photo(*r) for r in rows]
    return photos, next((i for i, p in enumerate(photos) if p.id == photo_id), 0)


def photos_for_item(conn: sqlite3.Connection, user_id: int, item: sqlite3.Row) -> list[Photo]:
    """The viewer's photos taken during the tour (empty without start time)."""
    start = item["start_time"]
    if start is None or item["kind"] != "track" or item["is_recorded"] == 0:
        return []  # a planned route's times are made up
    end = item["end_time"] or start + (item["duration_s"] or 0)
    return photos_between(conn, user_id, start, end)


class ImmichService:
    def __init__(self, db: Database, settings: Settings, client: ImmichClient) -> None:
        self.db = db
        self.settings = settings
        self.client = client
        self.changed: Event[int] = Event()  # user_id: status or index changed
        self._locks: dict[int, asyncio.Lock] = {}
        self._tasks: list[asyncio.Task] = []

    # ------------------------------------------------------------ state

    def status(self, user_id: int) -> ImmichStatus:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM immich_state WHERE user_id = ?", (user_id,)
            ).fetchone()
            connected = conn.execute(
                "SELECT 1 FROM credentials WHERE user_id = ? AND service = 'immich'", (user_id,)
            ).fetchone()
            photos, located, videos, videos_located = conn.execute(
                "SELECT count(*), count(lat), count(*) FILTER (WHERE kind = 'video'), "
                "count(lat) FILTER (WHERE kind = 'video') FROM immich_assets WHERE user_id = ?",
                (user_id,),
            ).fetchone()
        if row is None or not connected:
            return ImmichStatus(connected=False, url=row["url"] if row else None)
        return ImmichStatus(
            connected=True, url=row["url"], link_url=self._link_url(row["url"], row["public_url"]),
            public_url=row["public_url"], account=row["account"], state=row["state"],
            message=row["message"], last_sync_at=row["last_sync_at"], photos=photos,
            located=located, videos=videos, videos_located=videos_located,
        )  # fmt: skip

    def _link_url(self, url: str, public_url: str | None) -> str:
        """The user's own link address, else PATHIFIER_IMMICH_PUBLIC_URL, else the server url."""
        return public_url or self.settings.immich_public_url or url

    def set_public_url(self, user_id: int, raw: str) -> str | None:
        """Store the address for browser links; empty resets to the default. ImmichError if
        malformed."""
        value = normalize_url(raw) if raw.strip() else None
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE immich_state SET public_url = ? WHERE user_id = ?", (value, user_id)
            )
        self.changed.emit(user_id)
        return value

    def is_connected(self, user_id: int) -> bool:
        with self.db.connect() as conn:
            return bool(conn.execute(
                "SELECT 1 FROM credentials WHERE user_id = ? AND service = 'immich'", (user_id,)
            ).fetchone())  # fmt: skip

    def revision(self, user_id: int) -> int:
        with self.db.connect() as conn:
            row = conn.execute("SELECT rev FROM immich_state WHERE user_id = ?", (user_id,))
            found = row.fetchone()
        return found[0] if found else 0

    def _set_state(self, user_id: int, **fields: object) -> None:
        sets = ", ".join(f"{k} = ?" for k in fields)
        with self.db.connect() as conn:
            conn.execute(
                f"UPDATE immich_state SET {sets} WHERE user_id = ?", (*fields.values(), user_id)
            )
        self.changed.emit(user_id)

    def credentials(self, user_id: int) -> tuple[str, str] | None:
        """(url, api key) or None if not connected. Raises SecretError if undecryptable."""
        key = secrets.load(self.db, user_id, "immich")
        if key is None:
            return None
        with self.db.connect() as conn:
            row = conn.execute("SELECT url FROM immich_state WHERE user_id = ?", (user_id,))
            found = row.fetchone()
        return (found[0], key) if found else None

    # ------------------------------------------------------------ connect

    async def test(self, url: str, key: str) -> tuple[str, str]:
        """(normalized url, account) or ImmichError."""
        url = normalize_url(url)
        if not key.strip():
            raise ImmichError(tr("Bitte einen API-Schlüssel angeben."))
        return url, await self.client.whoami(url, key.strip())

    async def connect(self, user_id: int, url: str, key: str) -> str:
        url, account = await self.test(url, key)
        secrets.store(self.db, user_id, "immich", key.strip())
        with self.db.connect() as conn:
            previous = conn.execute(
                "SELECT url FROM immich_state WHERE user_id = ?", (user_id,)
            ).fetchone()
            if previous is not None and previous[0] != url:  # another server: start over
                conn.execute("DELETE FROM immich_assets WHERE user_id = ?", (user_id,))
            conn.execute(
                "INSERT INTO immich_state (user_id, url, account, state, message) "
                "VALUES (?, ?, ?, 'idle', NULL) ON CONFLICT (user_id) DO UPDATE SET "
                "url = excluded.url, account = excluded.account, state = 'idle', message = NULL, "
                "cursor = CASE WHEN immich_state.url = excluded.url THEN immich_state.cursor END, "
                "last_full_at = NULL, rev = immich_state.rev + 1",
                (user_id, url, account),
            )
        self.changed.emit(user_id)
        self.request_sync(user_id)
        return account

    def disconnect(self, user_id: int) -> None:
        """Forget the key and the index (it is only a copy of Immich's metadata)."""
        secrets.delete(self.db, user_id, "immich")
        with self.db.connect() as conn:
            conn.execute("DELETE FROM immich_assets WHERE user_id = ?", (user_id,))
            conn.execute(
                "UPDATE immich_state SET account = NULL, state = 'idle', message = NULL, "
                "cursor = NULL, last_full_at = NULL, rev = rev + 1 WHERE user_id = ?",
                (user_id,),
            )
        self.changed.emit(user_id)

    # ------------------------------------------------------------ sync

    def request_sync(self, user_id: int, *, full: bool | None = None) -> None:
        background_tasks.create(self.sync(user_id, full=full), name=f"immich-sync-{user_id}")

    async def sync(self, user_id: int, *, full: bool | None = None, wait: bool = False) -> None:
        """One sync; while one runs already, nothing (``wait``: until that one is done)."""
        lock = self._locks.setdefault(user_id, asyncio.Lock())
        if lock.locked():
            if wait:
                async with lock:
                    pass
            return
        async with lock:
            label = tr("Immich-Abgleich") + (tr(" (voll)") if full else "")
            with jobs.track("immich", label, user_id) as job:
                await self._sync_guarded(user_id, full)
                s = self.status(user_id)
                job.ok, job.message = s.state not in ("error", "auth_error"), s.message

    async def _sync_guarded(self, user_id: int, full: bool | None) -> None:
        """Every failure ends up in immich_state, never as an exception."""
        try:
            await self._sync(user_id, full)
        except ImmichAuthError as e:
            self._set_state(user_id, state="auth_error", message=str(e))
        except (ImmichError, secrets.SecretError) as e:
            self._set_state(user_id, state="error", message=str(e))
        except Exception:
            log.exception("Immich sync for user %s failed", user_id)
            self._set_state(user_id, state="error", message=tr("Sync fehlgeschlagen (siehe Log)."))

    async def _sync(self, user_id: int, full: bool | None) -> None:
        creds = self.credentials(user_id)
        if creds is None:
            return
        url, key = creds
        with self.db.connect() as conn:
            cursor, last_full = conn.execute(
                "SELECT cursor, last_full_at FROM immich_state WHERE user_id = ?", (user_id,)
            ).fetchone()
        if full is None:
            stale = last_full is None or time.time() - last_full > FULL_SYNC_EVERY_S
            full = cursor is None or stale
        self._set_state(user_id, state="running", message=tr("Lese Fotos aus Immich …"))

        seen: set[str] = set()
        upserts: list[Asset] = []
        drops: list[str] = []
        newest = cursor
        changed = 0
        async for raw in self.client.assets(url, key, None if full else cursor):
            updated = raw.get("updatedAt")
            if isinstance(updated, str) and (newest is None or updated > newest):
                newest = updated  # ISO strings from one server compare chronologically
            asset = parse_asset(raw)
            if asset is None:
                if isinstance(raw.get("id"), str):
                    drops.append(raw["id"])
                continue
            seen.add(asset.asset_id)
            upserts.append(asset)
            if len(upserts) >= BATCH:
                changed += self._write(user_id, upserts, drops)
                upserts, drops = [], []
                self._set_state(user_id, message=tr("Lese Fotos aus Immich ({0}) …", len(seen)))
        changed += self._write(user_id, upserts, drops)
        with self.db.connect() as conn:
            if full:  # everything not listed any more was deleted in Immich
                known = conn.execute(
                    "SELECT asset_id FROM immich_assets WHERE user_id = ?", (user_id,)
                )
                gone = [r[0] for r in known if r[0] not in seen]
                conn.executemany(
                    "DELETE FROM immich_assets WHERE user_id = ? AND asset_id = ?",
                    [(user_id, a) for a in gone],
                )
                changed += len(gone)
            if changed:
                conn.execute("UPDATE immich_state SET rev = rev + 1 WHERE user_id = ?", (user_id,))
            total = conn.execute(
                "SELECT count(*) FROM immich_assets WHERE user_id = ?", (user_id,)
            ).fetchone()[0]
        fields: dict[str, object] = {
            "state": "idle", "cursor": newest,
            "message": tr("{0} Fotos und Videos im Index", total),
            "last_sync_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }  # fmt: skip
        if full:
            fields["last_full_at"] = time.time()
        self._set_state(user_id, **fields)

    def _write(self, user_id: int, upserts: list[Asset], drops: list[str]) -> int:
        """Returns the number of rows that actually changed."""
        with self.db.connect() as conn:
            before = conn.total_changes
            conn.executemany(
                "INSERT INTO immich_assets (user_id, asset_id, taken_at, lat, lon, kind, name) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (user_id, asset_id) DO UPDATE SET "
                "taken_at = excluded.taken_at, lat = excluded.lat, lon = excluded.lon, "
                "kind = excluded.kind, name = excluded.name WHERE "
                "(taken_at, lat, lon, kind, name) IS NOT "
                "(excluded.taken_at, excluded.lat, excluded.lon, excluded.kind, excluded.name)",
                [(user_id, a.asset_id, a.taken_at, a.lat, a.lon, a.kind, a.name) for a in upserts],
            )
            conn.executemany(
                "DELETE FROM immich_assets WHERE user_id = ? AND asset_id = ?",
                [(user_id, a) for a in drops],
            )
            return conn.total_changes - before

    # ------------------------------------------------------------ lifecycle

    async def _periodic(self) -> None:
        while True:
            await asyncio.sleep(self.settings.immich_sync_interval_s)
            with self.db.connect() as conn:
                ids = [r[0] for r in conn.execute(
                    "SELECT user_id FROM credentials WHERE service = 'immich'")]  # fmt: skip
            for user_id in ids:
                await self.sync(user_id)

    def start(self) -> None:
        if self.settings.immich_sync_interval_s > 0:
            self._tasks.append(background_tasks.create(self._periodic(), name="immich-periodic"))

    def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        self._tasks.clear()


@lru_cache(maxsize=1)
def get_immich_service() -> ImmichService:
    return ImmichService(get_db(), get_settings(), ImmichClient())
