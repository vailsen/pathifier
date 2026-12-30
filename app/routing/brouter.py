"""HTTP client for a BRouter server (``btools.server.RouteServer``), docs/ROUTING.md §4.2.

Verified against BRouter 1.7.10 (R0 spike):
- ``GET /brouter?lonlats=lon,lat|lon,lat&profile=<id>&alternativeidx=0&format=geojson``
  answers a FeatureCollection with one LineString ``[lon, lat, ele]`` and properties
  ``track-length``, ``filtered ascend``, ``plain-ascend``, ``total-time``, ``cost``, ``creator``
  (``BRouter-1.7.10``) and ``messages``: a table whose first row is the header
  ``Longitude, Latitude, Elevation, Distance, CostPerKm, …, WayTags, NodeTags, Time, Energy``;
  each row ends a stretch with the same way tags (lon/lat in 1e-6 degrees, WayTags as
  ``key=value`` words).
- A point outside the loaded map data: 400 ``datafile E30_N45.rd5 not found``.
- An unknown profile: 500 with an empty body.
- Points far from any way are *not* refused, BRouter snaps them to the nearest way (even
  kilometres away) - the caller compares the requested points with the route's ends (``snap_m``).
- New or replaced rd5 files are used at once, no restart needed.
- ``POST /brouter/profile`` (body = profile text) answers ``{"profileid": "custom_…"}``; such
  profiles live in the server's ``customprofiles`` folder and get cleaned up after a while.
"""

import asyncio
import math
import re
import time
from dataclasses import dataclass, field

import httpx

from app.i18n import dec, tr

TIMEOUT = httpx.Timeout(60.0, connect=5.0)
_transport: httpx.AsyncBaseTransport | None = None  # tests plug in tests/brouter_fake.py

_DATAFILE_RE = re.compile(r"datafile (\S+?)\.rd5 not found")
_VERSION_RE = re.compile(r"BRouter[- ]?([\d.]+)")
EARTH_R = 6371008.8


class RouteError(RuntimeError):
    """A route that BRouter could not compute.

    ``kind``: ``unmapped`` (a point outside the loaded map data; ``index`` = which point),
    ``no_route`` (no way between the points), ``profile`` (BRouter does not know the profile),
    ``unavailable`` (server not reachable, timeout, unexpected answer)."""

    def __init__(self, kind: str, message: str, index: int | None = None) -> None:
        super().__init__(message)
        self.kind = kind
        self.index = index


@dataclass(frozen=True)
class Section:
    """One row of BRouter's ``messages``: the stretch that *ends* at (lon, lat)."""

    lon: float
    lat: float
    dist_m: float
    tags: dict[str, str]


@dataclass
class Route:
    coords: list[tuple[float, float, float | None]]
    length_m: float
    ascent_m: float  # BRouter's "filtered ascend" (we recompute with our own stats later)
    time_s: float
    cost: float
    sections: list[Section] = field(default_factory=list)
    snap_m: tuple[float, float] = (0.0, 0.0)  # requested start/end -> route start/end
    version: str | None = None


def tile_name(lon: float, lat: float) -> str:
    """BRouter's rd5 tile containing the point: 5° grid, named by its south-west corner."""
    x = math.floor(lon / 5) * 5
    y = math.floor(lat / 5) * 5
    return f"{'W' if x < 0 else 'E'}{abs(x)}_{'S' if y < 0 else 'N'}{abs(y)}"


def distance_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    lon1, lat1, lon2, lat2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = (math.sin((lat2 - lat1) / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2)  # fmt: skip
    return 2 * EARTH_R * math.asin(min(1.0, math.sqrt(h)))


def _num(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _tags(text: str) -> dict[str, str]:
    out = {}
    for word in (text or "").split():
        key, sep, value = word.partition("=")
        if sep:
            out[key] = value
    return out


def parse_route(data: dict, points: list[tuple[float, float]]) -> Route:
    try:
        feature = data["features"][0]
        props = feature["properties"]
        raw = feature["geometry"]["coordinates"]
    except (KeyError, IndexError, TypeError) as e:
        raise RouteError("unavailable", tr("Unerwartete Antwort von BRouter ({0})", e)) from e
    coords = [(float(c[0]), float(c[1]), float(c[2]) if len(c) > 2 else None) for c in raw]
    if not coords:
        raise RouteError("no_route", tr("BRouter lieferte eine leere Route."))
    sections: list[Section] = []
    messages = props.get("messages") or []
    if messages:
        header = messages[0]
        col = {name: i for i, name in enumerate(header)}
        need = ("Longitude", "Latitude", "Distance", "WayTags")
        if all(n in col for n in need):
            for row in messages[1:]:
                sections.append(Section(
                    _num(row[col["Longitude"]]) / 1e6, _num(row[col["Latitude"]]) / 1e6,
                    _num(row[col["Distance"]]), _tags(row[col["WayTags"]]),
                ))  # fmt: skip
    version = None
    if m := _VERSION_RE.search(str(props.get("creator", ""))):
        version = m.group(1)
    snap = (
        distance_m(points[0], coords[0][:2]) if points else 0.0,
        distance_m(points[-1], coords[-1][:2]) if points else 0.0,
    )
    return Route(
        coords=coords,
        length_m=_num(props.get("track-length")),
        ascent_m=_num(props.get("filtered ascend")),
        time_s=_num(props.get("total-time")),
        cost=_num(props.get("cost")),
        sections=sections,
        snap_m=snap,
        version=version,
    )


def _error(status: int, body: str, points: list[tuple[float, float]]) -> RouteError:
    text = body.strip()
    if m := _DATAFILE_RE.search(text):
        missing = m.group(1)
        index = next((i for i, p in enumerate(points) if tile_name(*p) == missing), None)
        return RouteError("unmapped", tr("Außerhalb der geladenen Regionen ({0})", missing), index)
    low = text.lower()
    if "not mapped" in low:
        index = 0 if low.startswith("from") else len(points) - 1 if low.startswith("to") else None
        return RouteError("unmapped", tr("Kein Weg in der Nähe"), index)
    if status >= 500 and not text:
        return RouteError("profile", tr("BRouter kennt das Profil nicht."))
    if any(k in low for k in ("no track found", "island", "not reachable", "no route")):
        return RouteError("no_route", tr("Kein Weg zwischen den Punkten gefunden."))
    return RouteError("unavailable", f"BRouter: {text[:200] or f'HTTP {status}'}")


class BRouterClient:
    """One BRouter server. ``concurrency`` caps parallel requests (≈ the server's threads),
    so the round-trip generator cannot flood it."""

    def __init__(
        self,
        base_url: str,
        *,
        concurrency: int = 4,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: httpx.Timeout = TIMEOUT,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._sem = asyncio.Semaphore(max(1, concurrency))
        self._http = httpx.AsyncClient(timeout=timeout, transport=transport or _transport)

    async def close(self) -> None:
        await self._http.aclose()

    async def route(
        self,
        points: list[tuple[float, float]],
        profile: str,
        *,
        nogos: list[tuple[float, float, float]] | None = None,
        params: dict[str, str] | None = None,
    ) -> Route:
        """Route through ``points`` [(lon, lat), …]; ``nogos`` = [(lon, lat, radius_m)]."""
        if len(points) < 2:
            raise ValueError("at least two points")
        query = {
            "lonlats": "|".join(f"{lon:.6f},{lat:.6f}" for lon, lat in points),
            "profile": profile,
            "alternativeidx": "0",
            "format": "geojson",
        }
        if nogos:
            query["nogos"] = "|".join(f"{lon:.6f},{lat:.6f},{r:.0f}" for lon, lat, r in nogos)
        query.update(params or {})
        async with self._sem:
            try:
                resp = await self._http.get(f"{self.base_url}/brouter", params=query)
            except httpx.HTTPError as e:
                raise RouteError("unavailable", tr("BRouter nicht erreichbar ({0})", e)) from e
        if resp.status_code != 200:
            raise _error(resp.status_code, resp.text, points)
        try:
            data = resp.json()
        except ValueError as e:
            raise RouteError("unavailable", tr("BRouter lieferte kein GeoJSON.")) from e
        return parse_route(data, points)

    async def upload_profile(self, text: str) -> str:
        """Upload a profile as a custom profile; returns its profile id."""
        async with self._sem:
            try:
                resp = await self._http.post(
                    f"{self.base_url}/brouter/profile", content=text.encode()
                )
            except httpx.HTTPError as e:
                raise RouteError("unavailable", tr("BRouter nicht erreichbar ({0})", e)) from e
        try:
            data = resp.json()
        except ValueError:
            data = {}
        # a profile that does not compile still gets an id - with "error" next to it
        if resp.status_code != 200 or "profileid" not in data or data.get("error"):
            raise RouteError(
                "profile",
                tr(
                    "Profil abgelehnt: {0}",
                    data.get("error") or resp.text[:200],
                ),
            )
        return str(data["profileid"])


@dataclass(frozen=True)
class Health:
    ok: bool
    message: str
    ms: float | None = None
    version: str | None = None
    checked_at: float = 0.0


async def check(client: BRouterClient, tile: str | None, profile: str = "trekking") -> Health:
    """Test route between two points near the middle of a loaded tile (§4.3)."""
    now = time.time()
    if tile is None:
        lon, lat = 11.40, 47.26  # anything; without tiles BRouter answers "datafile … not found"
    else:
        lon, lat = tile_center(tile)
    t0 = time.perf_counter()
    try:
        route = await client.route([(lon - 0.01, lat - 0.01), (lon + 0.01, lat + 0.01)], profile)
    except RouteError as e:
        ms = (time.perf_counter() - t0) * 1000
        if e.kind in ("unmapped", "no_route"):
            # the server answers, it just has no (usable) data there
            return Health(True, tr("Erreichbar, aber: {0}", e), ms, None, now)
        return Health(False, str(e), None, None, now)
    ms = (time.perf_counter() - t0) * 1000
    return Health(True, dec(tr("Testroute {0:.1f} km", route.length_m / 1000)), ms,
                  route.version, now)  # fmt: skip


def tile_center(name: str) -> tuple[float, float]:
    m = re.fullmatch(r"([EW])(\d+)_([NS])(\d+)", name)
    if not m:
        raise ValueError(f"no rd5 tile name: {name!r}")
    x = int(m.group(2)) * (-1 if m.group(1) == "W" else 1)
    y = int(m.group(4)) * (-1 if m.group(3) == "S" else 1)
    return x + 2.5, y + 2.5
