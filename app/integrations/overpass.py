"""Places to stop for a bite on a planned tour ("Einkehr") from OpenStreetMap via Overpass.

Inns, restaurants, cafés, beer gardens, pubs and huts in the area a suggestion can reach.
Besen-/Straußwirtschaften are mostly mapped as restaurants (or bars) - recognised by name.
Only the map area of a search leaves the server (no user, no route); requests are throttled
server-wide, identify themselves (``geocoder_user_agent``) and are cached on disk per area
(snapped to ``GRID``) for ``CACHE_TTL_S`` - the data changes slowly. ``PATHIFIER_OVERPASS_URL``
empty switches it off. Tests plug in a fake via ``_transport``.
"""

import asyncio
import hashlib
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

log = logging.getLogger(__name__)

GRID = 0.02  # degrees: areas snap outwards to it (cache hits for nearby searches)
MAX_SPAN_DEG = 0.8  # larger areas are refused (Overpass load; tours up to ~100 km)
CACHE_TTL_S = 7 * 24 * 3600
INTERVAL_S = 1.0  # at most one request per second, server-wide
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

    def compact(self) -> list:
        return [round(self.lon, 5), round(self.lat, 5), self.name, self.kind, self.hours]


def query(bbox: tuple[float, float, float, float]) -> str:
    w, s, e, n = bbox
    area = f"({s:.4f},{w:.4f},{n:.4f},{e:.4f})"
    return (
        "[out:json][timeout:40];("
        f'nwr["amenity"~"^(restaurant|cafe|biergarten|pub)$"]{area};'
        f'nwr["amenity"="bar"]["name"~"[Bb]esen|[Ss]trau"]{area};'
        f'nwr["tourism"="alpine_hut"]{area};'
        ");out center tags;"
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
        out.append(Stop(lon, lat, tags.get("name") or "", kind, hours[:120] if hours else None))
    return out


def snap(bbox: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    w, s, e, n = bbox
    if not (-180 <= w < e <= 180 and -90 <= s < n <= 90):
        raise ValueError("Ungültiger Kartenausschnitt")
    out = (math.floor(w / GRID) * GRID, math.floor(s / GRID) * GRID,
           math.ceil(e / GRID) * GRID, math.ceil(n / GRID) * GRID)  # fmt: skip
    if out[2] - out[0] > MAX_SPAN_DEG or out[3] - out[1] > MAX_SPAN_DEG:
        raise AreaTooLarge("Gebiet zu groß für die Einkehrsuche (Touren bis etwa 100 km).")
    return tuple(round(v, 4) for v in out)  # type: ignore[return-value]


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

    @property
    def enabled(self) -> bool:
        return bool(self.settings.overpass_url)

    async def close(self) -> None:
        await self._http.aclose()

    def _cache_file(self, area: tuple) -> Path:
        key = hashlib.sha1(json.dumps(area).encode()).hexdigest()[:16]
        return self.cache_dir / f"{key}.json"

    async def stops(self, bbox: tuple[float, float, float, float]) -> list[Stop]:
        if not self.enabled:
            raise StopsError("Einkehrsuche ist abgeschaltet.")
        area = snap(bbox)
        file = self._cache_file(area)
        try:
            if time.time() - file.stat().st_mtime < CACHE_TTL_S:
                return [Stop(*row) for row in json.loads(file.read_text())]
        except (OSError, ValueError, TypeError):
            pass
        async with self._lock:  # one at a time, at most one per second
            wait = self._last + INTERVAL_S - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            try:
                url = str(self.settings.overpass_url)
                res = await self._http.post(url, data={"data": query(area)})
            except httpx.HTTPError as e:
                raise StopsError(f"Overpass nicht erreichbar: {e}") from e
            finally:
                self._last = time.monotonic()
        if res.status_code != 200:
            raise StopsError(f"Overpass antwortet mit {res.status_code}")
        try:
            stops = parse(res.json())
        except ValueError as e:
            raise StopsError("Overpass-Antwort nicht lesbar") from e
        try:
            file.parent.mkdir(parents=True, exist_ok=True)
            tmp = file.with_suffix(".part")
            tmp.write_text(json.dumps([list(s.__dict__.values()) for s in stops]))
            tmp.replace(file)
        except OSError as e:
            log.warning("Einkehr-Cache nicht schreibbar: %s", e)
        return stops


@lru_cache(maxsize=1)
def get_stops_client() -> StopsClient:
    return StopsClient(get_settings())
