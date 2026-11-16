"""Compact leg format for the browser (docs/ROUTING.md §5, rule 8) and way-tag classes.

Coordinates are quantized (1e-5 degrees, elevation 0.1 m) and delta-coded as integer arrays.
Sections are ``[start_idx, surface_class, way_class, flags]`` along the leg's points.
The decoder lives in ``app/static/js/pathifier_plangeo.js``; both sides are tested with the
same vectors (``tests/test_routing_codec.py``, ``tests/js/plan_test.mjs``).
"""

import math

import numpy as np

from app.ingest.stats import ascent_descent
from app.routing.brouter import Route, Section, distance_m

COORD_Q = 1e5
ELE_Q = 10

# surface classes (UI: Asphalt / fest / Schotter / Pfad / unbekannt)
S_UNKNOWN, S_PAVED, S_COMPACT, S_GRAVEL, S_NATURAL = range(5)
SURFACES = {
    "asphalt": S_PAVED, "paved": S_PAVED, "concrete": S_PAVED, "concrete:plates": S_PAVED,
    "concrete:lanes": S_PAVED, "chipseal": S_PAVED, "metal": S_PAVED, "wood": S_PAVED,
    "paving_stones": S_COMPACT, "sett": S_COMPACT, "cobblestone": S_COMPACT,
    "unhewn_cobblestone": S_COMPACT, "compacted": S_COMPACT, "fine_gravel": S_COMPACT,
    "grass_paver": S_COMPACT,
    "gravel": S_GRAVEL, "unpaved": S_GRAVEL, "pebblestone": S_GRAVEL,
    "ground": S_NATURAL, "dirt": S_NATURAL, "earth": S_NATURAL, "grass": S_NATURAL,
    "mud": S_NATURAL, "sand": S_NATURAL, "rock": S_NATURAL, "stone": S_NATURAL, "roots": S_NATURAL,
}  # fmt: skip
TRACKTYPES = {"grade1": S_COMPACT, "grade2": S_GRAVEL, "grade3": S_GRAVEL, "grade4": S_NATURAL,
              "grade5": S_NATURAL}  # fmt: skip

# way classes
W_OTHER, W_ROAD, W_MINOR, W_CYCLEWAY, W_TRACK, W_PATH = range(6)
ROADS = {"motorway", "trunk", "primary", "secondary", "tertiary", "motorway_link", "trunk_link",
         "primary_link", "secondary_link", "tertiary_link"}  # fmt: skip
MINOR = {"residential", "unclassified", "service", "living_street", "road", "pedestrian"}
PATHS = {"path", "footway", "bridleway", "steps", "via_ferrata"}

F_CYCLE_ROUTE = 1
F_HIKING_ROUTE = 2


def classify(tags: dict[str, str]) -> tuple[int, int, int]:
    """(surface_class, way_class, flags) for BRouter way tags."""
    hw = tags.get("highway", "")
    surface = SURFACES.get(tags.get("surface", ""))
    if surface is None:
        surface = TRACKTYPES.get(tags.get("tracktype", ""))
    if surface is None:
        surface = S_PAVED if hw in ROADS or hw in MINOR else S_UNKNOWN
    if hw in ROADS:
        way = W_ROAD
    elif hw in MINOR:
        way = W_MINOR
    elif hw == "cycleway" or (tags.get("bicycle") == "designated" and hw in PATHS):
        way = W_CYCLEWAY
    elif hw == "track":
        way = W_TRACK
    elif hw in PATHS:
        way = W_PATH
    else:
        way = W_OTHER
    flags = 0
    if any(k.startswith("route_bicycle_") or k in ("lcn", "rcn", "ncn", "icn") for k in tags):
        flags |= F_CYCLE_ROUTE
    if any(k.startswith("route_hiking_") for k in tags):
        flags |= F_HIKING_ROUTE
    return surface, way, flags


def section_starts(coords: list[tuple], sections: list[Section]) -> list[list[int]]:
    """Map BRouter's message rows (each *ends* at a point) to [start_idx, surf, way, flags]."""
    out: list[list[int]] = []
    start, j = 0, 0
    n = len(coords)
    for s in sections:
        key = (round(s.lon * 1e6), round(s.lat * 1e6))
        end = None
        for k in range(j, n):
            if (round(coords[k][0] * 1e6), round(coords[k][1] * 1e6)) == key:
                end = k
                break
        if end is None:
            continue
        cls = list(classify(s.tags))
        if (not out or out[-1][1:] != cls) and (start < n - 1 or not out):
            out.append([start, *cls])  # same classes as before: the section just goes on
        start, j = end, end
    if not out:
        out.append([0, S_UNKNOWN, W_OTHER, 0])
    return out


def delta(values: list[int]) -> list[int]:
    out, prev = [], 0
    for v in values:
        out.append(v - prev)
        prev = v
    return out


def undelta(values: list[int]) -> list[int]:
    out, acc = [], 0
    for v in values:
        acc += v
        out.append(acc)
    return out


def _q(v: float) -> int:
    """Round half up, like JavaScript's Math.round (Python's round() goes to even)."""
    return math.floor(v + 0.5)


def encode_coords(coords: list[tuple]) -> dict:
    lon = delta([_q(c[0] * COORD_Q) for c in coords])
    lat = delta([_q(c[1] * COORD_Q) for c in coords])
    eles = [c[2] if len(c) > 2 else None for c in coords]
    ele = None if any(e is None for e in eles) else delta([_q(e * ELE_Q) for e in eles])
    return {"lon": lon, "lat": lat, "ele": ele}


def decode_coords(enc: dict) -> list[tuple[float, float, float | None]]:
    lon = [v / COORD_Q for v in undelta(enc["lon"])]
    lat = [v / COORD_Q for v in undelta(enc["lat"])]
    ele = [v / ELE_Q for v in undelta(enc["ele"])] if enc.get("ele") is not None else None
    return [(lon[i], lat[i], ele[i] if ele else None) for i in range(len(lon))]


def path_length(coords: list[tuple]) -> float:
    return sum(distance_m(coords[i - 1][:2], coords[i][:2]) for i in range(1, len(coords)))


def climb(coords: list[tuple]) -> tuple[float, float]:
    """Ascent/descent with the same function as recorded tours (comparable numbers)."""
    eles = [c[2] for c in coords if len(c) > 2 and c[2] is not None]
    if len(eles) < 2:
        return 0.0, 0.0
    return ascent_descent(np.asarray(eles, dtype=float))


def leg_from_route(route: Route, far_limit_m: float) -> dict:
    """The JSON leg the browser gets (and the server keeps for saving)."""
    ascent, descent = climb(route.coords)
    far = [i for i, d in enumerate(route.snap_m) if d > far_limit_m]
    return {
        "ok": True,
        **encode_coords(route.coords),
        "dist_m": round(route.length_m or path_length(route.coords), 1),
        "ascent_m": round(ascent, 1),
        "descent_m": round(descent, 1),
        "time_s": round(route.time_s, 1),
        "cost": route.cost,
        "sections": section_starts(route.coords, route.sections),
        "far": far,
    }


def split_legs(coords: list[tuple], sections: list[Section], points: list[tuple[float, float]],
               time_s: float, cost: float, far_limit_m: float) -> list[dict]:  # fmt: skip
    """One routed line through ``points`` (start, via points, end) cut into the planner's legs
    (``points[k] -> points[k+1]``), in the format of ``leg_from_route``: a generator suggestion
    becomes exactly the route that is adopted, without routing it again."""
    n = len(coords)
    cut = [0]
    lo = 1
    for p in points[1:-1]:  # the line passes the via points in order: search onwards
        hi = n - 1
        k = min(range(lo, hi), key=lambda j: distance_m(coords[j][:2], p)) if lo < hi else hi
        cut.append(k)
        lo = min(k + 1, hi)
    cut.append(n - 1)
    secs = section_starts(coords, sections)
    total = path_length(coords) or 1.0
    legs = []
    for k in range(len(points) - 1):
        i0, i1 = cut[k], max(cut[k], cut[k + 1])
        part = coords[i0 : i1 + 1] if i1 > i0 else [coords[i0], coords[i0]]
        dist = path_length(part)
        ascent, descent = climb(part)
        active = [s for s in secs if s[0] <= i0][-1:] or [[0, S_UNKNOWN, W_OTHER, 0]]
        leg_secs = [[0, *active[0][1:]]] + [[s[0] - i0, *s[1:]] for s in secs if i0 < s[0] < i1]
        snaps = (distance_m(points[k], part[0][:2]), distance_m(points[k + 1], part[-1][:2]))
        legs.append({
            "ok": True, **encode_coords(part), "dist_m": round(dist, 1),
            "ascent_m": round(ascent, 1), "descent_m": round(descent, 1),
            "time_s": round(time_s * dist / total, 1), "cost": round(cost * dist / total),
            "sections": leg_secs, "far": [i for i, d in enumerate(snaps) if d > far_limit_m],
        })  # fmt: skip
    return legs


def straight_leg(a: tuple[float, float], b: tuple[float, float], speed_kmh: float) -> dict:
    """A leg without routing (off the map data, a ferry, a gap): the beeline."""
    d = distance_m(a, b)
    n = max(1, math.ceil(d / 500))  # points every 500 m so the line can be hit and profiled
    coords = [(a[0] + (b[0] - a[0]) * t / n, a[1] + (b[1] - a[1]) * t / n) for t in range(n + 1)]
    return {
        "ok": True, "straight": True, **encode_coords(coords), "dist_m": round(d, 1),
        "ascent_m": 0.0, "descent_m": 0.0, "time_s": round(d / (speed_kmh / 3.6), 1), "cost": 0,
        "sections": [[0, S_UNKNOWN, W_OTHER, 0]], "far": [],
    }  # fmt: skip
