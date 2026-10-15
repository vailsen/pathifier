import json
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from nicegui import ElementFilter, ui
from nicegui.testing import User

from app import prefs
from app.auth import secrets, users
from app.config import get_settings, local_tz
from app.db import Database, get_db
from app.integrations import garmin_wellness as gw
from app.integrations.garmin_sync import GarminService
from app.library.service import LibraryService
from app.ui.components.wellness import WellnessView
from app.ui.stats_sidebar import history_text
from tests.test_api import logged_in
from tests.test_garmin import FakeBackend, FakeServer

ROOT = Path(__file__).parent


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_widget_helpers() -> None:
    """Windows, weekly/monthly means and key figures of the widgets (pathifier_welldata.js)."""
    result = subprocess.run(
        ["node", str(ROOT / "js" / "wellness_test.mjs")], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"


# ------------------------------------------------------------------ parsing Garmin's JSON


def test_parse_sources() -> None:
    assert gw.parse_steps([
        {"calendarDate": "2024-05-01", "totalSteps": 6789, "stepGoal": 7500},
        {"calendarDate": "2024-05-02", "totalSteps": None},
    ]) == [("2024-05-01", "steps", 6789), ("2024-05-01", "step_goal", 7500)]  # fmt: skip
    assert gw.parse_rhr([{"calendarDate": "2024-05-01", "value": 52}]) == [
        ("2024-05-01", "rhr", 52)
    ]
    assert gw.parse_sleep([
        {"calendarDate": "2024-05-01",
         "values": {"sleepScore": 81, "totalSleepTimeInSeconds": 27000}},
        {"calendarDate": "2024-05-02", "values": {"sleepScore": {"value": 70}}},
    ]) == [("2024-05-01", "sleep", 81), ("2024-05-01", "sleep_h", 7.5),
           ("2024-05-02", "sleep", 70)]  # fmt: skip
    assert gw.parse_vo2max([
        {"generic": {"calendarDate": "2024-05-01", "vo2MaxPreciseValue": 51.7, "vo2MaxValue": 52},
         "cycling": {"calendarDate": "2024-05-01", "vo2MaxValue": 55}},
        {"generic": None, "cycling": None},
    ]) == [("2024-05-01", "vo2max", 51.7), ("2024-05-01", "vo2max_bike", 55)]  # fmt: skip
    # weight in grams; the day's last weighing counts
    assert gw.parse_weight({"dateWeightList": [
        {"calendarDate": "2024-05-01", "date": 2, "weight": 76100.0},
        {"calendarDate": "2024-05-01", "date": 1, "weight": 77000.0},
        {"calendarDate": "2024-05-02", "date": 3, "weight": None},
    ]}) == [("2024-05-01", "weight", 76.1)]  # fmt: skip
    # a smart scale brings body fat, muscle and bone mass; per value the day's last that has
    # it (a later manual weight entry does not wipe the morning's body composition)
    assert gw.parse_weight({"dateWeightList": [
        {"calendarDate": "2024-05-03", "date": 1, "weight": 75800.0, "bodyFat": 18.4,
         "muscleMass": 34100.0, "boneMass": 3200.0, "bmi": 23.4, "bodyWater": 58.2},
        {"calendarDate": "2024-05-03", "date": 2, "weight": 75500.0, "bodyFat": None,
         "muscleMass": None, "boneMass": None},
        {"calendarDate": "2024-05-04", "date": 3, "weight": 75400.0, "bodyFat": 95.0,
         "muscleMass": 0.0, "boneMass": "x"},  # nonsense: left out
    ]}) == [("2024-05-03", "bmi", 23.4), ("2024-05-03", "body_fat", 18.4),
            ("2024-05-03", "body_water", 58.2), ("2024-05-03", "bone", 3.2),
            ("2024-05-03", "muscle", 34.1), ("2024-05-03", "weight", 75.5),
            ("2024-05-04", "weight", 75.4)]  # fmt: skip
    # blood pressure: the day's mean, by the measurement's local time
    bp = gw.parse_bp({"measurementSummaries": [{"startDate": "2024-05-01", "measurements": [
        {"systolic": 120, "diastolic": 80, "pulse": 60,
         "measurementTimestampLocal": "2024-05-01T07:00:00.0"},
        {"systolic": 130, "diastolic": 84, "measurementTimestampLocal": "2024-05-01T21:00:00.0"},
    ]}]})  # fmt: skip
    assert bp == [("2024-05-01", "bp_sys", 125), ("2024-05-01", "bp_dia", 82),
                  ("2024-05-01", "bp_pulse", 60)]  # fmt: skip
    # HRV status: night, 7-day mean and the personal normal range
    assert gw.parse_hrv({"hrvSummaries": [
        {"calendarDate": "2024-05-01", "lastNightAvg": 52, "weeklyAvg": 55, "status": "BALANCED",
         "baseline": {"lowUpper": 40, "balancedLow": 46, "balancedUpper": 66}},
        {"calendarDate": "2024-05-02", "lastNightAvg": None, "weeklyAvg": 54},
        {"calendarDate": "2024-05-03", "lastNightAvg": 49, "baseline": None},
    ]}) == [("2024-05-01", "hrv", 52), ("2024-05-01", "hrv_week", 55),
            ("2024-05-01", "hrv_low", 46), ("2024-05-01", "hrv_high", 66),
            ("2024-05-03", "hrv", 49)]  # fmt: skip
    assert gw.parse_hrv({"hrvSummaries": [], "userProfilePk": 1}) == []  # watch without HRV
    # unknown shapes: no values, no exception
    for parse in (gw.parse_steps, gw.parse_sleep, gw.parse_vo2max, gw.parse_weight, gw.parse_bp,
                  gw.parse_rhr, gw.parse_hrv):  # fmt: skip
        assert parse(None) == [] and parse({"x": 1}) == [] and parse("oops") == []


def test_what_to_fetch() -> None:
    today = date(2024, 6, 30)
    steps, weight = gw.KINDS["steps"], gw.KINDS["weight"]
    start = gw.history_start("steps", today, date(2024, 1, 1))
    assert start == today - timedelta(days=364)  # at least a year
    assert gw.history_start("steps", today, date(2010, 1, 1)) == today - timedelta(days=3649)
    assert "hr" not in gw.KINDS  # the day's average pulse is not fetched (a request per day)
    # HRV status exists since 2022: no requests for older nights
    assert gw.history_start("hrv", today, date(2010, 1, 1)) == gw.HRV_SINCE
    assert gw.history_start("hrv", date(2026, 6, 30), None) == date(2025, 7, 1)

    # first time: the last week, then back in chunks, newest first, down to the start
    spans = list(gw.requests(steps, None, today, start))
    assert spans[0] == (date(2024, 6, 24), today)
    assert spans[1] == (date(2024, 5, 27), date(2024, 6, 23))
    assert spans[-1][0] == start
    assert all(b - a <= timedelta(days=27) for a, b in spans)
    assert all(spans[i + 1][1] == spans[i][0] - timedelta(days=1) for i in range(1, len(spans) - 1))

    # later: the recent days again (oldest first, no hole if the run breaks off), then history
    spans = list(gw.requests(steps, (date(2024, 3, 1), date(2024, 6, 28)), today, start))
    assert spans[0] == (date(2024, 6, 22), today)
    assert spans[1] == (date(2024, 2, 2), date(2024, 2, 29))  # 28 days
    # all done: only the recent refresh is left
    spans = list(gw.requests(steps, (start, today), today, start))
    assert spans == [(date(2024, 6, 24), today)]
    # after a long pause the gap is closed from the last fetched day on, in whole chunks
    spans = list(gw.requests(steps, (start, date(2024, 4, 1)), today, start))
    assert spans[0] == (date(2024, 3, 26), date(2024, 4, 22)) and spans[-1][1] == today
    # a year per request: one request for the recent days, then the rest of the year
    spans = list(gw.requests(weight, None, today, start))
    assert spans == [(date(2024, 6, 24), today), (start, date(2024, 6, 23))]


# ------------------------------------------------------------------ sync


@pytest.fixture
def server() -> FakeServer:
    return FakeServer({}, {})  # no activities; the health values are what counts here


@pytest.fixture
def garmin(db: Database, server: FakeServer) -> GarminService:
    library = LibraryService(db, get_settings())
    library._pool = ThreadPoolExecutor(1)  # type: ignore[assignment]
    service = GarminService(db, get_settings(), library, FakeBackend(server, mfa=False))
    service.request_sync = lambda _uid: None  # type: ignore[method-assign]
    library.request_scan = lambda _uid: None  # type: ignore[method-assign]
    return service


def today() -> date:
    return datetime.now(local_tz()).date()


def payload(db: Database, user_id: int) -> dict:
    with db.connect() as conn:
        return json.loads(gw.payload(conn, user_id))


def value(data: dict, metric: str, day: date) -> float | None:
    i = (day - date.fromisoformat(data["start"])).days
    return data["series"].get(metric, [None] * (i + 1))[i]


def fill(server: FakeServer, days: int) -> None:
    for n in range(days):
        d = (today() - timedelta(days=n)).isoformat()
        server.health[d] = {"steps": 5000 + n, "rhr": 50 + n % 5, "sleep": 70 + n % 20,
                            "vo2": 50.0 + n / 100, "hrv": 40 + n % 30}  # fmt: skip
    server.health[today().isoformat()] |= {"weight": 75.4, "bp": (128, 82),
                                           "body": (18.2, 34.5, 3.1)}  # fmt: skip


async def test_sync_fills_health_values_step_by_step(
    db: Database, garmin: GarminService, server: FakeServer, monkeypatch
) -> None:
    anna = users.create_user(db, "anna", "password-1234")
    fill(server, 400)
    await garmin.start_login(anna.id, "anna@example.org", "garmin-pass")
    monkeypatch.setattr(gw, "CALLS_PER_SYNC", 20)  # a small budget: the history needs 3 syncs
    await garmin.sync(anna.id)
    assert garmin.status(anna.id).state == "idle"
    assert len(server.health_calls) == 20  # the budget holds

    data = payload(db, anna.id)
    t = today()
    assert value(data, "steps", t) == 5000 and value(data, "step_goal", t) == 8000
    assert value(data, "rhr", t) == 50
    assert value(data, "sleep", t) == 70 and value(data, "sleep_h", t) == 7.5
    assert value(data, "weight", t) == 75.4 and value(data, "vo2max", t) == 50.0
    assert (value(data, "body_fat", t), value(data, "muscle", t), value(data, "bone", t)) == (
        18.2, 34.5, 3.1)  # fmt: skip
    assert value(data, "bmi", t) == 22.0 and value(data, "body_water", t) == 57.5
    assert value(data, "bp_sys", t) == 128 and value(data, "bp_dia", t) == 82
    assert value(data, "hrv", t) == 40 and value(data, "hrv_week", t) == 42
    assert value(data, "hrv_low", t) == 45 and value(data, "hrv_high", t) == 70
    with db.connect() as conn:
        first = gw.fetched_range(conn, anna.id, "steps")  # 28 days per request
        rev = gw.revision(conn, anna.id)
        assert gw.available(conn, anna.id)
        assert gw.pending(conn, anna.id, t)["steps"] == first[0].isoformat()
    assert first is not None and first[1] == t and rev > 0
    assert data["pending"]["steps"] == first[0].isoformat()  # the dashboard says so

    # the next sync goes further back
    await garmin.sync(anna.id)
    with db.connect() as conn:
        second = gw.fetched_range(conn, anna.id, "steps")
    assert second is not None and second[0] < first[0]

    # with the normal budget the history is complete; afterwards only the recent days
    monkeypatch.setattr(gw, "CALLS_PER_SYNC", 150)
    await garmin.sync(anna.id)
    with db.connect() as conn:
        assert gw.fetched_range(conn, anna.id, "steps")[0] == t - timedelta(days=364)
        assert gw.pending(conn, anna.id, t) == {}
        rev = gw.revision(conn, anna.id)
    server.health_calls.clear()
    await garmin.sync(anna.id)
    assert len(server.health_calls) == 7  # one request per source
    with db.connect() as conn:
        assert gw.revision(conn, anna.id) == rev  # nothing changed: same ETag

    # a weight entered later for yesterday shows up with the next sync
    server.health[(t - timedelta(days=1)).isoformat()]["weight"] = 75.9
    await garmin.sync(anna.id)
    assert value(payload(db, anna.id), "weight", t - timedelta(days=1)) == 75.9
    with db.connect() as conn:
        assert gw.revision(conn, anna.id) > rev


async def test_health_problems_never_fail_the_sync(
    db: Database, garmin: GarminService, server: FakeServer
) -> None:
    anna = users.create_user(db, "anna", "password-1234")
    fill(server, 30)
    server.health_failing = {"bp"}  # e.g. not available for this account
    await garmin.start_login(anna.id, "anna@example.org", "garmin-pass")
    await garmin.sync(anna.id)
    status = garmin.status(anna.id)
    assert status.state == "idle" and status.message == "Alles aktuell"
    data = payload(db, anna.id)
    assert value(data, "steps", today()) == 5000 and "bp_sys" not in data["series"]
    assert sum(1 for c in server.health_calls if c[0] == "bp") == 1  # given up for this run

    # Garmin asks to slow down: the sync ends normally with a note, values so far stay
    server.health_failing = set()
    server.rate_limit_after = len(server.health_calls) + 3
    await garmin.sync(anna.id)
    status = garmin.status(anna.id)
    assert status.state == "idle" and "Garmin bremst" in (status.message or "")
    assert secrets.load(db, anna.id, "garmin")  # still connected

    # values are private: another user sees none
    bob = users.create_user(db, "bob", "password-1234")
    assert payload(db, bob.id)["series"] == {}
    with db.connect() as conn:
        assert not gw.available(conn, bob.id)


# ------------------------------------------------------------------ API and page


def _store_some(user_id: int) -> None:
    with get_db().transaction() as conn:
        gw.store(conn, user_id, gw.KINDS["rhr"], date(2024, 5, 1), date(2024, 5, 3),
                 [("2024-05-01", "rhr", 52.4), ("2024-05-03", "rhr", 49.6)])  # fmt: skip


async def test_wellness_api(user: User) -> None:
    await logged_in(user)
    admin = users.list_users(get_db())[0]
    r = await user.http_client.get("/api/garmin/wellness")
    assert r.status_code == 200 and r.json()["days"] == 0
    _store_some(admin.id)
    r = await user.http_client.get("/api/garmin/wellness", headers={"Accept-Encoding": "gzip"})
    assert r.json() == {"v": 1, "start": "2024-05-01", "days": 3,
                        "series": {"rhr": [52, None, 50]},
                        "pending": {}}  # long before the history start: complete  # fmt: skip
    etag = r.headers["etag"]
    again = await user.http_client.get("/api/garmin/wellness", headers={"If-None-Match": etag})
    assert again.status_code == 304


async def test_health_tab_and_widget_choice(user: User) -> None:
    await logged_in(user)
    admin = users.list_users(get_db())[0]
    user.find("nav-stats").click()
    await user.should_see("stats", retries=30)
    await user.should_not_see("stats-tab-health")  # without Garmin: tours only, no tabs

    _store_some(admin.id)
    await user.open("/stats")
    await user.should_see("stats-tab-health", retries=30)
    user.find("stats-tab-health").click()
    await user.should_see("wellness")
    with user:
        [view] = list(ElementFilter(kind=WellnessView))
    assert view.props["hidden"] == []  # all widgets shown by default
    assert view.props["smooth"] == {"on": False, "months": 3}  # moving average off
    user.find(kind=WellnessView).trigger("widgets", {"hidden": ["bp", "x", "steps"]})
    user.find(kind=WellnessView).trigger("smooth", {"on": True, "months": 6})
    with get_db().connect() as conn:
        assert prefs.hidden_widgets(conn, admin.id) == ["bp", "steps"]
        assert prefs.stats_tab(conn, admin.id) == "health"
        assert prefs.wellness_smooth(conn, admin.id) == {"on": True, "months": 6}
        # junk is cleaned: unknown window sizes fall back to the default
        assert prefs.set_wellness_smooth(conn, admin.id, {"on": "yes", "months": 7}) == {
            "on": False,
            "months": 3,
        }
        prefs.set_wellness_smooth(conn, admin.id, {"on": True, "months": 12})
    # the next visit opens the health tab with the widgets chosen before
    await user.open("/stats")
    await user.should_see("wellness", retries=30)
    with user:
        [view] = list(ElementFilter(kind=WellnessView))
    assert view.props["hidden"] == ["bp", "steps"]
    assert view.props["smooth"] == {"on": True, "months": 12}

    # the menu: switch tabs, Garmin status and how far the health history has come
    await user.should_see("side-history")
    await user.should_see("Gesundheitsverlauf vollständig geladen.")
    user.find("side-tours").click()
    await user.should_see("stats")
    with user:
        [tabs] = list(ElementFilter(kind=ui.tabs))
    assert tabs.value == "tours"
    user.find("side-health").click()
    assert tabs.value == "health"


def test_history_text() -> None:
    assert history_text({}) == "Gesundheitsverlauf vollständig geladen."
    text = history_text({"rhr": "2026-10-01", "steps": "2024-01-31"})
    assert "Ruhepuls ab 01.10.2026, Schritte ab 31.01.2024" in text
