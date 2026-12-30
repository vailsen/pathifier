"""Place search (geocoding) on OpenStreetMap data.

- **Photon** (default, ``PATHIFIER_PHOTON_URL``, public: photon.komoot.io): made for search as
  you type; results biased towards the current map centre.
- **Nominatim** (backup, ``PATHIFIER_NOMINATIM_URL``, public: nominatim.openstreetmap.org):
  the official OSM search. Its usage policy forbids autocomplete on the public server and
  allows at most one request per second, so it only runs on an explicit search (Enter), is
  throttled server-wide and identifies itself with a User-Agent.

Requests go through the server: users' IP addresses stay here, results are cached, and a
failing provider falls back to the other one on an explicit search.
"""

import asyncio
import logging
import time
from collections import OrderedDict
from dataclasses import asdict, dataclass
from functools import lru_cache

import httpx

from app.config import Settings, get_settings
from app.i18n import current, tr

log = logging.getLogger(__name__)

PROVIDERS = {"photon": "Photon (komoot)", "nominatim": "OpenStreetMap Nominatim"}
LIMIT = 8
CACHE_SIZE = 1000
CACHE_TTL_S = 24 * 3600
NOMINATIM_INTERVAL_S = 1.0
TIMEOUT = httpx.Timeout(8.0, connect=5.0)


_transport: httpx.AsyncBaseTransport | None = None  # tests plug in fake providers


class GeocodeError(RuntimeError):
    """Provider unreachable or answered unexpectedly."""


@dataclass(frozen=True)
class Place:
    name: str
    detail: str  # "Oberstdorf, Bayern, Deutschland"
    lon: float
    lat: float
    kind: str  # peak, city, hut, street, ... (for the icon)
    bbox: tuple[float, float, float, float] | None = None  # west, south, east, north

    def json(self) -> dict:
        return asdict(self)


def _join(*parts: object) -> str:
    seen: list[str] = []
    for p in parts:
        if isinstance(p, str) and p.strip() and p.strip() not in seen:
            seen.append(p.strip())
    return ", ".join(seen)


def parse_photon(data: dict) -> list[Place]:
    places = []
    for f in data.get("features") or []:
        try:
            lon, lat = (float(v) for v in f["geometry"]["coordinates"][:2])
        except (KeyError, TypeError, ValueError):
            continue
        p = f.get("properties") or {}
        street = _join(p.get("street"), p.get("housenumber")).replace(", ", " ")
        name = p.get("name") or street or p.get("city") or ""
        if not name:
            continue
        detail = _join(street if street != name else None, p.get("postcode"),
                       p.get("city") if p.get("city") != name else None,
                       p.get("state"), p.get("country"))  # fmt: skip
        ext = p.get("extent")
        bbox = None
        if isinstance(ext, list) and len(ext) == 4:
            w, n, e, s = (float(v) for v in ext)  # Photon: [minLon, maxLat, maxLon, minLat]
            bbox = (w, s, e, n)
        places.append(Place(name, detail, lon, lat, str(p.get("osm_value") or ""), bbox))
    return places


def parse_nominatim(data: list) -> list[Place]:
    places = []
    for r in data if isinstance(data, list) else []:
        try:
            lon, lat = float(r["lon"]), float(r["lat"])
        except (KeyError, TypeError, ValueError):
            continue
        display = str(r.get("display_name") or "")
        name = r.get("name") or display.split(",")[0]
        rest = [s.strip() for s in display.split(",")[1:]]
        bbox = None
        bb = r.get("boundingbox")
        if isinstance(bb, list) and len(bb) == 4:
            s, n, w, e = (float(v) for v in bb)  # Nominatim: [minLat, maxLat, minLon, maxLon]
            bbox = (w, s, e, n)
        # "Gipfel, Gemeinde, Landkreis, Bayern, 87561, Deutschland" -> 3 parts + country
        detail = ", ".join(rest[:3] + rest[-1:]) if len(rest) > 4 else ", ".join(rest)
        places.append(Place(str(name), detail, lon, lat, str(r.get("type") or ""), bbox))
    return places


class Geocoder:
    def __init__(
        self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self.settings = settings
        self._http = httpx.AsyncClient(
            timeout=TIMEOUT, transport=transport or _transport,
            headers={"User-Agent": settings.geocoder_user_agent},
        )  # fmt: skip
        self._cache: OrderedDict[tuple, tuple[float, list[Place]]] = OrderedDict()
        self._nominatim_lock = asyncio.Lock()
        self._nominatim_last = 0.0

    async def close(self) -> None:
        await self._http.aclose()

    async def _photon(self, q: str, bias: tuple[float, float] | None) -> list[Place]:
        params: dict[str, object] = {"q": q, "limit": LIMIT, "lang": current()}
        if bias:
            params["lon"], params["lat"] = bias
        data = await self._get(f"{self.settings.photon_url}/api", params)
        return parse_photon(data if isinstance(data, dict) else {})

    async def _nominatim(self, q: str, bias: tuple[float, float] | None) -> list[Place]:
        params: dict[str, object] = {
            "q": q, "format": "jsonv2", "limit": LIMIT, "accept-language": current(),
        }  # fmt: skip
        if bias:  # prefer (not restrict to) a box of roughly 2° around the map centre
            lon, lat = bias
            params["viewbox"] = f"{lon - 1:.3f},{lat + 1:.3f},{lon + 1:.3f},{lat - 1:.3f}"
        if self.settings.geocoder_contact:
            params["email"] = self.settings.geocoder_contact
        async with self._nominatim_lock:  # at most one request per second, server-wide
            wait = self._nominatim_last + NOMINATIM_INTERVAL_S - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            try:
                data = await self._get(f"{self.settings.nominatim_url}/search", params)
            finally:
                self._nominatim_last = time.monotonic()
        return parse_nominatim(data if isinstance(data, list) else [])

    async def _get(self, url: str, params: dict) -> object:
        try:
            r = await self._http.get(url, params=params)
        except httpx.HTTPError as e:
            raise GeocodeError(tr("nicht erreichbar ({0})", type(e).__name__)) from e
        if r.status_code != 200:
            raise GeocodeError(tr("Fehler {0}", r.status_code))
        try:
            return r.json()
        except ValueError as e:
            raise GeocodeError(tr("unerwartete Antwort")) from e

    async def search(
        self, q: str, provider: str, *, bias: tuple[float, float] | None = None, submit: bool
    ) -> tuple[str, list[Place]]:
        """(provider actually used, places). Nominatim only on ``submit``; an explicit search
        falls back to the other provider when the chosen one fails."""
        order = [provider] + [p for p in PROVIDERS if p != provider]
        if not submit:
            order = [p for p in order[:1] if p == "photon"]  # no autocomplete for Nominatim
        last: GeocodeError | None = None
        for name in order:
            try:
                return name, await self._cached(name, q, bias)
            except GeocodeError as e:
                log.warning("Ortssuche über %s fehlgeschlagen: %s", PROVIDERS[name], e)
                last = e
        if last is None:
            return provider, []
        raise last

    async def _cached(self, name: str, q: str, bias: tuple[float, float] | None) -> list[Place]:
        # the bias is rounded, so panning a little still hits the cache
        rb = (round(bias[0]), round(bias[1])) if bias else None
        key = (current(), name, " ".join(q.lower().split()), rb)
        hit = self._cache.get(key)
        if hit and time.time() - hit[0] < CACHE_TTL_S:
            self._cache.move_to_end(key)
            return hit[1]
        fetch = self._photon if name == "photon" else self._nominatim
        places = await fetch(q, bias)
        self._cache[key] = (time.time(), places)
        while len(self._cache) > CACHE_SIZE:
            self._cache.popitem(last=False)
        return places


@lru_cache(maxsize=1)
def get_geocoder() -> Geocoder:
    return Geocoder(get_settings())
