"""Einkehr: places to stop from OSM (Overpass fake), the shared stop rule, the generator
building suggestions around them and the API."""

import asyncio
import json
import os
import time
from pathlib import Path

import httpx
import pytest
from nicegui.testing import User

from app.config import get_settings
from app.integrations import overpass
from app.integrations.overpass import AreaTooLarge, StopsClient, StopsError, kind_of, parse, tiles
from app.routing import brouter
from app.routing.generator import Generator, GenRequest
from app.routing.stops import count_stops, stops_along
from tests.brouter_fake import FakeBRouter
from tests.test_api import logged_in
from tests.test_routing_generator import START, router
from tests.test_routing_plan import enable

RULE = json.loads((Path(__file__).parent / "fixtures" / "stops_rule.json").read_text())


def _node(lon: float, lat: float, **tags: str) -> dict:
    return {"type": "node", "lon": lon, "lat": lat, "tags": tags}


OSM = {
    "elements": [
        _node(11.43, 47.27, amenity="restaurant", name="Gasthof Krone",
              opening_hours="Mo-Su 11:00-22:00", website="https://krone.example"),
        {"type": "way", "center": {"lon": 11.36, "lat": 47.24},
         "tags": {"amenity": "restaurant", "name": "Besenwirtschaft Weber"}},
        _node(11.41, 47.30, amenity="bar", name="Straußwirtschaft am Berg"),
        _node(11.45, 47.235, tourism="alpine_hut", name="Almhaus"),
        _node(11.38, 47.285, amenity="restaurant", name="Waldhütte", website="www.wald.example"),
        _node(11.39, 47.255, amenity="biergarten", name="Am See",
              website="javascript:alert(1)"),
        _node(11.395, 47.25, amenity="cafe"),
        _node(11.43, 47.27, amenity="restaurant", name="Gasthof Krone"),
        _node(11.44, 47.27, amenity="fast_food", name="Imbiss"),
        {"type": "node", "tags": {"amenity": "pub", "name": "ohne Ort"}},
    ]
}  # fmt: skip


class FakeOverpass:
    def __init__(self) -> None:
        self.calls: list[httpx.Request] = []
        self.status = 200

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        if self.status != 200:
            return httpx.Response(self.status)
        return httpx.Response(200, json=OSM)


@pytest.fixture
def osm(monkeypatch: pytest.MonkeyPatch) -> FakeOverpass:
    """Before ``user``: the app's Overpass client talks to the fake."""
    fake = FakeOverpass()
    monkeypatch.setattr(overpass, "_transport", httpx.MockTransport(fake.handler))
    monkeypatch.setattr(overpass, "INTERVAL_S", 0.0)
    return fake


def test_kinds_and_parse() -> None:
    stops = parse(OSM)
    assert [(s.name, s.kind) for s in stops] == [
        ("Gasthof Krone", "inn"), ("Besenwirtschaft Weber", "besen"),
        ("Straußwirtschaft am Berg", "besen"), ("Almhaus", "hut"), ("Waldhütte", "hut"),
        ("Am See", "beergarden"), ("", "cafe"),
    ]  # fmt: skip
    assert stops[0].hours == "Mo-Su 11:00-22:00" and stops[1].hours is None
    assert stops[0].compact() == [11.43, 47.27, "Gasthof Krone", "inn", "Mo-Su 11:00-22:00",
                                  "https://krone.example"]  # fmt: skip
    # links only http(s): a bare www. gets https, anything else is dropped
    assert [s.website for s in stops[4:6]] == ["https://www.wald.example", None]
    assert kind_of({"amenity": "pub", "name": "Heckenwirtschaft"}) == "besen"
    assert kind_of({"amenity": "fast_food"}) is None


def test_tiles_and_limits() -> None:
    assert tiles((11.401, 47.259, 11.459, 47.301)) == [
        (228, 945),
        (228, 946),
        (229, 945),
        (229, 946),
    ]
    assert tiles((11.40, 47.25, 11.45, 47.30)) == [(228, 945)]  # on the grid: one tile
    with pytest.raises(AreaTooLarge):
        tiles((10.0, 47.0, 11.0, 47.2))
    with pytest.raises(ValueError):
        tiles((11.5, 47.0, 11.4, 47.2))


async def test_cache_per_tile(osm: FakeOverpass) -> None:
    client = StopsClient(get_settings())
    a = await client.stops((11.401, 47.259, 11.459, 47.301))
    assert len(osm.calls) == 1
    body = httpx.QueryParams(osm.calls[0].content.decode())["data"]
    assert "(47.2500,11.4000,47.3500,11.5000)" in body and "alpine_hut" in body
    assert "pathifier" in osm.calls[0].headers["user-agent"].lower()
    # inside the loaded tiles: no request
    b = await client.stops((11.41, 47.26, 11.44, 47.29))
    assert len(osm.calls) == 1 and {s.name for s in b} <= {s.name for s in a}
    # overlapping: only the missing tiles are asked for
    await client.stops((11.35, 47.26, 11.44, 47.29))
    assert len(osm.calls) == 2
    body = httpx.QueryParams(osm.calls[1].content.decode())["data"]
    assert "(47.2500,11.3500,47.3000,11.4000)" in body
    # stale tiles (older than FRESH_S): answered from the cache at once, refreshed afterwards
    for f in client.cache_dir.glob("228_945.json"):
        os.utime(f, (0, 0))
    again = await client.stops((11.41, 47.26, 11.44, 47.29))
    assert {s.name for s in again} == {s.name for s in b}
    for _ in range(50):
        if len(osm.calls) == 3:
            break
        await asyncio.sleep(0.01)
    assert len(osm.calls) == 3
    assert time.time() - (client.cache_dir / "228_945.json").stat().st_mtime < 60
    osm.status = 429
    with pytest.raises(StopsError):
        await client.stops((12.0, 47.0, 12.1, 47.1))
    await client.close()


async def test_switched_off(monkeypatch: pytest.MonkeyPatch, osm: FakeOverpass) -> None:
    monkeypatch.setenv("PATHIFIER_OVERPASS_URL", "")
    get_settings.cache_clear()
    client = StopsClient(get_settings())
    assert not client.enabled
    with pytest.raises(StopsError):
        await client.stops((11.4, 47.2, 11.5, 47.3))
    assert not osm.calls


def test_stop_rule_shared_vectors() -> None:
    route, stops, names = RULE["route"], RULE["stops"], RULE["names"]
    assert [[names[i], round(d)] for d, i in stops_along(route, stops)] == RULE["along"]
    for want, n in RULE["counts"].items():
        assert count_stops(route, stops, int(want)) == n
    assert count_stops(route, stops, 0) == 0


async def test_suggestions_are_built_around_places_to_stop(fake: FakeBRouter) -> None:
    inns = [(s.lon, s.lat) for s in parse(OSM)]
    pin = inns[0]
    # a seed through the inn (as the height-map search sends it): the pin is never moved or cut
    seeds = [[(11.42, 47.29), pin, (11.42, 47.245)], [(11.37, 47.245), (11.38, 47.27)]]
    req = GenRequest(START, 15_000, seed=1, seeds=seeds, want_stops=1, stops=inns, pins=[pin])
    res = await Generator(req, router(fake)).run()
    assert res
    with_pin = [r for r in res if pin in r.via]
    assert with_pin and count_stops(with_pin[0].coords, inns, 1) == 1
    assert not any("Einkehr" in n for n in with_pin[0].notes)
    # nowhere to stop: said honestly
    none = GenRequest(START, 12_000, seed=2, want_stops=2, stops=[(12.5, 48.5)])
    res = await Generator(none, router(fake)).run()
    assert "keine Einkehr unterwegs gefunden" in res[0].notes


@pytest.fixture
def fake() -> FakeBRouter:
    return FakeBRouter()


async def test_stops_api(osm: FakeOverpass, user: User, monkeypatch: pytest.MonkeyPatch) -> None:
    http = user.http_client
    assert (await http.get("/api/route/stops?bbox=11.4,47.2,11.5,47.3")).status_code == 401
    await logged_in(user)
    enable()
    r = await http.get("/api/route/stops?bbox=11.3,47.2,11.5,47.35")
    assert r.status_code == 200, r.text
    rows = r.json()["stops"]
    assert [11.36, 47.24, "Besenwirtschaft Weber", "besen", None, None] in rows
    assert (await http.get("/api/route/stops?bbox=1,2,3")).status_code == 400
    assert (await http.get("/api/route/stops?bbox=10,47,11.5,47.3")).status_code == 400
    osm.status = 504
    assert (await http.get("/api/route/stops?bbox=12,47,12.1,47.1")).status_code == 503
    # a suggestion request carries the wish, the places and the pins
    f = FakeBRouter()
    monkeypatch.setattr(brouter, "_transport", f.transport)
    inns = [row[:2] for row in rows]
    body = {"profile": "hike", "start": list(START), "length_m": 12000, "seed": 3,
            "want_stops": 9, "stops": inns, "pins": [inns[0]],
            "seeds": [[[11.42, 47.29], inns[0], [11.42, 47.245]]]}  # fmt: skip
    job = (await http.post("/api/route/generate", json=body)).json()["job"]
    for _ in range(300):
        d = (await http.get(f"/api/route/generate/{job}")).json()
        if d["done"]:
            break
        await asyncio.sleep(0.02)
    assert d["done"] and d["results"] and not d["error"]
    bad = await http.post("/api/route/generate", json={**body, "stops": [[500, 1]]})
    assert bad.status_code == 400


def test_stop_words_prefs(db) -> None:
    from app import prefs
    from app.auth import users

    uid = users.create_user(db, "anna", "anna-secret-123").id
    with db.connect() as conn:
        assert "Biergarten" in prefs.stop_words(conn, uid)
        saved = prefs.set_stop_words(conn, uid, [" Besen ", "besen", "", "Gasthof", 7])
        assert saved == ["Besen", "Gasthof", "7"]
        assert prefs.stop_words(conn, uid) == saved


async def test_prefetch_fills_the_cache_in_chunks(
    osm: FakeOverpass, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The routing areas ahead of time: one request per chunk, fresh chunks are skipped, the
    planner then answers from the cache; old tiles come again on the next run."""
    from app.routing.segments import bounds_of

    monkeypatch.setattr(overpass, "CHUNK_PAUSE_S", 0.0)
    assert bounds_of("E5_N45") == (5.0, 45.0, 10.0, 50.0)
    assert bounds_of("W10_S5") == (-10.0, -5.0, -5.0, 0.0)
    assert bounds_of("nonsense") is None
    client = StopsClient(get_settings())
    area = (11.0, 47.0, 12.0, 47.5)  # two 0.5° chunks
    assert await client.prefetch(area) == (2, 0)
    assert len(osm.calls) == 2
    assert await client.prefetch(area) == (0, 0)  # everything fresh: nothing to do
    rows = await client.stops((11.40, 47.25, 11.46, 47.30))
    assert len(osm.calls) == 2 and {"Gasthof Krone"} <= {s.name for s in rows}
    # a chunk that got old is loaded again, a failing one is counted and left for next time
    old = time.time() - overpass.FRESH_S - 10
    for key in tiles((11.0, 47.0, 11.5, 47.5)):
        os.utime(client._cache_file(key), (old, old))
    osm.status = 504
    assert await client.prefetch(area) == (0, 1)
    osm.status = 200
    assert await client.prefetch(area) == (1, 0)
