"""Round-trip generator (docs/ROUTING.md §7): length, climbing, direction / via points,
new <-> known, explorer tiles. The router is injected (``route_fn(points) -> Route``), so the
search is tested against tests/brouter_fake.py.

1. Probe (direction "any" or a climbing target): 8 coarse loops, one per compass direction ->
   detour factor and metres of climbing per km per direction.
2. Candidates: 2-4 via points on an ellipse through the start (centre towards the direction,
   radius = length / (2π · detour factor)), varied in rotation, stretch and point count; fixed
   via points stay; "known" snaps via points onto frequently ridden cells, "tiles" puts missing
   explorer tiles in as via points.
3. Route each candidate (one request with all points), 4. score, 5. refine the best (radius
   scaled by target/actual, local jitter), 6. return 3-5 *different* alternatives.
"""

import asyncio
import math
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from app.i18n import dec, tr
from app.routing import codec, stops, tiles
from app.routing.brouter import Route, RouteError, distance_m
from app.routing.known import KnownGrid

Point = tuple[float, float]
RouteFn = Callable[[list[Point]], Awaitable[Route]]

BUDGET = 60  # BRouter requests per run
PARALLEL = 4
PROBE_DIRECTIONS = 8
ROUNDS = 3
PER_ROUND = 10
RESULTS = 4
MAX_OVERLAP = 0.5
DETOUR = 1.3  # initial guess: route length / ellipse circumference
BACK_CELL_M = 50.0
SPUR_TOL_M = 12.0  # way out and way back closer than this: the same way (BRouter: same nodes)
SPUR_MIN_M = 30.0  # shorter stubs are just BRouter snapping the point onto the way
TERRAIN_MAX = 8000  # elevation samples kept from routed candidates (hill / valley steering)
TERRAIN_PULL = 0.7  # share of generated via points moved onto a hill (or into a valley)
TERRAIN_REACH = 0.45  # how far (share of the loop radius) a via point may move for that
MAX_SEEDS = 30  # shapes from the height-map search routed in the first round
LENGTH_SLACK = 0.12  # "Höhenmeter wichtiger": length deviation that costs little
ASCENT_FIRST = 2.5  # ... and how much more the climbing counts then

# score weights (lower = better); kept here and fixed by the tests
W = {"length": 10.0, "ascent": 8.0, "back": 6.0, "cost": 1.0, "novelty": 3.0, "tiles": 2.0,
     "direction": 2.0, "stops": 3.0}  # fmt: skip

# climbing classes: metres per km (foot / bike)
ASCENT_CLASSES = {
    "foot": {"low": (0, 20), "mid": (20, 50), "high": (50, 120)},
    "bike": {"low": (0, 7), "mid": (7, 14), "high": (14, 30)},
}
COMPASS = {"N": 0, "NO": 45, "O": 90, "SO": 135, "S": 180, "SW": 225, "W": 270, "NW": 315}


class GeneratorError(ValueError):
    pass


def ascent_target(req: "GenRequest") -> float | None:
    """The wished climbing in metres (a class -> its middle), None = whatever the area gives."""
    a = req.ascent
    if a is None or a == "any":
        return None
    if isinstance(a, int | float):
        return float(a)
    lo, hi = ASCENT_CLASSES.get(req.sport, ASCENT_CLASSES["foot"])[a]
    return (lo + hi) / 2 * req.length_m / 1000


def wants_climbing(req: "GenRequest") -> bool:
    """More climbing than the "low" class: a profile that avoids climbs would work against it."""
    target = ascent_target(req)
    if target is None:
        return False
    low = ASCENT_CLASSES.get(req.sport, ASCENT_CLASSES["foot"])["low"][1]
    return target / (req.length_m / 1000) > low


@dataclass
class GenRequest:
    start: Point
    length_m: float
    end: Point | None = None  # A -> B with a wished length
    ascent: str | float | None = None  # None | "low" | "mid" | "high" | metres
    direction: float | None = None  # degrees (0 = north), None = any
    via: list[Point] = field(default_factory=list)  # fixed direction points (max 3)
    novelty: int = 0  # -2 only known ... +2 only new
    tiles: str = "off"  # off | new | square
    priority: str = "length"  # length | ascent: what gives way when both cannot be met
    sport: str = "foot"  # foot | bike (climbing classes)
    seed: int = 0
    # shapes found on the elevation model in the browser (pathifier_hills.js): via points
    # whose climbing fits the wish - routed first instead of blind ellipses
    seeds: list[list[Point]] = field(default_factory=list)
    # places to stop ("Einkehr", app/routing/stops.py): the wished number of breaks, the places
    # in the area (for counting) and those the seeds were built around (never moved or cut)
    want_stops: int = 0
    stops: list[Point] = field(default_factory=list)
    pins: list[Point] = field(default_factory=list)


@dataclass
class Candidate:
    points: list[Point]  # start, vias, end (= start for a loop)
    via: list[Point]
    route: Route | None = None
    length: float = 0.0
    ascent: float = 0.0
    known_frac: float = 0.0
    new_tiles: int = 0
    back: float = 0.0
    score: float = math.inf
    cells: frozenset = frozenset()
    radius: float = 0.0
    bearing: float = 0.0
    coords: list[tuple] = field(default_factory=list)  # the route without dead-end stubs
    cost_km: float = 0.0
    stops: int = 0  # breaks at places to stop (when wished)


@dataclass
class Result:
    via: list[Point]
    length_m: float
    ascent_m: float
    known_frac: float
    new_tiles: int
    coords: list[tuple]
    notes: list[str]
    sections: list = field(default_factory=list)
    time_s: float = 0.0
    cost: float = 0.0

    def as_dict(self) -> dict:
        enc = codec.encode_coords([c[:2] for c in self.coords])
        return {"via": [list(p) for p in self.via], "length_m": round(self.length_m),
                "ascent_m": round(self.ascent_m), "known_pct": round(self.known_frac * 100),
                "new_tiles": self.new_tiles, "notes": self.notes,
                "lon": enc["lon"], "lat": enc["lat"]}  # fmt: skip


# ------------------------------------------------------------------ geometry helpers


def offset(p: Point, bearing_deg: float, dist: float) -> Point:
    """Point ``dist`` metres from ``p`` towards ``bearing`` (local flat approximation)."""
    b = math.radians(bearing_deg)
    dlat = dist * math.cos(b) / 111320
    dlon = dist * math.sin(b) / (111320 * math.cos(math.radians(p[1])))
    return (p[0] + dlon, p[1] + dlat)


def bearing(a: Point, b: Point) -> float:
    dx = (b[0] - a[0]) * math.cos(math.radians(a[1]))
    dy = b[1] - a[1]
    return math.degrees(math.atan2(dx, dy)) % 360


def angle_diff(a: float, b: float) -> float:
    return abs((a - b + 180) % 360 - 180)


def ellipse_points(start: Point, heading: float, radius: float, n: int, stretch: float,
                   rotate: float = 0.0) -> list[Point]:  # fmt: skip
    """``n`` via points on an ellipse through ``start`` whose centre lies ``radius`` metres
    towards ``heading``; ``stretch`` scales the axis along the heading."""
    out = []
    for k in range(1, n + 1):
        phi = math.radians(180 + rotate + k * 360 / (n + 1))  # start is at 180°
        along = radius + radius * stretch * math.cos(phi)  # from the start along heading
        across = radius * math.sin(phi)
        p = offset(start, heading, along)
        out.append(offset(p, heading + 90, across))
    return out


def cells_of(coords: list[tuple]) -> list[tuple[int, int]]:
    out = []
    for c in coords:
        y = math.floor(c[1] * 111320 / BACK_CELL_M)
        x = math.floor(c[0] * 111320 * math.cos(math.radians(c[1])) / BACK_CELL_M)
        out.append((x, y))
    return out


def backtrack(coords: list[tuple]) -> float:
    """Share of the route through cells it already passed (out-and-back, stubs), excluding
    the cells right at the start (a loop starts and ends there)."""
    if len(coords) < 4:
        return 0.0
    from app.routing.known import sample_line

    lat, lon, _ = sample_line([c[:2] for c in coords], 25.0)
    cells = cells_of(list(zip(lon, lat, strict=True)))
    first: dict[tuple[int, int], int] = {}
    repeat = 0
    near_start = set(cells[:6]) | set(cells[-6:])
    for i, c in enumerate(cells):
        j = first.setdefault(c, i)
        if j != i and i - j > 8 and c not in near_start:
            repeat += 1
    return repeat / len(cells)


def spur_at(coords: list[tuple], i: int) -> tuple[int, int]:
    """The out-and-back stub turning at ``coords[i]``: indexes ``(a, b)`` where the way out
    (``a``) and the way back (``b``) part; ``(i, i)`` without a stub. A step counts as the
    same way only if both ends are close *and* close relative to the path between them, so a
    route merely passing through ``i`` (a curvy, densely noded way, a sharp corner) never
    looks like one."""
    a = b = i
    n = len(coords)
    path = 0.0
    while a > 0 and b < n - 1:
        step = None
        for da, db in ((1, 1), (2, 1), (1, 2)):
            if a - da < 0 or b + db > n - 1:
                continue
            extra = sum(
                distance_m(coords[k - 1][:2], coords[k][:2]) for k in range(a - da + 1, a + 1)
            )
            extra += sum(distance_m(coords[k][:2], coords[k + 1][:2]) for k in range(b, b + db))
            d = distance_m(coords[a - da][:2], coords[b + db][:2])
            if d <= min(SPUR_TOL_M, 1.0 + 0.06 * (path + extra)):
                step = (da, db, extra)
                break
        if step is None:
            break
        a, b, path = a - step[0], b + step[1], path + step[2]
    return a, b


def trim_spurs(coords: list[tuple], via: list[Point], keep: set[Point] = frozenset()
               ) -> tuple[list[tuple], list[Point]]:  # fmt: skip
    """Cut dead-end stubs at the via points (in, turn, back out on the same way): the via
    point moves to where the stub branches off, so the adopted route has none either. Via
    points in ``keep`` (the user's own direction points) are reached however it takes; a via
    point whose stub ends at the start, the end or the previous via point is dropped."""
    if len(coords) < 4 or not via:
        return coords, via
    tips: list[int] = []
    lo = 1
    for p in via:  # the route passes the via points in order: search onwards
        if lo >= len(coords) - 1:
            tips.append(-1)
            continue
        k = min(range(lo, len(coords) - 1), key=lambda j: distance_m(coords[j][:2], p))
        tips.append(k)
        lo = k + 1
    out = list(coords)
    moved: list[Point | None] = list(via)
    for v in range(len(via) - 1, -1, -1):  # from the back: earlier indexes stay valid
        i = tips[v]
        if i < 0 or via[v] in keep:
            continue
        a, b = spur_at(out, i)
        half = sum(distance_m(out[k - 1][:2], out[k][:2]) for k in range(a + 1, i + 1))
        if half < SPUR_MIN_M:
            continue
        base = (out[a][0], out[a][1])
        out = out[: a + 1] + out[b + 1 :]
        moved[v] = base
    ends = [coords[0][:2], coords[-1][:2]]
    kept: list[Point] = []
    for orig, p in zip(via, moved, strict=True):
        if p is None:
            continue
        if p != orig and any(distance_m(p, q) < 50 for q in [*ends, *kept[-1:]]):
            continue
        kept.append(p)
    return out, kept


# ------------------------------------------------------------------ the search


class Generator:
    def __init__(self, req: GenRequest, route_fn: RouteFn, grid: KnownGrid | None = None,
                 explored: set[int] | None = None, *, budget: int = BUDGET,
                 progress: Callable[[float, str], None] | None = None,
                 cancel: asyncio.Event | None = None) -> None:  # fmt: skip
        if req.length_m < 1000:
            raise GeneratorError(tr("Mindestens 1 km."))
        if len(req.via) > 3:
            raise GeneratorError(tr("Höchstens 3 Zwischenziele."))
        self.req = req
        self.route_fn = route_fn
        self.grid = grid or KnownGrid.empty()
        self.explored = explored or set()
        self.budget = budget
        self.used = 0
        self.progress = progress or (lambda f, m: None)
        self.cancel = cancel or asyncio.Event()
        self.rng = random.Random(req.seed)
        self.sem = asyncio.Semaphore(PARALLEL)
        self.detour: dict[float, float] = {}
        self.climb: dict[float, float] = {}  # metres per km per probe direction
        self.terrain: list[tuple[float, float, float]] = []  # (lon, lat, ele) seen on routes
        self.tile_targets: list[Point] = self._tile_targets()
        self.ascent_range: tuple[int, int] | None = None
        # never moved, cut or replaced: the user's direction points and the places to stop
        self.fixed: set[Point] = {*req.via, *req.pins}

    # ---------------------------------------------------------------- targets

    def ascent_target(self) -> float | None:
        return ascent_target(self.req)

    def _tile_targets(self) -> list[Point]:
        """Centres of missing explorer tiles to collect (in reach of the loop)."""
        if self.req.tiles == "off":
            return []
        r = self.req.length_m / (2 * math.pi * DETOUR)
        if self.req.tiles == "square":
            keys = tiles.square_gaps(self.explored, self.req.start, radius=8)
        else:
            cx, cy = (math.floor(v) for v in tiles.tile_xy(*self.req.start))
            span = max(1, int(2 * r / 1500) + 1)
            keys = [tiles.tile_key(x, y) for x in range(cx - span, cx + span + 1)
                    for y in range(cy - span, cy + span + 1)
                    if tiles.tile_key(x, y) not in self.explored]  # fmt: skip
        out = []
        for k in keys:
            w, s, e, n = tiles.tile_bounds(k // tiles.N, k % tiles.N)
            c = ((w + e) / 2, (s + n) / 2)
            if distance_m(self.req.start, c) <= 2.2 * r:
                out.append(c)
        return out

    # ---------------------------------------------------------------- routing

    async def _route(self, cand: Candidate) -> Candidate:
        if self.used >= self.budget or self.cancel.is_set():
            return cand
        self.used += 1
        async with self.sem:
            try:
                cand.route = await self.route_fn(cand.points)
            except RouteError:
                cand.route = None
        if cand.route is not None:
            self._measure(cand)
        return cand

    def _measure(self, c: Candidate) -> None:
        r = c.route
        assert r is not None
        c.coords, via = trim_spurs(r.coords, c.via, self.fixed)
        if via != c.via:
            c.via = via
            c.points = self._close(via)
        coords = [x[:2] for x in c.coords]
        full = r.length_m or codec.path_length(r.coords)
        c.length = codec.path_length(c.coords) if len(c.coords) != len(r.coords) else full
        c.cost_km = r.cost / max(1.0, full / 1000)
        c.ascent, _ = codec.climb(c.coords)
        if len(self.terrain) < TERRAIN_MAX:  # what the area looks like, for steering by height
            step = max(1, len(c.coords) // 80)
            self.terrain += [(x[0], x[1], x[2]) for x in c.coords[::step]
                             if len(x) > 2 and x[2] is not None]  # fmt: skip
        known_m, total = self.grid.known_length(coords)
        c.known_frac = known_m / total if total else 0.0
        c.new_tiles = len(tiles.line_tiles(coords) - self.explored)
        c.back = backtrack(c.coords)
        if self.req.want_stops > 0:
            c.stops = stops.count_stops(c.coords, self.req.stops, self.req.want_stops)
        c.cells = frozenset(cells_of(coords[:: max(1, len(coords) // 400)]))

    def score(self, c: Candidate, best_cost_km: float) -> float:
        req = self.req
        if c.route is None:
            return math.inf
        dev = abs(c.length - req.length_m) / req.length_m
        target = self.ascent_target()
        if target is not None and req.priority == "ascent":
            # climbing first: the length may give way by LENGTH_SLACK without much cost,
            # beyond it clearly more
            s = W["length"] * (0.25 * dev + 4 * max(0.0, dev - LENGTH_SLACK))
            s += ASCENT_FIRST * W["ascent"] * abs(c.ascent - target) / max(target, 100.0)
        else:
            s = W["length"] * dev
            if target is not None:
                s += W["ascent"] * abs(c.ascent - target) / max(target, 100.0)
        s += W["back"] * c.back
        if req.want_stops > 0:
            s += W["stops"] * max(0, req.want_stops - c.stops)
        cost_km = c.cost_km
        if best_cost_km > 0:
            s += W["cost"] * min(2.0, cost_km / best_cost_km - 1)
        if req.novelty > 0:
            s += W["novelty"] * req.novelty / 2 * c.known_frac
        elif req.novelty < 0:
            s += W["novelty"] * -req.novelty / 2 * (1 - c.known_frac)
        if req.tiles != "off" and self.tile_targets:
            s -= W["tiles"] * min(1.0, c.new_tiles / max(1, len(self.tile_targets)))
        if req.direction is not None and req.end is None:
            lons = [p[0] for p in c.coords]
            lats = [p[1] for p in c.coords]
            centre = (sum(lons) / len(lons), sum(lats) / len(lats))
            if distance_m(req.start, centre) > 50:
                s += W["direction"] * angle_diff(bearing(req.start, centre), req.direction) / 180
        return s

    # ---------------------------------------------------------------- candidates

    def _close(self, via: list[Point]) -> list[Point]:
        end = self.req.end or self.req.start
        return [self.req.start, *via, end]

    def _snap_known(self, p: Point, radius: float) -> Point:
        """Move a via point onto the nearest frequently ridden cell (prefer known)."""
        d = radius * 0.35 / 111320
        cells = self.grid.frequent_cells((p[0] - 2 * d, p[1] - d, p[0] + 2 * d, p[1] + d), 2)
        if not cells:
            return p
        best = min(cells, key=lambda c: distance_m(p, (c[0], c[1])) / math.log2(1 + c[2]))
        return (best[0], best[1])

    def _with_fixed(self, via: list[Point]) -> list[Point]:
        """Fixed direction points replace the generated via points nearest in angle; the
        order follows the angle around the start."""
        if not self.req.via:
            return via
        out = list(via)
        for f in self.req.via:
            if not out:
                out.append(f)
                continue
            fb = bearing(self.req.start, f)
            k = min(range(len(out)), key=lambda i: angle_diff(bearing(self.req.start, out[i]), fb))
            out[k] = f
        ref = bearing(self.req.start, out[0]) if out else 0
        return sorted(out, key=lambda p: (bearing(self.req.start, p) - ref) % 360)

    def _with_tiles(self, via: list[Point]) -> list[Point]:
        if not self.tile_targets:
            return via
        out = list(via)
        for k in range(len(out)):
            if self.rng.random() < 0.6:
                vb = bearing(self.req.start, out[k])
                near = [t for t in self.tile_targets
                        if angle_diff(bearing(self.req.start, t), vb) < 50]  # fmt: skip
                if near:
                    out[k] = min(near, key=lambda t: distance_m(t, out[k]))
        return out

    def _heading(self) -> float:
        req = self.req
        if req.end is not None:
            return bearing(req.start, req.end)
        if req.direction is not None:
            return req.direction + self.rng.uniform(-30, 30)
        if req.via:
            xs = [p[0] for p in req.via]
            ys = [p[1] for p in req.via]
            return bearing(req.start, (sum(xs) / len(xs), sum(ys) / len(ys))) + self.rng.uniform(
                -20, 20
            )
        if self.climb and self.ascent_target() is not None:
            want = self.ascent_target() / (req.length_m / 1000)
            ranked = sorted(self.climb, key=lambda d: abs(self.climb[d] - want))
            # mostly the direction that fits best: climbing is decided by where the loop goes
            n = min(3, len(ranked))
            k = self.rng.choices(range(n), weights=(5, 3, 2)[:n])[0]
            return ranked[k] + self.rng.uniform(-20, 20)
        return self.rng.uniform(0, 360)

    def candidate(self, heading: float | None = None, radius: float | None = None) -> Candidate:
        req = self.req
        heading = self._heading() if heading is None else heading
        detour = self.detour.get(round(heading / 45) * 45 % 360, DETOUR)
        if req.end is not None:
            # A -> B: via points off the straight line so that the way gets the wished length
            d = distance_m(req.start, req.end)
            want = max(d, req.length_m / detour)
            h = math.sqrt(max(0.0, (want / 2) ** 2 - (d / 2) ** 2))
            side = self.rng.choice((-1, 1))
            n = self.rng.choice((1, 2))
            via = []
            for k in range(1, n + 1):
                t = k / (n + 1)
                mid = (req.start[0] + (req.end[0] - req.start[0]) * t,
                       req.start[1] + (req.end[1] - req.start[1]) * t)  # fmt: skip
                via.append(offset(mid, heading + 90 * side, h * self.rng.uniform(0.7, 1.2)))
            r = h
        else:
            r = radius or req.length_m / (2 * math.pi * detour)
            n = self.rng.choice((2, 3, 3, 4))
            via = ellipse_points(req.start, heading, r, n, self.rng.uniform(0.75, 1.3),
                                 self.rng.uniform(-25, 25))  # fmt: skip
        via = self._with_fixed(via)
        via = self._with_tiles(via)
        if req.novelty < 0:
            via = [self._snap_known(p, r) for p in via]
        rates = list(self.climb.values())
        if rates:  # the climbing a loop here gets on its own vs. the wish
            pull = 0.9 if req.priority == "ascent" else TERRAIN_PULL
            via = self._steer_climb(via, r, sum(rates) / len(rates) * req.length_m / 1000, pull)
        return Candidate(self._close(via), via, radius=r, bearing=heading)

    # ---------------------------------------------------------------- climbing

    def _steer_climb(self, via: list[Point], radius: float, expected: float,
                     pull: float = TERRAIN_PULL) -> list[Point]:  # fmt: skip
        """Climbing is made by the hills a loop crosses, so a climbing wish moves generated via
        points onto the highest terrain seen so far nearby (less climbing: the lowest). The
        terrain comes from the routes already computed (probes, candidates)."""
        target = self.ascent_target()
        if target is None or not self.terrain:
            return via
        if target > expected * 1.1:
            sign = 1.0
        elif target < expected * 0.9:
            sign = -1.0
        else:
            return via
        fixed = self.fixed
        reach = max(300.0, radius * TERRAIN_REACH)
        out = []
        for p in via:
            if p in fixed or self.rng.random() > pull:
                out.append(p)
                continue
            dlat = reach / 111320
            dlon = dlat / max(0.2, math.cos(math.radians(p[1])))
            near = [t for t in self.terrain if abs(t[0] - p[0]) <= dlon and abs(t[1] - p[1]) <= dlat
                    and distance_m(p, t[:2]) <= reach]  # fmt: skip
            if not near:
                out.append(p)
                continue
            near.sort(key=lambda t: -sign * t[2])
            t = near[self.rng.randrange(min(3, len(near)))]
            out.append((t[0], t[1]))
        return out

    def seeded(self, via: list[Point]) -> Candidate:
        """A shape from the height-map search as a candidate (its via points as they are)."""
        req = self.req
        via = [tuple(p) for p in via]
        if via:
            xs, ys = [p[0] for p in via], [p[1] for p in via]
            centre = (sum(xs) / len(xs), sum(ys) / len(ys))
            radius = max(distance_m(req.start, p) for p in via) / 2 or 1.0
            heading = bearing(req.start, centre)
        else:
            radius, heading = req.length_m / (2 * math.pi * DETOUR), 0.0
        return Candidate(self._close(via), via, radius=radius, bearing=heading)

    def jitter(self, c: Candidate, scale: float) -> Candidate:
        """Refine: scale the loop towards the wished length and move via points a little."""
        req = self.req
        fixed = self.fixed
        via = []
        for p in c.via:
            if p in fixed:
                via.append(p)
                continue
            b = bearing(req.start, p)
            d = distance_m(req.start, p) * scale
            q = offset(req.start, b + self.rng.uniform(-8, 8), d * self.rng.uniform(0.92, 1.08))
            via.append(q)
        # still too little (or too much) climbing: some variants try other hills
        via = self._steer_climb(
            via, c.radius * scale, c.ascent, pull=0.6 if req.priority == "ascent" else 0.35
        )
        return Candidate(self._close(via), via, radius=c.radius * scale, bearing=c.bearing)

    # ---------------------------------------------------------------- run

    async def probe(self) -> None:
        req = self.req
        r = req.length_m / (2 * math.pi * DETOUR) * 0.6
        heads = [k * 360 / PROBE_DIRECTIONS for k in range(PROBE_DIRECTIONS)]
        cands = [Candidate(self._close(ellipse_points(req.start, h, r, 2, 1.0)), [], radius=r,
                           bearing=h) for h in heads]  # fmt: skip
        if self.ascent_target() is not None:
            # a climbing wish: also look at the terrain as far out as the loop will go
            r2 = req.length_m / (2 * math.pi * DETOUR)
            cands += [Candidate(self._close(ellipse_points(req.start, h + 22.5, r2, 3, 1.0)), [],
                                radius=r2, bearing=h + 22.5) for h in heads]  # fmt: skip
        done = await asyncio.gather(*(self._route(c) for c in cands))
        for h, c in zip(heads, done[: len(heads)], strict=True):
            if c.route is None or not c.length:
                continue
            ideal = 2 * math.pi * r
            self.detour[h] = max(1.0, min(3.0, c.length / ideal))
            self.climb[h] = c.ascent / (c.length / 1000)

    async def run(self) -> list[Result]:
        req = self.req
        if req.seeds:
            pass  # the height map already told where the climbing is: no blind probing
        elif req.end is None and (req.direction is None or self.ascent_target() is not None):
            self.progress(0.05, tr("Gegend erkunden …"))
            await self.probe()
        pool: list[Candidate] = []
        # a climbing wish gets one more refinement round (the budget has room for it)
        rounds = ROUNDS + (1 if self.ascent_target() is not None else 0)
        if req.seeds:
            rounds += 2  # no probing: the budget goes into refining the shapes
        for rnd in range(rounds):
            if self.cancel.is_set() or self.used >= self.budget:
                break
            if rnd == 0 and req.seeds:
                cands = [self.seeded(v) for v in req.seeds[:MAX_SEEDS]]
                if req.novelty or req.tiles != "off":
                    # only own candidates use the known ways / missing tiles: some of them too
                    cands += [self.candidate() for _ in range(PER_ROUND // 2)]
            elif rnd == 0 or not pool:
                cands = [self.candidate() for _ in range(PER_ROUND)]
            else:
                best = sorted(pool, key=lambda c: c.score)[:4]
                cands = []
                for b in best:
                    scale = req.length_m / b.length if b.length else 1.0
                    target = self.ascent_target()
                    if req.priority == "ascent" and target and b.ascent < target * 0.9:
                        # climbing first and still short of it: a somewhat larger loop
                        scale *= 1 + LENGTH_SLACK * min(1.0, (target - b.ascent) / target)
                    scale = max(0.6, min(1.6, scale)) ** 0.85
                    cands += [self.jitter(b, scale) for _ in range(PER_ROUND // 4 + 1)]
            remaining = self.budget - self.used
            cands = cands[: max(0, remaining)]
            self.progress(
                0.15 + 0.8 * rnd / rounds,
                tr(
                    "Runde {0}: {1} Varianten",
                    rnd + 1,
                    len(cands),
                ),
            )
            done = [c for c in await asyncio.gather(*(self._route(c) for c in cands))
                    if c.route is not None]  # fmt: skip
            pool += done
            best_cost = min((c.cost_km for c in pool), default=0.0)
            for c in pool:
                c.score = self.score(c, best_cost)
        self.progress(0.98, tr("Auswahl …"))
        self.ascent_range = self._ascent_range(pool)
        return self.pick(pool)

    def _ascent_range(self, pool: list[Candidate]) -> tuple[int, int] | None:
        """Climbing of the routed variants about as long as wished (±10 %): what the area gives."""
        req = self.req
        near = [c.ascent for c in pool if c.route is not None and c.length
                and abs(c.length - req.length_m) / req.length_m <= 0.1]  # fmt: skip
        if len(near) < 3:
            return None
        return round(min(near)), round(max(near))

    def pick(self, pool: list[Candidate]) -> list[Result]:
        chosen: list[Candidate] = []
        for c in sorted(pool, key=lambda c: c.score):
            if not math.isfinite(c.score):
                break
            if all(len(c.cells & o.cells) / max(1, min(len(c.cells), len(o.cells))) < MAX_OVERLAP
                   for o in chosen):  # fmt: skip
                chosen.append(c)
            if len(chosen) >= RESULTS:
                break
        return [self.result(c) for c in chosen]

    def result(self, c: Candidate) -> Result:
        """Honest about what was reached: notes where the result misses a wish."""
        req = self.req
        notes = []
        dev = (c.length - req.length_m) / req.length_m
        if abs(dev) > 0.1:
            notes.append(
                dec(tr("{0:.1f} km statt {1:.0f} km", c.length / 1000, req.length_m / 1000))
            )
        target = self.ascent_target()
        if target is not None and abs(c.ascent - target) > max(80.0, 0.25 * target):
            more = (
                tr("mehr gibt die Gegend nicht her")
                if c.ascent < target
                else tr("flacher geht es hier nicht")
            )
            notes.append(tr("{0} hm statt {1} – {2}", round(c.ascent), round(target), more))
        if req.novelty >= 1 and c.known_frac > 0.5:
            notes.append(tr("{0} % auf bekannten Wegen", round(c.known_frac * 100)))
        if req.novelty <= -1 and c.known_frac < 0.5:
            notes.append(tr("nur {0} % auf bekannten Wegen", round(c.known_frac * 100)))
        assert c.route is not None
        if req.want_stops > c.stops:
            notes.append(tr("nur {0} von {1} Einkehrpausen", c.stops, req.want_stops) if c.stops
                         else tr("keine Einkehr unterwegs gefunden"))  # fmt: skip
        return Result(c.via, c.length, c.ascent, c.known_frac, c.new_tiles, c.coords, notes,
                      c.route.sections, c.route.time_s, c.route.cost)  # fmt: skip
