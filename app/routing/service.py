"""RoutingService: the route planner's runtime settings (admin), BRouter health, map tiles.

The admin sets the BRouter address, picks map regions and unlocks the feature for everyone
(docs/ROUTING.md §3). Settings live in ``routing_config`` (one row), tile state in
``routing_segments``. Map tiles are downloaded one after another in the background
(``jobs.track``) and checked for updates weekly.
"""

import asyncio
import hashlib
import json
import logging
import time
from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache

from nicegui import background_tasks

from app.config import Settings, get_settings
from app.db import Database, get_db
from app.i18n import tr
from app.integrations.overpass import get_stops_client
from app.jobs import jobs
from app.routing import brouter, codec, profiles, segments
from app.routing.brouter import BRouterClient, Health, RouteError
from app.routing.segments import Remote, SegmentError, SegmentStore, is_newer, valid_name

log = logging.getLogger(__name__)

BROUTER_THREADS = 4  # matches BROUTER_THREADS in compose.yaml
MAX_LEGS = 60  # per request / per saved route
LEG_CACHE_SIZE = 5000
FAR_LIMIT_M = 250  # BRouter snapped a point further than this onto a way: "Kein Weg in der Nähe"
STAMP_TTL_S = 30

Point = tuple[float, float]


class RoutingConfigError(ValueError):
    pass


@dataclass(frozen=True)
class RoutingConfig:
    enabled: bool
    brouter_url: str | None
    tiles: tuple[str, ...]
    max_jobs: int
    updated_at: int | None


@dataclass(frozen=True)
class TileState:
    name: str
    selected: bool
    loaded: bool
    size: int | None  # local size if loaded, else brouter.de's
    loaded_at: int | None
    last_modified: str | None
    error: str | None
    progress: float | None  # 0..1 while downloading
    queued: bool


def _normalize_url(url: str | None) -> str | None:
    url = (url or "").strip().rstrip("/")
    if not url:
        return None
    if not url.startswith(("http://", "https://")):
        url = "http://" + url  # "brouter:17777" or a bare IP
    return url


class RoutingService:
    def __init__(self, db: Database, settings: Settings, store: SegmentStore | None = None):
        self.db = db
        self.settings = settings
        self.store = store or SegmentStore(
            settings.routing_segments_dir, settings.routing_segments_url
        )
        self.health: Health | None = None
        self.progress: dict[str, tuple[int, int | None]] = {}
        self.queue: list[str] = []
        self._sync_lock = asyncio.Lock()
        self._stops_lock = asyncio.Lock()
        self._custom_ids: dict[
            tuple[str, str], str
        ] = {}  # (server, bundled profile) -> its id there
        self._upload_lock = asyncio.Lock()
        self._client: BRouterClient | None = None
        self._stale: list[BRouterClient] = []
        self._leg_cache: OrderedDict[tuple, dict] = OrderedDict()
        self._stamp: tuple[float, str] = (0.0, "")
        self._tasks: list[asyncio.Task] = []

    # ------------------------------------------------------------------ config

    def config(self) -> RoutingConfig:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT enabled, brouter_url, tiles_json, max_jobs, updated_at "
                "FROM routing_config WHERE id = 1"
            ).fetchone()
        if row is None:  # the migration inserts it; be robust anyway
            return RoutingConfig(False, None, (), 2, None)
        try:
            tiles = tuple(t for t in json.loads(row["tiles_json"]) if valid_name(t))
        except (TypeError, ValueError):
            tiles = ()
        return RoutingConfig(bool(row["enabled"]), row["brouter_url"], tiles, row["max_jobs"],
                             row["updated_at"])  # fmt: skip

    def _update(self, **values) -> None:
        cols = ", ".join(f"{k} = ?" for k in values)
        with self.db.transaction() as conn:
            conn.execute(
                f"UPDATE routing_config SET {cols}, updated_at = ? WHERE id = 1",
                (*values.values(), int(time.time())),
            )

    def enabled(self) -> bool:
        """The feature gate (§3.3): unlocked by the admin *and* an address set."""
        cfg = self.config()
        return cfg.enabled and bool(cfg.brouter_url)

    def set_url(self, url: str | None) -> str | None:
        url = _normalize_url(url)
        self._update(brouter_url=url)
        if self._client is not None and (url is None or self._client.base_url != url):
            self._stale.append(self._client)  # closed with the service (may be mid-request)
            self._client = None
        self.health = None
        if url is None:
            self._update(enabled=0)
        return url

    def set_tiles(self, tiles: list[str] | tuple[str, ...]) -> tuple[str, ...]:
        clean = tuple(sorted({t for t in tiles if valid_name(t)}))
        self._update(tiles_json=json.dumps(list(clean)))
        return clean

    def can_enable(self) -> str | None:
        """Why the feature cannot be unlocked yet (None = it can)."""
        cfg = self.config()
        if not cfg.brouter_url:
            return tr("Erst die BRouter-Adresse eintragen.")
        if self.health is None or not self.health.ok:
            return tr("Erst die Verbindung erfolgreich prüfen.")
        if self.store.writable():
            if not self.store.local():
                return tr("Erst mindestens eine Region laden.")
        elif self.health.version is None:  # BRouter elsewhere: a test route must succeed
            return tr("BRouter antwortet, hat aber keine Kartendaten für die Testroute.")
        return None

    def set_enabled(self, on: bool) -> None:
        if on and (why := self.can_enable()):
            raise RoutingConfigError(why)
        self._update(enabled=int(on))
        log.info("Routenplaner %s", tr("freigeschaltet") if on else tr("abgeschaltet"))

    # ------------------------------------------------------------------ BRouter

    def client(self) -> BRouterClient:
        url = self.config().brouter_url
        if not url:
            raise RouteError("unavailable", tr("Keine BRouter-Adresse eingetragen."))
        if self._client is None or self._client.base_url != url:
            self._client = BRouterClient(url, concurrency=BROUTER_THREADS)
        return self._client

    async def check(self) -> Health:
        """Test route in the first loaded (or selected) tile; result kept for the UI."""
        cfg = self.config()
        if not cfg.brouter_url:
            self.health = Health(False, tr("Keine Adresse eingetragen."), checked_at=time.time())
            return self.health
        local = sorted(self.store.local())
        tile = (local or list(cfg.tiles) or [None])[0]
        self.health = await brouter.check(self.client(), tile)
        return self.health

    def status_line(self) -> tuple[str, str]:
        """(state, text) for the system page: off | ok | error."""
        cfg = self.config()
        if not cfg.enabled:
            return "off", tr("nicht freigeschaltet") if cfg.brouter_url else tr(
                "nicht eingerichtet"
            )
        if self.health is not None and not self.health.ok:
            return "error", self.health.message
        n = len(self.store.local())
        return "ok", tr("freigeschaltet · {0} {1}", n, tr("Region") if n == 1 else tr("Regionen"))

    # ------------------------------------------------------------------ legs

    def _data_stamp(self) -> str:
        """Changes when map data changes (part of the leg cache key)."""
        now = time.time()
        if now - self._stamp[0] > STAMP_TTL_S:
            local = self.store.local()
            raw = "|".join(f"{n}:{int(f.mtime)}" for n, f in sorted(local.items()))
            self._stamp = (now, hashlib.sha1(raw.encode()).hexdigest()[:12])
        return self._stamp[1]

    async def legs(
        self,
        profile: str,
        options: dict | None,
        legs: list[tuple[Point, Point, bool]],
        *,
        polylines: list[list[Point]] | None = None,
        weight: float | None = None,
    ) -> list[dict]:
        """Route each leg (a -> b; ``straight`` = beeline). Failed legs come back as
        ``{"ok": False, "error": kind, "message": …, "index": 0|1|None}``. Cached per leg."""
        if len(legs) > MAX_LEGS:
            raise RoutingConfigError(tr("Höchstens {0} Abschnitte.", MAX_LEGS))
        prof = profiles.get(profile)
        name, params, extra, stamp = self._leg_key_base(profile, options, polylines, weight)

        async def one(a: Point, b: Point, straight: bool) -> dict:
            if straight:
                return codec.straight_leg(a, b, prof.speed_kmh)
            key = (name, extra, stamp, *(round(v, 6) for v in (*a, *b)))
            if (hit := self._leg_cache.get(key)) is not None:
                self._leg_cache.move_to_end(key)
                return hit
            try:
                route = await self._route([a, b], name, params)
            except RouteError as e:
                return {"ok": False, "error": e.kind, "message": str(e), "index": e.index}
            leg = codec.leg_from_route(route, FAR_LIMIT_M)
            self._leg_cache[key] = leg
            while len(self._leg_cache) > LEG_CACHE_SIZE:
                self._leg_cache.popitem(last=False)
            return leg

        return list(await asyncio.gather(*(one(a, b, s) for a, b, s in legs)))

    def _leg_key_base(self, profile: str, options: dict | None,
                      polylines: list[list[Point]] | None = None,
                      weight: float | None = None) -> tuple[str, dict, str, str]:  # fmt: skip
        name, params = profiles.request_params(profile, options)
        if polylines:
            w = "" if weight is None else f",{weight:g}"
            params["polylines"] = "|".join(
                ",".join(f"{lon:.5f},{lat:.5f}" for lon, lat in line) + w for line in polylines
            )
        extra = hashlib.sha1(json.dumps(params, sort_keys=True).encode()).hexdigest()[:12]
        return name, params, extra, self._data_stamp()

    def seed_legs(self, profile: str, options: dict | None, points: list[Point],
                  legs: list[dict]) -> None:  # fmt: skip
        """A suggestion's legs into the leg cache, under the key the planner's own leg request
        (and saving, exporting) uses: adopting it shows exactly what was suggested."""
        name, _, extra, stamp = self._leg_key_base(profile, options)
        for a, b, leg in zip(points, points[1:], legs, strict=False):
            key = (name, extra, stamp, *(round(v, 6) for v in (*a, *b)))
            self._leg_cache[key] = leg
            self._leg_cache.move_to_end(key)
        while len(self._leg_cache) > LEG_CACHE_SIZE:
            self._leg_cache.popitem(last=False)

    def seed_leg_pairs(self, profile: str, options: dict | None,
                       pairs: list[tuple[Point, Point, dict]]) -> None:  # fmt: skip
        """Legs of a saved route back into the leg cache (``plans.restore_legs``)."""
        name, _, extra, stamp = self._leg_key_base(profile, options)
        for a, b, leg in pairs:
            key = (name, extra, stamp, *(round(v, 6) for v in (*a, *b)))
            self._leg_cache[key] = leg
            self._leg_cache.move_to_end(key)
        while len(self._leg_cache) > LEG_CACHE_SIZE:
            self._leg_cache.popitem(last=False)

    async def route_points(
        self, profile: str, options: dict | None, points: list[Point], **kw
    ) -> brouter.Route:
        """One BRouter request through all points (the generator's candidates)."""
        name, params = profiles.request_params(profile, options)
        params.update(kw.pop("params", {}) or {})
        return await self._route(points, name, params, **kw)

    async def _route(self, points: list[Point], name: str, params: dict, **kw) -> brouter.Route:
        """A BRouter request; profiles of our own (``profiles.CUSTOM``) go up as custom profiles
        first (once - again when BRouter has cleaned them up), and if that is impossible the
        stock profile they build on answers instead."""
        if name not in profiles.CUSTOM:
            return await self.client().route(points, name, params=params, **kw)
        for attempt in range(2):
            pid = await self._custom_id(name)
            if pid is None:
                break
            try:
                return await self.client().route(points, pid, params=params, **kw)
            except RouteError as e:
                if e.kind != "profile" or attempt:
                    raise
                self._custom_ids.pop((self.client().base_url, name), None)  # cleaned up: again
        return await self.client().route(points, profiles.CUSTOM[name], params=params, **kw)

    async def _custom_id(self, name: str) -> str | None:
        key = (self.client().base_url, name)  # another BRouter: upload there too
        if (pid := self._custom_ids.get(key)) is not None:
            return pid
        async with self._upload_lock:
            if (pid := self._custom_ids.get(key)) is not None:
                return pid
            try:
                pid = await self.client().upload_profile(profiles.custom_text(name))
            except (RouteError, OSError) as e:
                log.warning(
                    "Profil %s nicht hochgeladen (%s), nehme %s", name, e, profiles.CUSTOM[name]
                )
                return None
            self._custom_ids[key] = pid
            return pid

    # ------------------------------------------------------------------ tiles

    def tile_states(self, catalogue: dict[str, Remote] | None = None) -> list[TileState]:
        cfg = self.config()
        local = self.store.local()
        with self.db.connect() as conn:
            rows = {r["name"]: r for r in conn.execute("SELECT * FROM routing_segments")}
        names = sorted(set(cfg.tiles) | set(local) | set(self.progress) | set(self.queue))
        out = []
        for n in names:
            row = rows.get(n)
            done = self.progress.get(n)
            remote = (catalogue or {}).get(n)
            out.append(TileState(
                name=n,
                selected=n in cfg.tiles,
                loaded=n in local,
                size=local[n].size if n in local else (remote.size if remote else None),
                loaded_at=row["loaded_at"] if row
                else (int(local[n].mtime) if n in local else None),
                last_modified=row["last_modified"] if row else None,
                error=row["error"] if row else None,
                progress=(done[0] / done[1]) if done and done[1] else (0.0 if done else None),
                queued=n in self.queue,
            ))  # fmt: skip
        return out

    def remove_tile(self, name: str) -> None:
        """Deselect and delete a tile (the UI asks first)."""
        cfg = self.config()
        self.set_tiles([t for t in cfg.tiles if t != name])
        if self.store.writable():
            self.store.delete(name)
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM routing_segments WHERE name = ?", (name,))

    def _record(self, name: str, meta: Remote | None, error: str | None) -> None:
        with self.db.transaction() as conn:
            if meta is None:
                conn.execute(
                    "INSERT INTO routing_segments (name, error) VALUES (?, ?) "
                    "ON CONFLICT(name) DO UPDATE SET error = excluded.error",
                    (name, error),
                )
            else:
                conn.execute(
                    "INSERT OR REPLACE INTO routing_segments "
                    "(name, size, last_modified, etag, loaded_at, error) VALUES (?, ?, ?, ?, ?, ?)",
                    (name, meta.size, meta.stamp, meta.etag, int(time.time()), None),
                )

    async def sync_tiles(self, *, check_updates: bool = False) -> tuple[int, int]:
        """Download selected tiles that are missing (and, with ``check_updates``, newer ones).
        Returns (loaded, failed). One run at a time; a second call waits for the first."""
        async with self._sync_lock:
            if not self.store.writable():
                return 0, 0
            cfg = self.config()
            local = self.store.local()
            todo = [t for t in cfg.tiles if t not in local]
            if check_updates:
                with self.db.connect() as conn:
                    rows = {r["name"]: r for r in conn.execute("SELECT * FROM routing_segments")}
                for t in cfg.tiles:
                    if t not in local:
                        continue
                    try:
                        remote = await self.store.head(t)
                    except SegmentError as e:
                        log.info("Update check %s: %s", t, e)
                        continue
                    row = rows.get(t)
                    if row is None or is_newer(remote, row["last_modified"], row["etag"]):
                        todo.append(t)
            if not todo:
                return 0, 0
            self.queue = list(todo)
            loaded = failed = 0
            label = tr("Kartendaten aktualisieren") if check_updates else tr("Kartendaten laden")
            with jobs.track("routing", label) as job:
                for name in todo:
                    self.queue.remove(name)
                    self.progress[name] = (0, None)

                    def step(done: int, total: int | None, name=name, k=loaded + failed) -> None:
                        self.progress[name] = (done, total)
                        pct = f" {done * 100 // total} %" if total else ""
                        job.message = f"{name}{pct} ({k + 1}/{len(todo)})"

                    try:
                        meta = await self.store.download(name, step)
                    except SegmentError as e:
                        log.warning("Kartendaten %s: %s", name, e)
                        self._record(name, None, str(e))
                        failed += 1
                    else:
                        self._record(name, meta, None)
                        loaded += 1
                    finally:
                        self.progress.pop(name, None)
                job.message = tr("{0} geladen", loaded) + (
                    tr(", {0} fehlgeschlagen", failed) if failed else ""
                )
                job.ok = failed == 0
            self.queue = []
            return loaded, failed

    def request_sync(self, *, check_updates: bool = False) -> None:
        async def run() -> None:
            await self.sync_tiles(check_updates=check_updates)
            await self.prefetch_stops()  # places to stop for the (new) areas

        background_tasks.create(run(), name="routing-sync")

    def syncing(self) -> bool:
        return self._sync_lock.locked()

    # ------------------------------------------------------------------ lifecycle

    async def prefetch_stops(self) -> tuple[int, int]:
        """Places to stop for the routing areas, ahead of time (overpass.StopsClient.prefetch):
        the planner and the map layer answer there from the cache. Only what is missing or old
        is loaded, so running it after every data check renews it about monthly."""
        client = get_stops_client()
        names = self.config().tiles
        if not client.enabled or not names or self._stops_lock.locked():
            return 0, 0
        loaded = failed = 0
        async with self._stops_lock:
            with jobs.track("overpass", tr("Einkehr für die Routing-Gebiete laden")) as job:
                for name in names:
                    if (area := segments.bounds_of(name)) is None:
                        continue
                    a, b = await client.prefetch(area, job)
                    loaded, failed = loaded + a, failed + b
                failures = tr(", {0} fehlgeschlagen", failed) if failed else ""
                job.message = tr("{0} Bereiche geladen{1}", loaded, failures)
                job.ok = failed == 0
        return loaded, failed

    async def _periodic(self) -> None:
        await asyncio.sleep(300)
        while True:
            try:
                if self.config().tiles:
                    await self.sync_tiles(check_updates=True)
                    await self.prefetch_stops()
                if self.config().brouter_url:
                    await self.check()
            except Exception:
                log.exception("Routing check failed")
            await asyncio.sleep(self.settings.routing_check_interval_s)

    def start(self) -> None:
        if self.settings.routing_check_interval_s > 0:
            self._tasks.append(background_tasks.create(self._periodic(), name="routing-periodic"))

    def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        self._tasks.clear()

    async def close(self) -> None:
        for c in [*self._stale, *([self._client] if self._client else [])]:
            await c.close()
        self._stale.clear()
        self._client = None


@lru_cache(maxsize=1)
def get_routing_service() -> RoutingService:
    return RoutingService(get_db(), get_settings())
