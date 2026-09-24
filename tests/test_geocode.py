import asyncio
from dataclasses import replace

import httpx
import pytest
from nicegui import ElementFilter
from nicegui.testing import User

from app import prefs
from app.auth import users
from app.config import get_settings
from app.db import Database, get_db
from app.integrations import geocode
from app.integrations.geocode import GeocodeError, Geocoder, parse_nominatim, parse_photon
from app.ui.components.map import OverviewMap
from tests.test_api import logged_in

PHOTON = {
    "type": "FeatureCollection",
    "features": [
        {"geometry": {"type": "Point", "coordinates": [10.2789, 47.4106]},
         "properties": {"name": "Oberstdorf", "state": "Bayern", "country": "Deutschland",
                        "osm_value": "village", "extent": [10.18, 47.45, 10.35, 47.28]}},
        {"geometry": {"type": "Point", "coordinates": [10.3169, 47.3908]},
         "properties": {"name": "Nebelhorn", "city": "Oberstdorf", "state": "Bayern",
                        "country": "Deutschland", "osm_value": "peak"}},
        {"geometry": {"type": "Point", "coordinates": [11.1, 47.5]},
         "properties": {"street": "Bahnhofstraße", "housenumber": "3", "postcode": "82467",
                        "city": "Garmisch-Partenkirchen", "country": "Deutschland"}},
        {"geometry": {"type": "Point"}, "properties": {"name": "kaputt"}},
    ],
}  # fmt: skip
NOMINATIM = [
    {"lat": "47.3908", "lon": "10.3169", "name": "Nebelhorn", "type": "peak",
     "display_name": "Nebelhorn, Oberstdorf, Landkreis Oberallgäu, Bayern, 87561, Deutschland",
     "boundingbox": ["47.3858", "47.3958", "10.3119", "10.3219"]},
]  # fmt: skip


class FakeProviders:
    def __init__(self) -> None:
        self.photon_up = True
        self.calls: list[tuple[str, dict, str]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        self.calls.append((request.url.host, params, request.headers.get("user-agent", "")))
        if request.url.host == "photon.komoot.io":
            if not self.photon_up:
                return httpx.Response(503)
            return httpx.Response(200, json=PHOTON)
        if request.url.host == "nominatim.openstreetmap.org":
            return httpx.Response(200, json=NOMINATIM)
        return httpx.Response(404)


@pytest.fixture
def providers(monkeypatch: pytest.MonkeyPatch) -> FakeProviders:
    """Before ``user``: the app's geocoder then talks to the fakes."""
    fake = FakeProviders()
    monkeypatch.setattr(geocode, "_transport", httpx.MockTransport(fake.handler))
    return fake


def test_parsers() -> None:
    places = parse_photon(PHOTON)
    assert [p.name for p in places] == ["Oberstdorf", "Nebelhorn", "Bahnhofstraße 3"]
    assert places[0].bbox == (10.18, 47.28, 10.35, 47.45) and places[0].kind == "village"
    assert places[1].detail == "Oberstdorf, Bayern, Deutschland"
    assert places[2].detail == "82467, Garmisch-Partenkirchen, Deutschland"
    [peak] = parse_nominatim(NOMINATIM)
    assert (peak.name, peak.kind, peak.detail) == (
        "Nebelhorn",
        "peak",
        "Oberstdorf, Landkreis Oberallgäu, Bayern, Deutschland",
    )
    assert peak.bbox == (10.3119, 47.3858, 10.3219, 47.3958)
    assert parse_nominatim({"error": "x"}) == [] and parse_photon({}) == []


async def test_search_cache_fallback_and_policy(providers: FakeProviders) -> None:
    g = Geocoder(replace(get_settings(), geocoder_contact="admin@example.org"),
                 httpx.MockTransport(providers.handler))  # fmt: skip
    used, places = await g.search("Oberstdorf", "photon", bias=(10.3, 47.4), submit=False)
    assert used == "photon" and places[0].name == "Oberstdorf"
    host, params, _ = providers.calls[-1]
    assert params["lang"] == "de" and params["lon"] == "10.3"
    # cached: same query (other spacing/case, nearby map centre) does not ask again
    await g.search(" oberstdorf ", "photon", bias=(10.31, 47.41), submit=False)
    assert len(providers.calls) == 1

    # Nominatim never autocompletes (usage policy), only on an explicit search
    assert await g.search("Nebelhorn", "nominatim", submit=False) == ("nominatim", [])
    assert len(providers.calls) == 1
    used, places = await g.search("Nebelhorn", "nominatim", submit=True)
    host, params, agent = providers.calls[-1]
    assert used == "nominatim" and host == "nominatim.openstreetmap.org"
    assert params["email"] == "admin@example.org" and "Pathifier" in agent

    # Photon down: typing reports the error, Enter falls back to Nominatim
    providers.photon_up = False
    with pytest.raises(GeocodeError):
        await g.search("Gaisalpsee", "photon", submit=False)
    used, places = await g.search("Gaisalpsee", "photon", submit=True)
    assert used == "nominatim" and places


async def test_nominatim_is_throttled(providers: FakeProviders, monkeypatch) -> None:
    g = Geocoder(get_settings(), httpx.MockTransport(providers.handler))
    waits: list[float] = []
    real_sleep = asyncio.sleep

    async def fake_sleep(s: float) -> None:
        waits.append(s)
        await real_sleep(0)

    monkeypatch.setattr(geocode.asyncio, "sleep", fake_sleep)
    await asyncio.gather(*(g.search(f"Ort {i}", "nominatim", submit=True) for i in range(3)))
    assert len(waits) == 2 and all(0.9 < w <= 1.0 for w in waits)  # max one request per second


def test_user_preference(db: Database) -> None:
    anna = users.create_user(db, "anna", "password-1234")
    s = get_settings()
    with db.connect() as conn:
        assert prefs.geocoder(conn, anna.id, s) == "photon"
        prefs.set_pref(conn, anna.id, "geocoder", "nominatim")
        assert prefs.geocoder(conn, anna.id, s) == "nominatim"
        assert prefs.geocoder(conn, anna.id, replace(s, geocoder="off")) == "off"
        prefs.set_pref(conn, anna.id, "geocoder", "evil")
        assert prefs.geocoder(conn, anna.id, s) == "photon"


async def test_api_and_setting(providers: FakeProviders, user: User) -> None:
    await user.open("/login")
    assert (await user.http_client.get("/api/geocode?q=Oberstdorf")).status_code == 401
    await logged_in(user)
    r = await user.http_client.get("/api/geocode?q=Oberstdorf&lon=10.3&lat=47.4")
    data = r.json()
    assert r.status_code == 200 and data["provider"] == "photon" and not data["fallback"]
    assert data["results"][0]["name"] == "Oberstdorf"
    assert (await user.http_client.get("/api/geocode?q=ab")).json()["results"] == []
    assert (await user.http_client.get("/api/geocode?q=x&lon=500&lat=0")).status_code == 422

    with user:
        [overview] = list(ElementFilter(kind=OverviewMap))
    assert overview.props["geocoder"] == "photon"
    await user.open("/account")
    await user.should_see("Ortssuche")
    user.find("OpenStreetMap Nominatim – Suche mit Enter").click()
    await user.should_see("Gespeichert – gilt beim nächsten Öffnen der Karte.")
    admin = users.list_users(get_db())[0]
    with get_db().connect() as conn:
        assert prefs.geocoder(conn, admin.id, get_settings()) == "nominatim"
    r = await user.http_client.get("/api/geocode?q=Nebelhorn&submit=1")
    assert r.json()["provider"] == "nominatim"
