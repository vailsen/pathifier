"""Places to stop for a bite on a planned tour ("Einkehr") from OpenStreetMap via Overpass.

Inns, restaurants, cafés, beer gardens, pubs and huts in the area a suggestion can reach.
Besen-/Straußwirtschaften are mostly mapped as restaurants (or bars) - recognised by name.
Only the map area of a search leaves the server (no user, no route); requests are throttled
server-wide and identify themselves (``geocoder_user_agent``). The cache is per tile (``TILE``
degrees) on disk and kept: an area asks Overpass once for the bounding box of the tiles it has
never seen; tiles older than ``FRESH_S`` are answered from the cache right away and refreshed in
the background (the data changes slowly, waiting for Overpass takes long).
``PATHIFIER_OVERPASS_URL`` empty switches it off. Tests plug in a fake via ``_transport``.
"""

import asyncio
import json
import logging
import math
import re
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import httpx

from app.config import Settings, get_settings
from app.i18n import tr
from app.jobs import jobs

log = logging.getLogger(__name__)

TILE = 0.05  # degrees: cache tiles (~5 x 4 km); areas snap outwards to them
MAX_SPAN_DEG = 0.8  # larger areas are refused (Overpass load; tours up to ~100 km)
FRESH_S = 30 * 24 * 3600  # older tiles: served, then refreshed in the background
INTERVAL_S = 1.0  # at most one request per second, server-wide
CHUNK_DEG = 0.5  # prefetching the routing areas: one request per chunk ...
CHUNK_PAUSE_S = 5.0  # ... and a pause after each (Overpass is a shared service)
TIMEOUT = httpx.Timeout(45.0, connect=8.0)

_transport: httpx.AsyncBaseTransport | None = None  # tests plug in a fake Overpass

KIND_LABELS = {"inn": "Gasthaus", "besen": "Besen", "hut": "Hütte", "beergarden": "Biergarten",
               "cafe": "Café", "pub": "Kneipe"}  # fmt: skip
_BESEN = re.compile(r"besen|strau(ß|ss)wirtschaft|hecken(wirtschaft|gäu)|rädle", re.I)


class StopsError(RuntimeError):
    """Overpass unreachable, refused or answered unexpectedly."""


class AreaTooLarge(ValueError):
    pass


@dataclass(frozen=True)
class Stop:
    lon: float
    lat: float
    name: str
    kind: str  # KIND_LABELS key
    hours: str | None  # OSM opening_hours, as mapped
    website: str | None = None  # http(s) only

    def compact(self) -> list:
        return [round(self.lon, 5), round(self.lat, 5), self.name, self.kind, self.hours,
                self.website]  # fmt: skip


def _website(tags: dict) -> str | None:
    """The place's website, only as an http(s) link (OSM text goes into an href)."""
    raw = (tags.get("website") or tags.get("contact:website") or "").split(";")[0].strip()
    if not raw or len(raw) > 200 or any(c.isspace() for c in raw):
        return None
    if raw.lower().startswith("www."):
        raw = "https://" + raw
    return raw if re.match(r"^https?://[^/\s]+", raw, re.I) else None


def query(bbox: tuple[float, float, float, float]) -> str:
    w, s, e, n = bbox
    area = f"({s:.4f},{w:.4f},{n:.4f},{e:.4f})"
    return (
        "[out:json][timeout:40];("
        f'nw["amenity"~"^(restaurant|cafe|biergarten|pub)$"]{area};'
        f'nw["amenity"="bar"]["name"~"[Bb]esen|[Ss]trau"]{area};'
        f'nw["tourism"="alpine_hut"]{area};'
        ");out center tags qt;"
    )


def kind_of(tags: dict) -> str | None:
    name = tags.get("name") or ""
    amenity, tourism = tags.get("amenity"), tags.get("tourism")
    if _BESEN.search(name):
        return "besen"
    if tourism == "alpine_hut" or re.search(r"hütte|huette", name, re.I):
        return "hut"
    return {"restaurant": "inn", "biergarten": "beergarden", "cafe": "cafe", "pub": "pub"}.get(
        amenity or ""
    )


def parse(data: dict) -> list[Stop]:
    out, seen = [], set()
    for el in data.get("elements") or []:
        tags = el.get("tags") or {}
        kind = kind_of(tags)
        if kind is None:
            continue
        pos = el.get("center") or el
        try:
            lon, lat = float(pos["lon"]), float(pos["lat"])
        except (KeyError, TypeError, ValueError):
            continue
        key = (round(lon, 4), round(lat, 4), tags.get("name"))
        if key in seen:  # a node and its building, mapped twice
            continue
        seen.add(key)
        hours = tags.get("opening_hours")
        out.append(Stop(lon, lat, tags.get("name") or "", kind, hours[:120] if hours else None,
                        _website(tags)))  # fmt: skip
    return out


Tile = tuple[int, int]


def tiles(bbox: tuple[float, float, float, float]) -> list[Tile]:
    """The cache tiles covering ``bbox`` (refuses invalid and too large areas)."""
    w, s, e, n = bbox
    if not (-180 <= w < e <= 180 and -90 <= s < n <= 90):
        raise ValueError(tr("Ungültiger Kartenausschnitt"))
    x0, y0 = math.floor(w / TILE + 1e-9), math.floor(s / TILE + 1e-9)
    x1, y1 = math.ceil(e / TILE - 1e-9), math.ceil(n / TILE - 1e-9)
    if (x1 - x0) * TILE > MAX_SPAN_DEG + 1e-9 or (y1 - y0) * TILE > MAX_SPAN_DEG + 1e-9:
        raise AreaTooLarge(tr("Gebiet zu groß für die Einkehrsuche (Touren bis etwa 100 km)."))
    return [(x, y) for x in range(x0, x1) for y in range(y0, y1)]


def tile_of(lon: float, lat: float) -> Tile:
    return math.floor(lon / TILE + 1e-9), math.floor(lat / TILE + 1e-9)


def _box(keys: list[Tile]) -> tuple[float, float, float, float]:
    xs, ys = [k[0] for k in keys], [k[1] for k in keys]
    return (round(min(xs) * TILE, 4), round(min(ys) * TILE, 4),
            round((max(xs) + 1) * TILE, 4), round((max(ys) + 1) * TILE, 4))  # fmt: skip


class StopsClient:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None,
                 cache_dir: Path | None = None) -> None:  # fmt: skip
        self.settings = settings
        self._http = httpx.AsyncClient(
            timeout=TIMEOUT, transport=transport or _transport,
            headers={"User-Agent": settings.geocoder_user_agent},
        )  # fmt: skip
        self.cache_dir = cache_dir or settings.cache_dir / "overpass"
        self._lock = asyncio.Lock()
        self._last = 0.0
        self._refreshing: set[Tile] = set()
        self._tasks: set[asyncio.Task] = set()

    @property
    def enabled(self) -> bool:
        return bool(self.settings.overpass_url)

    async def close(self) -> None:
        await self._http.aclose()

    def _cache_file(self, key: Tile) -> Path:
        return self.cache_dir / f"{key[0]}_{key[1]}.json"

    def _cached(self, key: Tile) -> tuple[list[Stop], bool] | None:
        """(places, fresh) of a tile seen before, None if never."""
        file = self._cache_file(key)
        try:
            age = time.time() - file.stat().st_mtime
            return [Stop(*row) for row in json.loads(file.read_text())], age < FRESH_S
        except (OSError, ValueError, TypeError):
            return None

    def _store(self, key: Tile, stops: list[Stop]) -> None:
        file = self._cache_file(key)
        try:
            file.parent.mkdir(parents=True, exist_ok=True)
            tmp = file.with_suffix(".part")
            tmp.write_text(json.dumps([list(s.__dict__.values()) for s in stops]))
            tmp.replace(file)
        except OSError as e:
            log.warning("Einkehr-Cache nicht schreibbar: %s", e)

    async def _fetch(self, keys: list[Tile]) -> dict[Tile, list[Stop]]:
        """One Overpass request for the box around ``keys``; stores each of them."""
        async with self._lock:  # one at a time, at most one per second
            wait = self._last + INTERVAL_S - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            try:
                url = str(self.settings.overpass_url)
                res = await self._http.post(url, data={"data": query(_box(keys))})
            except httpx.HTTPError as e:
                raise StopsError(tr("Overpass nicht erreichbar: {0}", e)) from e
            finally:
                self._last = time.monotonic()
        if res.status_code != 200:
            raise StopsError(tr("Overpass antwortet mit {0}", res.status_code))
        try:
            fresh = parse(res.json())
        except ValueError as e:
            raise StopsError(tr("Overpass-Antwort nicht lesbar")) from e
        per: dict[Tile, list[Stop]] = {k: [] for k in keys}
        for st in fresh:
            if (key := tile_of(st.lon, st.lat)) in per:
                per[key].append(st)
        for key, rows in per.items():
            self._store(key, rows)
        return per

    async def _refresh(self, keys: list[Tile]) -> None:
        with jobs.track("overpass", tr("Einkehr aktualisieren ({0} Kacheln)", len(keys))) as job:
            try:
                await self._fetch(keys)
            except StopsError as e:  # stays as it was, next time again
                job.ok, job.message = False, str(e)
            finally:
                self._refreshing.difference_update(keys)

    async def prefetch(self, area: tuple[float, float, float, float], job=None) -> tuple[int, int]:
        """Fill the tile cache for a whole area (the routing areas: the planner then never waits
        for Overpass there) in chunks, skipping chunks whose tiles are all fresh - run again
        later, it only renews what got old (FRESH_S). Returns (loaded, failed) chunks."""
        if not self.enabled:
            return 0, 0
        w, s, e, n = area
        chunks = []
        lat = s
        while lat < n - 1e-9:
            lon = w
            while lon < e - 1e-9:
                chunks.append((lon, lat, min(e, lon + CHUNK_DEG), min(n, lat + CHUNK_DEG)))
                lon += CHUNK_DEG
            lat += CHUNK_DEG
        loaded = failed = 0
        for k, box in enumerate(chunks):
            keys = tiles(box)
            if all((hit := self._cached(key)) is not None and hit[1] for key in keys):
                continue
            if job is not None:
                job.message = f"{k + 1}/{len(chunks)}"
            try:
                await self._fetch(keys)
                loaded += 1
            except StopsError as err:  # the next run tries again
                log.info("Einkehr vorab laden %s: %s", box, err)
                failed += 1
            await asyncio.sleep(CHUNK_PAUSE_S)
        return loaded, failed

    async def stops(self, bbox: tuple[float, float, float, float]) -> list[Stop]:
        if not self.enabled:
            raise StopsError(tr("Einkehrsuche ist abgeschaltet."))
        keys = tiles(bbox)
        found: dict[Tile, list[Stop]] = {}
        stale: list[Tile] = []
        for key in keys:
            if (hit := self._cached(key)) is not None:
                found[key] = hit[0]
                if not hit[1]:
                    stale.append(key)
        missing = [k for k in keys if k not in found]
        if missing:
            found.update(await self._fetch(missing))
        stale = [k for k in stale if k not in self._refreshing]
        if stale:  # answered from the cache, refreshed for next time
            self._refreshing.update(stale)
            task = asyncio.create_task(self._refresh(stale), name="overpass-refresh")
            self._tasks.add(task)  # keep a reference until it is done
            task.add_done_callback(self._tasks.discard)
        return [st for key in keys for st in found[key]]


@lru_cache(maxsize=1)
def get_stops_client() -> StopsClient:
    return StopsClient(get_settings())
