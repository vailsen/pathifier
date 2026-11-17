"""Route planner R3/R4: round-trip generator against the fake BRouter (synthetic terrain)."""

import asyncio
import itertools

import numpy as np
import pytest
from nicegui.testing import User

from app.ingest.geometry import encode_polyline
from app.routing import brouter, known
from app.routing.brouter import BRouterClient, distance_m
from app.routing.codec import path_length
from app.routing.generator import (
    Generator,
    GeneratorError,
    GenRequest,
    W,
    backtrack,
    bearing,
    trim_spurs,
)
from tests.brouter_fake import FakeBRouter
from tests.test_api import logged_in
from tests.test_routing_plan import enable

START = (11.40, 47.26)


@pytest.fixture
def fake() -> FakeBRouter:
    return FakeBRouter()


def router(fake: FakeBRouter):
    client = BRouterClient("http://brouter:17777", transport=fake.transport)

    async def route(points):
        return await client.route(points, "trekking")

    return route


async def test_length_within_band_and_deterministic(fake: FakeBRouter) -> None:
    req = GenRequest(START, 20_000, seed=7)
    res = await Generator(req, router(fake)).run()
    assert 3 <= len(res) <= 4
    best = res[0]
    assert abs(best.length_m - 20_000) / 20_000 < 0.12
    again = await Generator(GenRequest(START, 20_000, seed=7), router(fake)).run()
    assert [r.via for r in again] == [r.via for r in res]
    other = await Generator(GenRequest(START, 20_000, seed=8), router(fake)).run()
    assert [r.via for r in other] != [r.via for r in res]


async def test_direction_and_via_points(fake: FakeBRouter) -> None:
    res = await Generator(GenRequest(START, 15_000, direction=0, seed=1), router(fake)).run()
    for r in res[:2]:
        lons = [c[0] for c in r.coords]
        lats = [c[1] for c in r.coords]
        centre = (sum(lons) / len(lons), sum(lats) / len(lats))
        assert min(abs(bearing(START, centre) - 0), abs(bearing(START, centre) - 360)) < 50
    via = (11.45, 47.30)
    res = await Generator(GenRequest(START, 20_000, via=[via], seed=2), router(fake)).run()
    assert all(via in r.via for r in res)


async def test_novelty_avoids_the_known_raster(fake: FakeBRouter) -> None:
    # a dense fan of known lines around the start, all to the east
    lines = []
    for k in range(12):
        lat = np.linspace(47.26, 47.26 + 0.03 * np.sin(k / 3), 40)
        lon = np.linspace(11.40, 11.48, 40)
        lines.append(encode_polyline(lat, lon))
    grid = known.build(lines)

    async def frac(novelty: int) -> float:
        out = []
        for seed in range(3):
            res = await Generator(GenRequest(START, 12_000, novelty=novelty, seed=seed),
                                  router(fake), grid).run()  # fmt: skip
            out.append(res[0].known_frac)
        return sum(out) / len(out)

    assert await frac(2) < await frac(-2)


async def test_tiles_mode_collects_new_tiles(fake: FakeBRouter) -> None:
    res = await Generator(GenRequest(START, 15_000, tiles="new", seed=3), router(fake)).run()
    assert res[0].new_tiles >= 3


async def test_a_to_b_with_wished_length(fake: FakeBRouter) -> None:
    end = (11.50, 47.26)
    direct = distance_m(START, end)
    res = await Generator(GenRequest(START, 2.2 * direct, end=end, seed=4), router(fake)).run()
    assert res and abs(res[0].length_m - 2.2 * direct) / (2.2 * direct) < 0.2
    assert res[0].coords[-1][:2] == pytest.approx(end, abs=1e-4)


async def test_budget_cancel_and_limits(fake: FakeBRouter) -> None:
    gen = Generator(GenRequest(START, 20_000, seed=1), router(fake), budget=12)
    await gen.run()
    assert gen.used == 12 and len(fake.requests) == 12
    cancel = asyncio.Event()
    cancel.set()
    gen = Generator(GenRequest(START, 20_000), router(fake), cancel=cancel)
    assert await gen.run() == [] and gen.used == 0
    with pytest.raises(GeneratorError):
        Generator(GenRequest(START, 500), router(fake))
    with pytest.raises(GeneratorError):
        Generator(GenRequest(START, 5000, via=[START] * 4), router(fake))
    assert W["length"] > W["cost"]  # the length matters most


async def test_honest_notes(fake: FakeBRouter) -> None:
    # flat-ish synthetic terrain cannot give 3000 hm on 10 km
    res = await Generator(GenRequest(START, 10_000, ascent=3000.0, seed=5), router(fake)).run()
    assert any("hm statt 3000" in n for n in res[0].notes)


async def test_generate_api(user: User, monkeypatch: pytest.MonkeyPatch) -> None:
    f = FakeBRouter()
    monkeypatch.setattr(brouter, "_transport", f.transport)
    await logged_in(user)
    enable()
    http = user.http_client
    body = {"profile": "bike", "start": list(START), "length_m": 15000, "direction": "N",
            "ascent": "low", "novelty": 1, "tiles": "new", "seed": 3}  # fmt: skip
    r = await http.post("/api/route/generate", json=body)
    assert r.status_code == 200, r.text
    job = r.json()["job"]
    for _ in range(200):
        d = (await http.get(f"/api/route/generate/{job}")).json()
        if d["done"]:
            break
        await asyncio.sleep(0.02)
    assert d["done"] and d["results"] and not d["error"]
    assert d["options"] is None  # "low" climbing: the bike profile may keep avoiding climbs
    first = d["results"][0]
    assert first["via"] and first["length_m"] > 5000 and len(first["lon"]) > 10
    bad = await http.post("/api/route/generate", json={**body, "length_m": 10})
    assert bad.status_code == 400
    assert (await http.get("/api/route/generate/9999")).status_code == 404
    # cancel a running one
    job2 = (await http.post("/api/route/generate", json={**body, "seed": 9})).json()["job"]
    assert (await http.delete(f"/api/route/generate/{job2}")).status_code == 204


def _walk(*legs: tuple[tuple[float, float], tuple[float, float]], step_m: float = 20.0) -> list:
    """A path through straight pieces, one point every ``step_m`` (BRouter-like node spacing)."""
    out: list[tuple] = []
    for a, b in legs:
        n = max(1, round(distance_m(a, b) / step_m))
        out += [(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n, 500.0)
                for k in range(0 if not out else 1, n + 1)]  # fmt: skip
    return out


def test_dead_end_stubs_are_cut_and_the_via_point_moves_to_their_base() -> None:
    # start -> junction J -> 400 m stub east to V and back -> on south -> start
    s, j, v, w = (11.40, 47.26), (11.40, 47.25), (11.4053, 47.25), (11.39, 47.24)
    coords = _walk((s, j), (j, v), (v, j), (j, w), (w, s))
    trimmed, via = trim_spurs(coords, [v, w])
    assert distance_m(via[0], j) < 25  # the stub's base, not the far end
    assert via[1] == w  # a corner, no stub: untouched
    assert path_length(trimmed) == pytest.approx(path_length(coords) - 2 * distance_m(j, v), abs=60)
    assert backtrack(trimmed) < backtrack(coords)
    # the user's own direction point is reached however it takes
    kept, via = trim_spurs(coords, [v, w], keep={v})
    assert via == [v, w] and len(kept) == len(coords)


def test_a_route_passing_a_via_point_is_never_cut() -> None:
    # densely noded, curvy way through the via point: not a stub
    pts = [(11.40 + 0.00005 * k, 47.26 + 0.00004 * ((-1) ** k)) for k in range(60)]
    coords = [(*p, 500.0) for p in pts]
    trimmed, via = trim_spurs(coords, [pts[30]])
    assert trimmed == coords and via == [pts[30]]


def test_a_stub_ending_at_the_start_drops_the_via_point() -> None:
    s, v, w = (11.40, 47.26), (11.405, 47.26), (11.40, 47.25)
    coords = _walk((s, v), (v, s), (s, w), (w, (11.39, 47.255)), ((11.39, 47.255), s))
    _, via = trim_spurs(coords, [v, w])
    assert via == [w]


async def test_a_climbing_wish_routes_without_avoiding_climbs(
    user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    f = FakeBRouter()
    monkeypatch.setattr(brouter, "_transport", f.transport)
    await logged_in(user)
    enable()
    http = user.http_client
    # the bike profile avoids climbs by default: BRouter would route around every hill
    body = {
        "profile": "bike",
        "start": list(START),
        "length_m": 15000,
        "ascent": 400,
        "seed": 1,
        "priority": "ascent",
    }
    job = (await http.post("/api/route/generate", json=body)).json()["job"]
    for _ in range(300):
        d = (await http.get(f"/api/route/generate/{job}")).json()
        if d["done"]:
            break
        await asyncio.sleep(0.02)
    assert d["done"] and d["results"]
    assert d["options"] == {"consider_elevation": "0"}  # adopting takes it over
    assert "ascent_range" in d
    assert f.requests and all(q.get("profile:consider_elevation") == "0" for q in f.requests)


def _hills(monkeypatch: pytest.MonkeyPatch) -> None:
    """Flat valleys with a few hills around START: climbing depends on which hills a loop
    crosses (the default synthetic terrain is one smooth wave)."""
    import math

    from tests import brouter_fake

    hills = [(11.42, 47.27, 110), (11.38, 47.25, 90), (11.41, 47.24, 80), (11.37, 47.275, 100),
             (11.435, 47.25, 70), (11.395, 47.285, 60)]  # fmt: skip

    def terrain(lon: float, lat: float) -> float:
        e = 200.0
        for x, y, h in hills:
            e += h * math.exp(-(((lon - x) * 0.68) ** 2 + (lat - y) ** 2) / 0.006**2)
        return round(e, 1)

    monkeypatch.setattr(brouter_fake, "terrain", terrain)


async def test_climbing_first_trades_length_for_height(
    fake: FakeBRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hills(monkeypatch)
    want = dict(length_m=15_000, ascent=600.0)  # more than 15 km here can give
    by_len = [(await Generator(GenRequest(START, seed=s, **want), router(fake)).run())[0]
              for s in range(3)]  # fmt: skip
    gens = [Generator(GenRequest(START, seed=s, priority="ascent", **want), router(fake))
            for s in range(3)]  # fmt: skip
    by_asc = [(await g.run())[0] for g in gens]
    mean = lambda rs, f: sum(f(r) for r in rs) / len(rs)  # noqa: E731
    assert mean(by_asc, lambda r: r.ascent_m) > mean(by_len, lambda r: r.ascent_m)
    # the length gives way, but only by about the slack
    assert all(abs(r.length_m - 15_000) / 15_000 < 0.25 for r in by_asc)
    assert all(abs(r.length_m - 15_000) / 15_000 < 0.12 for r in by_len)
    # what the area gives at about that length, for the user
    lo, hi = gens[0].ascent_range
    assert 0 <= lo <= hi


async def test_climbing_wish_beats_no_wish(
    fake: FakeBRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hills(monkeypatch)
    plain = [
        (await Generator(GenRequest(START, 15_000, seed=s), router(fake)).run())[0]
        for s in range(3)
    ]
    steep = [
        (await Generator(GenRequest(START, 15_000, ascent=400.0, seed=s), router(fake)).run())[0]
        for s in range(3)
    ]
    assert sum(r.ascent_m for r in steep) > 1.3 * sum(r.ascent_m for r in plain)


async def test_an_adopted_suggestion_is_exactly_the_suggested_line(
    user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    f = FakeBRouter()
    monkeypatch.setattr(brouter, "_transport", f.transport)
    await logged_in(user)
    enable()
    http = user.http_client
    # novelty: the search routes with extra parameters the planner's leg request does not have
    body = {"profile": "bike", "start": list(START), "length_m": 15000, "ascent": 300,
            "novelty": 2, "seed": 4}  # fmt: skip
    job = (await http.post("/api/route/generate", json=body)).json()["job"]
    for _ in range(300):
        d = (await http.get(f"/api/route/generate/{job}")).json()
        if d["done"]:
            break
        await asyncio.sleep(0.02)
    assert d["results"]
    options = d["options"] or {}
    for r in d["results"]:
        points = [list(START), *r["via"], list(START)]
        before = len(f.requests)
        pairs = [[a, b] for a, b in itertools.pairwise(points)]
        legs = (await http.post("/api/route/legs", json={
            "profile": "bike", "options": options, "legs": pairs,
        })).json()["legs"]  # fmt: skip
        assert len(f.requests) == before  # nothing routed again
        assert all(leg["ok"] for leg in legs)
        assert round(sum(leg["dist_m"] for leg in legs)) == r["length_m"]
        assert round(sum(leg["ascent_m"] for leg in legs)) == r["ascent_m"]
        # the same line: the legs end to end = the suggestion
        lon, lat, x, y = [], [], 0, 0
        for dx, dy in zip(r["lon"], r["lat"], strict=True):
            x, y = x + dx, y + dy
            lon.append(x)
            lat.append(y)
        joined = []
        for leg in legs:
            a, b, pts = 0, 0, []
            for dx, dy in zip(leg["lon"], leg["lat"], strict=True):
                a, b = a + dx, b + dy
                pts.append((a, b))
            joined += pts if not joined else pts[1:]
        assert joined == list(zip(lon, lat, strict=True))


async def test_seeds_from_the_height_map_are_routed_first(fake: FakeBRouter) -> None:
    seeds = [[(11.43, 47.28), (11.44, 47.25)], [(11.37, 47.245), (11.38, 47.27)]]
    req = GenRequest(START, 15_000, ascent=300.0, priority="ascent", seed=1, seeds=seeds)
    g = Generator(req, router(fake))
    res = await g.run()
    assert res
    first = fake.requests[: len(seeds)]  # no blind probing before them
    for q, via in zip(first, seeds, strict=True):
        pts = [tuple(map(float, p.split(","))) for p in q["lonlats"].split("|")]
        assert pts[1:-1] == via


async def test_seeds_with_known_or_tiles_wishes_add_own_candidates(fake: FakeBRouter) -> None:
    # shapes from the browser know nothing about the user's ways / tiles: own candidates join
    seeds = [[(11.43, 47.28), (11.44, 47.25)], [(11.37, 47.245), (11.38, 47.27)]]
    req = GenRequest(START, 15_000, seed=1, seeds=seeds, novelty=2)
    g = Generator(req, router(fake))
    assert await g.run()
    first_round = fake.requests[: len(seeds) + 5]
    assert len(first_round) == len(seeds) + 5
    plain = FakeBRouter()
    g2 = Generator(GenRequest(START, 15_000, seed=1, seeds=seeds), router(plain))
    assert await g2.run()
    assert g2.used < g.used
