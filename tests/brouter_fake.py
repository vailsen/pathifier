"""Fake BRouter server and fake brouter.de for tests (``httpx.MockTransport``).

FakeBRouter produces plausible routes: a slightly zig-zagging line between the points
(≈ 1.3 x the straight distance), elevation from a synthetic terrain function, way tags by
location. Conventions for error cases:
- a point with lon >= 100: outside the loaded data (400 ``datafile … not found``)
- a point with lat <= -80: no route (400 ``no track found``)
- an unknown profile, or a non-numeric ``profile:<var>`` value: 500 with an empty body
  (as BRouter 1.7.10: "ParseException … For input string: \"false\"")
"""

import json
import math
from itertools import pairwise
from urllib.parse import parse_qs

import httpx

from app.routing.brouter import distance_m, tile_name

STOCK_PROFILES = {"trekking", "hiking-mountain", "fastbike-lowtraffic", "mtb", "gravel",
                  "shortest", "fastbike"}  # fmt: skip
STEP_M = 50.0
ZIGZAG = 0.42  # perpendicular offset per step, as a fraction of the step (~1.3x length)


def terrain(lon: float, lat: float) -> float:
    return round(500 + 300 * math.sin(lon * 20) * math.cos(lat * 17), 1)


def way_tags(lon: float, lat: float) -> str:
    cell = int(math.floor(lon * 100) + math.floor(lat * 100))
    return ("highway=track tracktype=grade2 surface=gravel" if cell % 2
            else "highway=residential surface=asphalt")  # fmt: skip


def line(a: tuple[float, float], b: tuple[float, float]) -> list[tuple[float, float]]:
    d = distance_m(a, b)
    n = max(2, int(d / STEP_M))
    dx, dy = b[0] - a[0], b[1] - a[1]
    out = []
    for i in range(n + 1):
        t = i / n
        off = 0.0 if i in (0, n) else (ZIGZAG / n) * (1 if i % 2 else -1)
        out.append((a[0] + dx * t - dy * off, a[1] + dy * t + dx * off))
    return out


class FakeBRouter:
    def __init__(self, profiles: set[str] | None = None) -> None:
        self.requests: list[dict] = []
        self.profiles = set(profiles or STOCK_PROFILES)
        self.uploaded: dict[str, str] = {}
        self.down = False
        self.refuse_uploads = False

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("connection refused", request=request)
        if request.method == "POST" and request.url.path == "/brouter/profile":
            if self.refuse_uploads:
                return httpx.Response(500, text="profile upload failed")
            pid = f"custom_{len(self.uploaded) + 1}"
            self.uploaded[pid] = request.content.decode()
            if "andd " in self.uploaded[pid]:  # like BRouter: an id *and* the parse error
                error = "Profile error: ParseException at line 3: unknown expression: andd"
                return httpx.Response(200, json={"profileid": pid, "error": error})
            self.profiles.add(pid)
            return httpx.Response(200, json={"profileid": pid})
        if request.url.path != "/brouter":
            return httpx.Response(404, text="not found")
        q = {k: v[0] for k, v in parse_qs(request.url.query.decode()).items()}
        self.requests.append(q)
        points = [tuple(map(float, p.split(","))) for p in q.get("lonlats", "").split("|") if p]
        for lon, lat in points:
            if lon >= 100:
                return httpx.Response(400, text=f"datafile {tile_name(lon, lat)}.rd5 not found\n")
        if q.get("profile") not in self.profiles:
            return httpx.Response(500, content=b"")
        for k, v in q.items():
            if k.startswith("profile:"):
                try:
                    float(v)
                except ValueError:
                    return httpx.Response(500, content=b"")
        if any(lat <= -80 for _, lat in points):
            return httpx.Response(400, text="no track found at pass=0\n")
        return httpx.Response(200, json=self.route(points, q["profile"]))

    def route(self, points: list[tuple[float, float]], profile: str) -> dict:
        coords: list[tuple[float, float]] = []
        for a, b in pairwise(points):
            seg = line(a, b)
            coords.extend(seg if not coords else seg[1:])
        # snap like BRouter: the route starts slightly off the requested point
        length = sum(distance_m(p, q) for p, q in pairwise(coords))
        eles = [terrain(*c) for c in coords]
        ascent = sum(max(0.0, b - a) for a, b in pairwise(eles))
        messages = [["Longitude", "Latitude", "Elevation", "Distance", "CostPerKm", "ElevCost",
                     "TurnCost", "NodeCost", "InitialCost", "WayTags", "NodeTags", "Time",
                     "Energy"]]  # fmt: skip
        run, last_tags = 0.0, None
        for i in range(1, len(coords)):
            run += distance_m(coords[i - 1], coords[i])
            tags = way_tags(*coords[i])
            end = i == len(coords) - 1
            nxt = way_tags(*coords[i + 1]) if not end else None
            if end or nxt != tags:
                lon, lat = coords[i]
                messages.append([str(round(lon * 1e6)), str(round(lat * 1e6)), str(int(eles[i])),
                                 str(round(run)), "1000", "0", "0", "0", "0", tags, "", "0",
                                 "0"])  # fmt: skip
                run, last_tags = 0.0, tags
        del last_tags
        return {
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature",
                "properties": {
                    "creator": "BRouter-1.7.10", "name": f"brouter_{profile}_0",
                    "track-length": str(round(length)), "filtered ascend": str(round(ascent)),
                    "plain-ascend": str(round(ascent)), "total-time": str(round(length / 4)),
                    "total-energy": "0", "cost": str(round(length * 1.2)),
                    "messages": messages,
                },
                "geometry": {"type": "LineString",
                             "coordinates": [[c[0], c[1], e] for c, e in zip(coords, eles,
                                                                             strict=True)]},
            }],
        }  # fmt: skip


LAST_MODIFIED = "Sun, 15 Nov 2026 01:03:01 GMT"


class FakeSegments:
    """brouter.de: an index listing and small fake rd5 files."""

    def __init__(self, tiles: dict[str, int] | None = None) -> None:
        self.tiles = dict(tiles or {"E5_N45": 2000, "E10_N45": 1500, "E10_N50": 1200})
        self.last_modified = LAST_MODIFIED
        self.downloads: list[str] = []
        self.fail: set[str] = set()

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def body(self, name: str) -> bytes:
        return (name.encode() + b"-" + self.last_modified.encode() + b"\n").ljust(
            self.tiles[name], b"."
        )

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.rstrip("/")
        if path.endswith("/segments4"):
            lines = [f'<a href="{n}.rd5">{n}.rd5</a>        15-Nov-2026 01:03     {s}'
                     for n, s in sorted(self.tiles.items())]  # fmt: skip
            return httpx.Response(200, text="<html><pre>" + "\n".join(lines) + "</pre></html>")
        name = path.rsplit("/", 1)[-1].removesuffix(".rd5")
        if name not in self.tiles:
            return httpx.Response(404)
        headers = {"last-modified": self.last_modified, "content-length": str(self.tiles[name])}
        if request.method == "HEAD":
            return httpx.Response(200, headers=headers)
        if name in self.fail:
            return httpx.Response(503)
        self.downloads.append(name)
        return httpx.Response(200, headers=headers, content=self.body(name))


def json_body(request: httpx.Request) -> dict:
    return json.loads(request.content)
