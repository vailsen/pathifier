"""Route planner R3/R4: round-trip generator against the fake BRouter (synthetic terrain)."""

import asyncio

import numpy as np
import pytest
from nicegui.testing import User

from app.ingest.geometry import encode_polyline
from app.routing import brouter, known
from app.routing.brouter import BRouterClient, distance_m
from app.routing.generator import Generator, GeneratorError, GenRequest, W, bearing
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
    first = d["results"][0]
    assert first["via"] and first["length_m"] > 5000 and len(first["lon"]) > 10
    bad = await http.post("/api/route/generate", json={**body, "length_m": 10})
    assert bad.status_code == 400
    assert (await http.get("/api/route/generate/9999")).status_code == 404
    # cancel a running one
    job2 = (await http.post("/api/route/generate", json={**body, "seed": 9})).json()["job"]
    assert (await http.delete(f"/api/route/generate/{job2}")).status_code == 204
