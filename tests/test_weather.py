import json
import shutil
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC
from pathlib import Path

import httpx
import pytest

from app.api.overview import FIELDS, build_payload
from app.auth import users
from app.config import get_settings
from app.db import Database
from app.integrations import weather_sync
from app.integrations.weather import (
    NO_DATA,
    WeatherClient,
    code_category,
    describe,
    place_key,
    summarize,
)
from app.integrations.weather_sync import WeatherService
from app.library.service import LibraryService

FIXTURES = Path(__file__).parent / "fixtures"
H = 3600


def hours(start: int, n: int, **cols: list) -> dict:
    return {"time": [start + i * H for i in range(n)], **cols}


def test_categories_and_summary() -> None:
    assert [code_category(c) for c in (0, 2, 45, 61, 73, 95, 81, 86, None)] == [
        "clear", "cloudy", "fog", "rain", "snow", "storm", "rain", "snow", None,
    ]  # fmt: skip
    t0 = 1_700_000_000 // H * H
    sunny = hours(t0, 6, temperature_2m=[10, 12, 14, 15, 15, 13], weather_code=[0, 1, 1, 2, 0, 0],
                  precipitation=[0] * 6, snowfall=[0] * 6, wind_speed_10m=[5, 9, 12, 10, 8, 4],
                  wind_gusts_10m=[10, 20, 30, 25, 15, 9])  # fmt: skip
    w = summarize(sunny, t0 + 1800, t0 + 4 * H)  # 4 h tour from half past: hours 0..4
    assert w.cat == "clear" and w.temp_min == 10 and w.temp_max == 15
    assert w.temp_avg == pytest.approx(13.2) and w.precip == 0 and w.wind_max == 12
    # one wet hour with 3 mm: rain; a single thunderstorm hour decides
    wet = {**sunny, "precipitation": [0, 0, 3, 0, 0, 0], "weather_code": [3, 3, 63, 3, 3, 3]}
    assert summarize(wet, t0, t0 + 5 * H).cat == "rain"
    stormy = {**sunny, "weather_code": [0, 0, 95, 0, 0, 0]}
    assert summarize(stormy, t0, t0 + 5 * H).cat == "storm"
    snowy = {**sunny, "snowfall": [0, 0.4, 0.6, 0, 0, 0], "weather_code": [71] * 6}
    assert summarize(snowy, t0, t0 + 5 * H).cat == "snow"
    grey = {**sunny, "weather_code": [3, 3, 3, 45, 2, 0]}
    assert summarize(grey, t0, t0 + 5 * H).cat == "cloudy"
    foggy = {**sunny, "weather_code": [45, 45, 48, 45, 3, 3]}
    assert summarize(foggy, t0, t0 + 5 * H).cat == "fog"
    # outside the hours, or nothing usable: no data
    assert summarize(sunny, t0 + 100 * H, t0 + 101 * H) == NO_DATA
    assert summarize({}, t0, t0 + H) == NO_DATA
    assert summarize({"time": [t0], "temperature_2m": [None]}, t0, t0 + H) == NO_DATA

    text = describe({"cat": "rain", "temp_avg": 12.4, "temp_min": 9.0, "temp_max": 15.0,
                     "precip": 6.2, "snow": 0, "wind_max": 22.0, "gust_max": 41.0})  # fmt: skip
    assert text == ("umbrella", "Regen · 12 °C (9 bis 15 °C) · 6 mm Niederschlag · "
                    "Wind bis 22 km/h, Böen 41 km/h")  # fmt: skip


def test_place_key_is_coarse() -> None:
    # ~5 km grid: two starts in the same village share a key; another hour does not
    a = place_key(47.5012, 11.0021, 1000 * H + 60, 1003 * H)
    assert a == place_key(47.4999, 11.0119, 1000 * H + 900, 1002 * H + 1800)
    assert a != place_key(47.5012, 11.0021, 1001 * H, 1003 * H)
    assert a.startswith("47.50,11.00,")


# ------------------------------------------------------------------ background service


class FakeMeteo:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.status = 200

    def __call__(self, request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        self.calls.append({"host": request.url.host, **params})
        if self.status != 200:
            return httpx.Response(self.status)
        from datetime import date, datetime

        first = datetime.combine(date.fromisoformat(params["start_date"]), datetime.min.time(),
                                 UTC).timestamp()  # fmt: skip
        last = datetime.combine(date.fromisoformat(params["end_date"]), datetime.min.time(),
                                UTC).timestamp() + 24 * H  # fmt: skip
        n = int((last - first) // H)
        hourly = hours(int(first), n, temperature_2m=[8.0] * n, weather_code=[61] * n,
                       precipitation=[0.5] * n, snowfall=[0] * n, wind_speed_10m=[14] * n,
                       wind_gusts_10m=[30] * n)  # fmt: skip
        return httpx.Response(200, json={"hourly": hourly})


@pytest.fixture
def anna(db: Database) -> users.User:
    user = users.create_user(db, "anna", "password-1234")
    root = get_settings().users_dir / "anna" / "library"
    root.mkdir(parents=True)
    shutil.copy(FIXTURES / "simple.gpx", root / "Runde.gpx")
    return user


@pytest.fixture
def meteo() -> FakeMeteo:
    return FakeMeteo()


@pytest.fixture
def service(db: Database, meteo: FakeMeteo, monkeypatch) -> WeatherService:
    monkeypatch.setattr(weather_sync, "REQUEST_PAUSE_S", 0)
    library = LibraryService(db, get_settings())
    library._pool = ThreadPoolExecutor(1)  # type: ignore[assignment]
    client = WeatherClient(get_settings(), transport=httpx.MockTransport(meteo))
    return WeatherService(db, get_settings(), library, client)


def overview_wx(db: Database, user_id: int) -> list:
    with db.connect() as conn:
        _, _, raw = build_payload(conn, user_id, 0, None)
    rows = [dict(zip(FIELDS, r, strict=True)) for r in json.loads(raw)["items"]]
    return [r["wx"] for r in rows if r["kind"] == "track"]


async def test_tours_get_their_weather(
    db: Database, anna: users.User, service: WeatherService, meteo: FakeMeteo
) -> None:
    await service.library.scan(anna.id)
    # the fixture holds a recorded tour and a planned route (no weather: no real time)
    assert overview_wx(db, anna.id) == [None, None]  # not fetched yet
    with db.connect() as conn:
        rev = conn.execute("SELECT value FROM revision").fetchone()[0]

    assert await service.run() == 1
    assert len(meteo.calls) == 1
    call = meteo.calls[0]
    assert call["host"] == "archive-api.open-meteo.com"  # an old tour: the archive
    assert call["latitude"] in ("47.50", "47.55") and call["timeformat"] == "unixtime"
    [wx] = [w for w in overview_wx(db, anna.id) if w]
    assert wx[0] == "rain" and wx[1] == 8.0 and wx[6] == 14  # category, °C, wind
    with db.connect() as conn:  # a delta for open maps
        assert conn.execute("SELECT value FROM revision").fetchone()[0] > rev

    # nothing new: no request
    assert await service.run() == 0 and len(meteo.calls) == 1

    # the tour's time changed (e.g. trimmed): fetched again
    with db.connect() as conn:
        conn.execute("UPDATE items SET start_time = start_time - 7200 WHERE kind = 'track'")
    assert await service.run() == 1 and len(meteo.calls) == 2


async def test_weather_problems_change_nothing(
    db: Database, anna: users.User, service: WeatherService, meteo: FakeMeteo
) -> None:
    await service.library.scan(anna.id)
    meteo.status = 429  # Open-Meteo says slow down
    assert await service.run() == 0
    meteo.status = 500
    assert await service.run() == 0
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) FROM item_weather").fetchone()[0] == 0
    meteo.status = 200
    assert await service.run() == 1


async def test_weather_can_be_switched_off(
    db: Database, anna: users.User, meteo: FakeMeteo, monkeypatch
) -> None:
    monkeypatch.setenv("PATHIFIER_WEATHER_URL", "")
    get_settings.cache_clear()
    settings = get_settings()
    assert settings.weather_url is None
    client = WeatherClient(settings, transport=httpx.MockTransport(meteo))
    service = WeatherService(db, settings, LibraryService(db, settings), client)
    assert not client.enabled and await service.run() == 0 and meteo.calls == []
