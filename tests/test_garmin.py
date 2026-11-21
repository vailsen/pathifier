import json
import shutil
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import pytest

from app.api.items import load_item
from app.api.overview import FIELDS, build_payload, scope_token
from app.auth import secrets, users
from app.config import get_settings
from app.db import Database
from app.ingest.fit import parse_fit
from app.integrations import garmin_gear as gg
from app.integrations import garmin_sync
from app.integrations.garmin import (
    Activity,
    GarminAuthError,
    GarminError,
    GarminRateLimited,
    extract_fit,
)
from app.integrations.garmin_sync import GarminService, garmin_dir
from app.library import organise
from app.library.garmin_tree import GarminTree
from app.library.service import LibraryService
from app.ui.detail import _share_info
from tests.synth.generator import Config, generate

PW = "password-1234"


# ------------------------------------------------------------------ fake Garmin


class FakeServer:
    def __init__(self, fits: dict[int, bytes], starts: dict[int, float]) -> None:
        self.fits = fits
        self.starts = starts
        self.failing: set[int] = set()
        self.durations: dict[int, float] = {}  # Garmin's summary (changes on edits)
        self.names: dict[int, str] = {}  # renamed in Garmin Connect
        self.types: dict[int, str] = {}  # re-typed in Garmin Connect
        # Garmin's summary fields in the list (calories, heart rate, training effect, ...)
        self.summaries: dict[int, dict] = {}
        # listed activities without a file (manual entries; indoor ones have no positions)
        self.no_file: dict[int, tuple[float, str, str]] = {}  # id -> (start, type, name)
        self.gpx: dict[int, bytes] = {}  # the activity as Garmin exports it now
        self.gpx_downloads: list[int] = []
        self.downloads: list[int] = []
        self.pages: list[int] = []
        self.token_version = 0
        # health values per day ('YYYY-MM-DD' -> {steps, rhr, sleep, weight, bp, hr, ...})
        self.health: dict[str, dict] = {}
        self.health_calls: list[tuple[str, date, date]] = []
        self.health_failing: set[str] = set()  # sources that answer with an error
        self.rate_limit_after: int | None = None  # health requests until Garmin says "slow down"
        # equipment: Garmin's raw gear list and, per uuid, the activities it was used for
        self.gear: list = []
        self.gear_acts: dict[str, list[int]] = {}
        self.gear_calls: list[str] = []

    def activities(self) -> list[Activity]:  # newest first, like Garmin Connect
        def listed(i: int, name: str, type_key: str, start: float) -> Activity:
            raw = {"activityId": i, "activityName": name, "activityType": {"typeKey": type_key},
                   **self.summaries.get(i, {})}  # fmt: skip
            return Activity(i, name, type_key, start, self.durations.get(i), raw=raw)

        out = [listed(i, self.names.get(i, f"Aktivität {i}"), self.types.get(i, "road_biking"),
                      self.starts[i]) for i in self.fits]  # fmt: skip
        out += [listed(i, name, t, start) for i, (start, t, name) in self.no_file.items()]
        return sorted(out, key=lambda a: a.start_time or 0, reverse=True)


def _grams(kg: float | None) -> float | None:
    return None if kg is None else kg * 1000


class FakeClient:
    def __init__(self, server: FakeServer) -> None:
        self.server = server

    def list_activities(self, start: int, limit: int) -> list[Activity]:
        self.server.pages.append(start)
        return self.server.activities()[start : start + limit]

    def download_original(self, activity_id: int) -> bytes:
        self.server.downloads.append(activity_id)
        if activity_id in self.server.failing or activity_id not in self.server.fits:
            raise GarminError("Kein FIT verfügbar")
        return self.server.fits[activity_id]

    def get_activity(self, activity_id: int) -> Activity | None:
        return next((a for a in self.server.activities() if a.id == activity_id), None)

    def download_gpx(self, activity_id: int) -> bytes:
        self.server.gpx_downloads.append(activity_id)
        if activity_id not in self.server.gpx:
            raise GarminError("Kein GPX")
        return self.server.gpx[activity_id]

    def gear(self) -> object:
        self.server.gear_calls.append("list")
        return self.server.gear

    def gear_activities(self, uuid: str) -> object:
        self.server.gear_calls.append(uuid)
        types = self.server.types
        return [{"activityId": aid, "activityType": {"typeKey": types.get(aid, "road_biking")}}
                for aid in self.server.gear_acts.get(uuid, [])]  # fmt: skip

    def wellness(self, kind: str, start: date, end: date) -> object:
        """Garmin-shaped JSON for the days in [start, end] (as the real endpoints answer)."""
        server = self.server
        server.health_calls.append((kind, start, end))
        limit = server.rate_limit_after
        if limit is not None and len(server.health_calls) > limit:
            raise GarminRateLimited("Garmin meldet zu viele Anfragen – später erneut versuchen.")
        if kind in server.health_failing:
            raise GarminError("Garmin ist nicht erreichbar oder hat die Anfrage abgelehnt.")
        days = []
        d = start
        while d <= end:
            if (v := server.health.get(d.isoformat())) is not None:
                days.append((d.isoformat(), v))
            d += timedelta(days=1)
        if kind == "steps":
            return [{"calendarDate": k, "totalSteps": v["steps"], "stepGoal": 8000,
                     "totalDistance": 1} for k, v in days if "steps" in v]  # fmt: skip
        if kind == "rhr":
            return [{"calendarDate": k, "value": v["rhr"]} for k, v in days if "rhr" in v]
        if kind == "sleep":
            return [{"calendarDate": k, "values": {
                "sleepScore": v["sleep"], "totalSleepTimeInSeconds": 27000,
            }} for k, v in days if "sleep" in v]  # fmt: skip
        if kind == "vo2max":
            return [{"userId": 1, "generic": {"calendarDate": k, "vo2MaxPreciseValue": v["vo2"],
                     "vo2MaxValue": round(v["vo2"])}, "cycling": None}
                    for k, v in days if "vo2" in v]  # fmt: skip
        if kind == "weight":
            return {"startDate": start.isoformat(), "endDate": end.isoformat(), "dateWeightList": [
                {"calendarDate": k, "date": i, "weight": v["weight"] * 1000, "bmi": 22.0,
                 # a smart scale: body fat %, muscle and bone mass in grams (else null)
                 "bodyFat": v.get("body", (None,) * 3)[0],
                 "muscleMass": _grams(v.get("body", (None,) * 3)[1]),
                 "boneMass": _grams(v.get("body", (None,) * 3)[2]),
                 "bodyWater": 57.5 if "body" in v else None}
                for i, (k, v) in enumerate(days) if "weight" in v]}  # fmt: skip
        if kind == "bp":
            return {"measurementSummaries": [
                {"startDate": k, "endDate": k, "numOfMeasurements": 1, "measurements": [
                    {"systolic": v["bp"][0], "diastolic": v["bp"][1], "pulse": 60,
                     "measurementTimestampLocal": f"{k}T08:00:00.0"}]}
                for k, v in days if "bp" in v]}  # fmt: skip
        if kind == "hrv":
            return {"hrvSummaries": [
                {"calendarDate": k, "lastNightAvg": v["hrv"], "weeklyAvg": v["hrv"] + 2,
                 "status": "BALANCED",
                 "baseline": {"lowUpper": 40, "balancedLow": 45, "balancedUpper": 70}}
                for k, v in days if "hrv" in v]}  # fmt: skip
        raise AssertionError(kind)

    def dump_tokens(self) -> str:
        self.server.token_version += 1
        return json.dumps({"token": f"refreshed-{self.server.token_version}"})


class FakeLogin:
    def __init__(self, server: FakeServer, mfa: bool) -> None:
        self.server = server
        self.mfa = mfa

    def start(self, email: str, password: str) -> bool:
        if password != "garmin-pass":
            raise GarminAuthError("Garmin hat die Anmeldung abgelehnt. Bitte neu verbinden.")
        return self.mfa

    def finish_mfa(self, code: str) -> None:
        if code != "123456":
            raise GarminError("Falscher Code")

    def tokens(self) -> str:
        return json.dumps({"token": "secret-oauth-token"})


class FakeBackend:
    def __init__(self, server: FakeServer, mfa: bool = True) -> None:
        self.server = server
        self.mfa = mfa

    def new_login(self) -> FakeLogin:
        return FakeLogin(self.server, self.mfa)

    def from_tokens(self, tokens: str) -> FakeClient:
        if "expired" in tokens:
            raise GarminAuthError("Garmin hat die Anmeldung abgelehnt. Bitte neu verbinden.")
        return FakeClient(self.server)


# ------------------------------------------------------------------ fixtures


@pytest.fixture(scope="module")
def synth(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("synth")
    # 3 commute routes x 6 rides (3 there, 3 back) -> 6 series; 2 library GPX exports of
    # activities -> duplicates
    generate(
        Config(out=out, tracks=6, activities=36, pois=0, seed=11, duplicates=0.34,
               commute_share=0.5, syncthing_noise=False),
        jobs=2,
    )  # fmt: skip
    return out / "users" / "admin"


@pytest.fixture
def server(synth: Path) -> FakeServer:
    fits, starts = {}, {}
    for f in sorted((synth / "garmin").glob("*.fit")):
        fits[int(f.stem)] = f.read_bytes()
        starts[int(f.stem)] = parse_fit(f)[0].overrides["start_time"]
    return FakeServer(fits, starts)


@pytest.fixture
def anna(db: Database, synth: Path) -> users.User:
    user = users.create_user(db, "anna", PW)
    shutil.copytree(synth / "library", get_settings().users_dir / "anna" / "library")
    return user


@pytest.fixture
def services(db: Database, server: FakeServer) -> tuple[GarminService, LibraryService]:
    library = LibraryService(db, get_settings())
    library._pool = ThreadPoolExecutor(2)  # type: ignore[assignment]
    garmin = GarminService(db, get_settings(), library, FakeBackend(server))
    # the tests await sync()/scan() themselves; no NiceGUI app is running for background tasks
    garmin.request_sync = lambda _uid: None  # type: ignore[method-assign]
    library.request_scan = lambda _uid: None  # type: ignore[method-assign]
    return garmin, library


def rows(db: Database, user_id: int) -> list[dict]:
    with db.connect() as conn:
        _, _, raw = build_payload(conn, user_id, 0, None)
    return [dict(zip(FIELDS, r, strict=True)) for r in json.loads(raw)["items"]]


async def connect(garmin: GarminService, user: users.User) -> None:
    assert await garmin.start_login(user.id, "anna@example.org", "garmin-pass")  # MFA needed
    with pytest.raises(GarminError, match="Falscher Code"):
        await garmin.finish_mfa(user.id, "000000")
    await garmin.finish_mfa(user.id, "123456")  # the retry works on the same session


# ------------------------------------------------------------------ tests


def test_activity_from_detail() -> None:
    """``get_activity`` (one activity's details): type and summary sit in sub-objects."""
    from app.integrations.garmin import activity_from_detail

    a = activity_from_detail({
        "activityId": 42, "activityName": "Bretten Laufen",
        "activityTypeDTO": {"typeKey": "running"},
        "summaryDTO": {"startTimeGMT": "2024-05-01T10:00:00.0", "elapsedDuration": 1800.5,
                       "distance": 5000.0},
    })  # fmt: skip
    assert a is not None and (a.id, a.name, a.type_key) == (42, "Bretten Laufen", "running")
    assert (a.duration_s, a.distance_m) == (1800.5, 5000.0) and a.start_time == 1714557600
    assert activity_from_detail(None) is None and activity_from_detail({}) is None


def test_extract_fit_from_zip(synth: Path) -> None:
    import io
    import zipfile

    fit = next((synth / "garmin").glob("*.fit")).read_bytes()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("123_ACTIVITY.fit", fit)
    assert extract_fit(buf.getvalue()) == fit
    assert extract_fit(fit) == fit
    with pytest.raises(GarminError):
        extract_fit(b"<html>nope</html>")


async def test_wrong_password_stores_nothing(db: Database, anna: users.User, services) -> None:
    garmin, _ = services
    with pytest.raises(GarminAuthError):
        await garmin.start_login(anna.id, "anna@example.org", "wrong")
    assert secrets.load(db, anna.id, "garmin") is None
    assert not garmin.status(anna.id).connected


async def test_full_sync_flow(db: Database, anna: users.User, services, server: FakeServer) -> None:
    garmin, _ = services
    await connect(garmin, anna)
    # tokens encrypted at rest, password never stored
    with db.connect() as conn:
        stored = conn.execute("SELECT ciphertext FROM credentials").fetchone()[0]
    assert "secret-oauth-token" not in stored and "garmin-pass" not in stored
    assert "secret-oauth-token" in (secrets.load(db, anna.id, "garmin") or "")

    await garmin.sync(anna.id)
    status = garmin.status(anna.id)
    assert status.state == "idle", status.message
    assert status.connected and status.initial_done and status.activities == len(server.fits)
    folder = get_settings().users_dir / "anna" / "garmin"
    assert len(list(folder.glob("*.fit"))) == len(server.fits)
    # refreshed tokens were written back
    assert "refreshed" in (secrets.load(db, anna.id, "garmin") or "")

    items = rows(db, anna.id)
    fit_items = [r for r in items if r["src"] == "garmin"]
    assert len(fit_items) == len(server.fits)
    assert all(r["name"].startswith("Aktivität ") for r in fit_items)  # Garmin titles
    assert {r["type"] for r in fit_items} == {"cycling"}  # Garmin's typeKey wins

    # the two library GPX exports are recognised as twins of their FIT; the library copy wins
    dups = [r for r in items if r["dup"]]
    assert len(dups) == 2 and all(r["src"] == "garmin" for r in dups)
    with db.connect() as conn:
        links = conn.execute(
            "SELECT i.id, i.duplicate_of FROM items i WHERE i.duplicate_of IS NOT NULL"
        ).fetchall()
        tree = GarminTree(conn, anna.id)
    assert {r["id"] for r in dups} == {link[1] for link in links}
    assert tree.twins == {link[1]: link[0] for link in links}
    assert sum(a.twin for a in tree.activities) == 2

    # commute series: 3 routes, each direction its own series with 3 rides
    with db.connect() as conn:
        series = conn.execute(
            "SELECT s.id, s.name, count(*) AS n FROM series s "
            "JOIN series_members m ON m.series_id = s.id GROUP BY s.id"
        ).fetchall()
    assert len(series) == 6 and all(s["n"] == 3 for s in series)
    assert all(" · nach " in s["name"] for s in series)  # "Rad · 7,9 km · nach Nordosten"

    # hiding a series hides its activities on the map
    with db.connect() as conn:
        conn.execute("UPDATE series SET hidden = 1 WHERE id = ?", (series[0]["id"],))
    assert sum(1 for r in rows(db, anna.id) if r["hidden"]) == series[0]["n"]


async def test_incremental_sync_downloads_only_new(
    db: Database, anna: users.User, services, server: FakeServer
) -> None:
    garmin, _ = services
    await connect(garmin, anna)
    newest = max(server.starts, key=server.starts.get)
    held_back = server.fits.pop(newest)
    await garmin.sync(anna.id)
    server.downloads.clear()
    server.pages.clear()
    server.fits[newest] = held_back
    await garmin.sync(anna.id)
    assert server.downloads == [newest]
    assert server.pages == [0]  # stopped after the first page (all 24 fit into it anyway)
    assert garmin.status(anna.id).message == "1 neue Aktivitäten"


async def test_failed_downloads_do_not_stop_the_sync(
    db: Database, anna: users.User, services, server: FakeServer
) -> None:
    garmin, _ = services
    await connect(garmin, anna)
    bad = next(iter(server.fits))
    server.failing.add(bad)
    await garmin.sync(anna.id)
    status = garmin.status(anna.id)
    assert status.state == "idle"
    assert "1 nicht ladbar" in (status.message or "")
    assert status.activities == len(server.fits) - 1
    # the failed one is not retried on every sync
    server.downloads.clear()
    await garmin.sync(anna.id)
    assert bad not in server.downloads


async def test_expired_tokens_mark_auth_error(db: Database, anna: users.User, services) -> None:
    garmin, _ = services
    secrets.store(db, anna.id, "garmin", "expired")
    await garmin.sync(anna.id)
    assert garmin.status(anna.id).state == "auth_error"
    garmin.disconnect(anna.id)
    assert not garmin.status(anna.id).connected


async def test_garmin_data_stays_private(
    db: Database, anna: users.User, services, server: FakeServer
) -> None:
    garmin, _ = services
    await connect(garmin, anna)
    await garmin.sync(anna.id)
    bob = users.create_user(db, "bob", PW)
    organise.set_share(db, anna, "folder", "", "user", bob.id, "rw")  # whole library
    seen = rows(db, bob.id)
    assert seen and all(r["src"] == "library" for r in seen)
    # bob sees anna's library copies (not hidden as twins); the FIT is not his to see
    assert not any(r["dup"] for r in seen)


async def test_twins_update_incrementally_and_link(
    db: Database, anna: users.User, services, server: FakeServer
) -> None:
    from app.api.items import load_item
    from app.library import dedup, repo
    from app.ui.detail import _twin

    garmin, _ = services
    await connect(garmin, anna)
    await garmin.sync(anna.id)
    with db.connect() as conn:
        lib_id, fit_id = conn.execute(
            "SELECT id, duplicate_of FROM items WHERE duplicate_of IS NOT NULL LIMIT 1"
        ).fetchone()
    # both ends link to each other in the details (the owner only)
    lib, fit = load_item(anna, lib_id), load_item(anna, fit_id)
    assert lib and fit
    assert _twin(anna, lib[0]) == (fit_id, "Auch in Garmin Connect")
    twin = _twin(anna, fit[0])
    assert twin and twin[0] == lib_id and twin[1].startswith("In der Bibliothek: ")
    # "In Garmin Connect öffnen": the activity's page, from both ends - the owner only
    from app.ui.detail import _garmin_url

    with db.connect() as conn:
        aid = conn.execute(
            "SELECT garmin_activity_id FROM files WHERE id = ?", (fit[0]["file_id"],)
        ).fetchone()[0]
    url = f"https://connect.garmin.com/modern/activity/{aid}"
    assert aid and _garmin_url(anna, fit[0]) == url and _garmin_url(anna, lib[0]) == url
    bob = users.create_user(db, "bob", PW)
    assert _garmin_url(bob, fit[0]) is None and _garmin_url(bob, lib[0]) is None

    # a newly found link marks both ends changed: clients learn the Garmin side is now a dup
    with db.transaction() as conn:
        since = repo.get_revision(conn)
        conn.execute("UPDATE items SET duplicate_of = NULL WHERE id = ?", (lib_id,))
        rev = repo.bump_revision(conn, anna.id)
        assert dedup.link_duplicates(conn, anna.id, rev) == 1
    with db.connect() as conn:
        _, _, raw = build_payload(conn, anna.id, since, scope_token([]))
    changed = {r[0]: dict(zip(FIELDS, r, strict=True)) for r in json.loads(raw)["items"]}
    assert lib_id in changed and fit_id in changed and changed[fit_id]["dup"]


def _short_gpx(start: float, lat: float, lon: float) -> bytes:
    from datetime import UTC, datetime

    pts = "".join(
        f'<trkpt lat="{lat + k * 0.001:.6f}" lon="{lon:.6f}"><time>'
        f"{datetime.fromtimestamp(start + k * 30, UTC).strftime('%Y-%m-%dT%H:%M:%SZ')}"
        "</time></trkpt>"
        for k in range(5)
    )
    return (
        '<?xml version="1.0"?><gpx version="1.1" creator="Garmin Connect" '
        f'xmlns="http://www.topografix.com/GPX/1/1"><trk><name>x</name><trkseg>{pts}'
        "</trkseg></trk></gpx>"
    ).encode()


async def test_activity_edited_in_garmin_is_fetched_again(
    db: Database, anna: users.User, services, server: FakeServer
) -> None:
    garmin, _ = services
    await connect(garmin, anna)
    await garmin.sync(anna.id)
    folder = get_settings().users_dir / "anna" / "garmin"
    aid = sorted(server.fits)[0]
    with db.connect() as conn:
        item_id, duration, lat, lon = conn.execute(
            "SELECT i.id, i.duration_s, i.lat_min, i.lon_min FROM items i JOIN files f "
            "ON f.id = i.file_id WHERE f.garmin_activity_id = ? AND f.owner_id = ?",
            (aid, anna.id),
        ).fetchone()
    assert duration > 1200
    organise.update_note(db, anna, item_id, "bleibt")

    # trimmed in Garmin Connect: Garmin now says 2 minutes; the original FIT never changes
    server.durations[aid] = 120.0
    server.gpx[aid] = _short_gpx(server.starts[aid], lat, lon)
    await garmin.sync(anna.id)
    status = garmin.status(anna.id)
    assert status.state == "idle"
    assert "1 in Garmin bearbeitete aktualisiert" in (status.message or "")
    assert (folder / f"{aid}.gpx").exists() and (folder / f"{aid}.fit.orig").exists()
    assert not (folder / f"{aid}.fit").exists()
    with db.connect() as conn:
        row = conn.execute(
            "SELECT i.id, i.duration_s, f.rel_path FROM items i JOIN files f ON f.id = i.file_id "
            "WHERE f.garmin_activity_id = ? AND f.owner_id = ?",
            (aid, anna.id),
        ).fetchone()
    # same item (notes, groups stay), now with the trimmed data
    assert row[0] == item_id and row[1] == 120 and row[2] == f"{aid}.gpx"
    assert organise.get_note(db, item_id) == "bleibt"
    assert next(r for r in rows(db, anna.id) if r["id"] == item_id)["name"] == f"Aktivität {aid}"

    # unchanged in Garmin: not fetched again; edited again: fetched again
    await garmin.sync(anna.id)
    assert server.gpx_downloads == [aid]
    server.durations[aid] = 60.0
    await garmin.sync(anna.id)
    assert server.gpx_downloads == [aid, aid]

    # the button: fetch one activity again on request
    assert await garmin.refetch_activity(anna.id, aid) == ""
    assert server.gpx_downloads == [aid, aid, aid]
    # no GPX from Garmin (e.g. no GPS): a clear message, the stored file stays
    other = sorted(server.fits)[1]
    assert "Kein GPX" in await garmin.refetch_activity(anna.id, other)
    assert (folder / f"{other}.fit").exists()


async def test_renamed_and_retyped_in_garmin(
    db: Database, anna: users.User, services, server: FakeServer
) -> None:
    """Title/type corrected in Garmin Connect (no change to the track): "Neu von Garmin laden"
    asks Garmin for the current summary; a sync applies changes of listed activities."""
    garmin, _ = services
    await connect(garmin, anna)
    await garmin.sync(anna.id)
    old, new = (
        sorted(server.fits, key=lambda i: server.starts[i])[0],
        max(server.fits, key=lambda i: server.starts[i]),
    )

    def item(aid: int) -> dict:
        with db.connect() as conn:
            item_id = conn.execute(
                "SELECT i.id FROM items i JOIN files f ON f.id = i.file_id "
                "WHERE f.garmin_activity_id = ?",
                (aid,),
            ).fetchone()[0]
        return next(r for r in rows(db, anna.id) if r["id"] == item_id)

    assert item(old)["type"] != "running"
    # the button, for an old activity a sync does not list any more; no GPX needed for that
    server.names[old], server.types[old] = "Bretten Laufen", "running"
    assert "Kein GPX" in await garmin.refetch_activity(anna.id, old)
    assert (item(old)["name"], item(old)["type"]) == ("Bretten Laufen", "running")
    # a recent one: the next sync lists it with its new title and type
    server.names[new], server.types[new] = "Abendlauf", "running"
    await garmin.sync(anna.id)
    assert (item(new)["name"], item(new)["type"]) == ("Abendlauf", "running")


async def test_older_changes_arrive_with_full_listing(
    db: Database, anna: users.User, services, server: FakeServer, monkeypatch
) -> None:
    """Older activities are not on the first list page: a sync the user starts reads the whole
    list, the automatic one once a day; otherwise it stops at the first page without news."""
    monkeypatch.setattr(garmin_sync, "PAGE_SIZE", 10)
    garmin, _ = services
    await connect(garmin, anna)
    await garmin.sync(anna.id)
    by_age = sorted(server.fits, key=lambda i: server.starts[i])

    def name(aid: int) -> str:
        with db.connect() as conn:
            return conn.execute(
                "SELECT i.name FROM items i JOIN files f ON f.id = i.file_id "
                "WHERE f.garmin_activity_id = ?",
                (aid,),
            ).fetchone()[0]

    # automatic sync, full listing done recently: only the first page - the old one waits
    server.names[by_age[0]], server.types[by_age[0]] = "Trekking Rax", "hiking"
    server.pages.clear()
    await garmin.sync(anna.id)
    assert server.pages == [0] and name(by_age[0]) != "Trekking Rax"
    # the user's sync (button) reads every page and takes over title and type
    await garmin.sync(anna.id, full=True)
    assert name(by_age[0]) == "Trekking Rax"
    assert "1 Titel/Typen aus Garmin übernommen" in (garmin.status(anna.id).message or "")
    # without any further changes nothing is downloaded or edited again
    downloads = len(server.downloads) + len(server.gpx_downloads)
    await garmin.sync(anna.id, full=True)
    assert len(server.downloads) + len(server.gpx_downloads) == downloads
    assert garmin.status(anna.id).message == "Alles aktuell"
    # the automatic sync does it once a day as well
    server.names[by_age[1]] = "Trekking Schneeberg"
    with db.connect() as conn:
        conn.execute("UPDATE garmin_state SET full_list_at = full_list_at - 2 * 86400")
    await garmin.sync(anna.id)
    assert name(by_age[1]) == "Trekking Schneeberg"


async def test_garmin_links_in_library_folders(
    db: Database, anna: users.User, services, server: FakeServer
) -> None:
    from app.library.organise import Target, update_hidden
    from app.library.tree import build_tree

    garmin, _ = services
    await connect(garmin, anna)
    await garmin.sync(anna.id)
    with db.connect() as conn:
        folder = conn.execute(
            "SELECT rel_path FROM folders WHERE owner_id = ? ORDER BY rel_path LIMIT 1",
            (anna.id,),
        ).fetchone()[0]
        twin, solo = (
            conn.execute(
                "SELECT i.id FROM items i JOIN files f ON f.id = i.file_id WHERE "
                f"f.source = 'garmin' AND {'' if has else 'NOT'} EXISTS "
                "(SELECT 1 FROM items d WHERE d.duplicate_of = i.id) ORDER BY i.id LIMIT 1"
            ).fetchone()[0]
            for has in (True, False)
        )
    # a twin is in the library already: not linked; the other is, once
    assert organise.link_garmin(db, anna, [solo, twin], folder) == (1, 1)
    assert organise.link_garmin(db, anna, [solo], folder) == (0, 1)
    node = f"l:{solo}:{folder}"

    def own_tree() -> dict:
        with db.connect() as conn:
            data = build_tree(conn, anna.id)
        found = {}
        stack = list(data.nodes)
        while stack:
            n = stack.pop()
            found[n["id"]] = n
            stack += n.get("children", [])
        return found

    assert own_tree()[node]["link"] and not own_tree()[node]["hidden"]
    import re

    assert re.match(r"\d\d\.\d\d\. ", own_tree()[node]["label"])  # with its day (as in Garmin)

    # its library folder hidden: greyed there, but still on the map and in the Garmin section
    # (visible in one place is enough); the map knows it is linked (section switches)
    update_hidden(db, anna, Target(anna.id, "folder", folder, folder), True)
    row = next(r for r in rows(db, anna.id) if r["id"] == solo)
    assert not row["hidden"] and row["linked"]
    assert own_tree()[node]["hidden"]
    with db.connect() as conn:
        tree = GarminTree(conn, anna.id)
    assert not tree.is_hidden(tree.by_id[solo])
    # hidden on both sides (its Garmin place too): off the map
    update_hidden(db, anna, Target(anna.id, "folder", "", ""), True)
    assert next(r for r in rows(db, anna.id) if r["id"] == solo)["hidden"]
    update_hidden(db, anna, Target(anna.id, "folder", "", ""), None)
    update_hidden(db, anna, Target(anna.id, "folder", folder, folder), None)
    # hidden in the Garmin section (the activity itself) -> the link node too
    update_hidden(db, anna, Target(anna.id, "item", str(solo), ""), True)
    assert own_tree()[node]["hidden"]
    update_hidden(db, anna, Target(anna.id, "item", str(solo), ""), None)

    # shared with the folder: a share of it carries the linked activity along, read-only;
    # the rest of the Garmin data stays private
    from app.api.items import load_item
    from app.api.overview import view_scope
    from app.library.organise import Forbidden, update_note

    bob = users.create_user(db, "bob", PW)

    def shared_nodes() -> dict:
        with db.connect() as conn:
            data = build_tree(conn, bob.id)
        found, stack = {}, list(data.shared)
        while stack:
            n = stack.pop()
            found[n["id"]] = n
            stack += n.get("children", [])
        return found

    with db.connect() as conn:
        garmin_ids = {r[0] for r in conn.execute(
            "SELECT i.id FROM items i JOIN files f ON f.id = i.file_id "
            "WHERE f.source = 'garmin'")}  # fmt: skip
    parent = folder.rpartition("/")[0]
    for path in ("", parent, folder) if parent else ("", folder):
        organise.set_share(db, anna, "folder", path, "user", bob.id, "r")
        seen = {r["id"]: r for r in rows(db, bob.id)}
        assert set(seen) & garmin_ids == {solo}, path  # only the linked one
        assert seen[solo]["src"] == "library" and not seen[solo]["linked"]
        assert f"s|l:{solo}:{folder}" in shared_nodes()
        organise.set_share(db, anna, "folder", path, "user", bob.id, None)
    organise.set_share(db, anna, "folder", folder, "user", bob.id, "rw")
    item, perm = load_item(bob, solo) or (None, None)
    assert item is not None and perm == "r"  # read-only even in a writable folder
    assert load_item(bob, twin) is None  # not linked: private
    with pytest.raises(Forbidden):
        update_note(db, bob, solo, "von Bob")
    # bob hides the shared folder: the activity goes with it (for bob only)
    update_hidden(db, bob, Target(anna.id, "folder", folder, folder), True)
    assert next(r for r in rows(db, bob.id) if r["id"] == solo)["hidden"]
    assert not next(r for r in rows(db, anna.id) if r["id"] == solo)["hidden"]
    update_hidden(db, bob, Target(anna.id, "folder", folder, folder), None)
    # unlinked: gone for bob - the scope changes, so his map reloads fully
    with db.connect() as conn:
        before = view_scope(conn, bob.id)[1]
    organise.unlink_garmin(db, anna, solo, folder)
    with db.connect() as conn:
        assert view_scope(conn, bob.id)[1] != before
    assert solo not in {r["id"] for r in rows(db, bob.id)}
    assert load_item(bob, solo) is None and not any("l:" in k for k in shared_nodes())
    organise.link_garmin(db, anna, [solo], folder)
    organise.set_share(db, anna, "folder", folder, "user", bob.id, None)
    assert load_item(bob, solo) is None

    # the link follows a renamed folder and goes with a deleted one
    organise.folder_renamed(db, anna.id, folder, folder + "-neu")
    with db.connect() as conn:
        assert [r[0] for r in conn.execute("SELECT folder FROM garmin_links")] == [folder + "-neu"]
    organise.folder_deleted(db, anna.id, folder + "-neu")
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) FROM garmin_links").fetchone()[0] == 0
    organise.link_garmin(db, anna, [solo], "")
    organise.unlink_garmin(db, anna, solo, "")
    assert not any(k.startswith("l:") for k in own_tree())


async def test_deleting_a_library_copy_keeps_the_garmin_activity(
    db: Database, anna: users.User, services, server: FakeServer
) -> None:
    """A GPX copy of a Garmin activity in the library (the old "In Library übernehmen"):
    hidden or deleted there, the Garmin activity itself stays - its file, its item - and
    shows again on its own; then it can be linked into the folder."""
    from app.library import ops
    from app.library.organise import Target, update_hidden

    garmin, library = services
    await connect(garmin, anna)
    await garmin.sync(anna.id)
    with db.connect() as conn:
        lib_id, fit_id, lib_rel = conn.execute(
            "SELECT i.id, i.duplicate_of, f.rel_path FROM items i JOIN files f "
            "ON f.id = i.file_id WHERE i.duplicate_of IS NOT NULL ORDER BY i.id LIMIT 1"
        ).fetchone()
        fit_rel = conn.execute(
            "SELECT f.rel_path FROM items i JOIN files f ON f.id = i.file_id WHERE i.id = ?",
            (fit_id,),
        ).fetchone()[0]
    fit_path = garmin_dir(get_settings(), "anna") / fit_rel
    assert fit_path.is_file()
    # the copy wins on the map; hiding it hides the activity there (the twin is not drawn)
    update_hidden(db, anna, Target(anna.id, "item", str(lib_id), lib_rel), True)
    by_id = {r["id"]: r for r in rows(db, anna.id)}
    assert by_id[lib_id]["hidden"] and by_id[fit_id]["dup"]

    # "Kopie durch Verknüpfung ersetzen" finds exactly that file and its folder
    folder = lib_rel.rpartition("/")[0]
    assert organise.library_copy(db, anna, fit_id) == (lib_rel, folder)
    assert organise.library_copy(db, anna, lib_id) is None  # not a Garmin activity
    other = users.create_user(db, "bob", PW)
    assert organise.library_copy(db, other, fit_id) is None  # not his

    # delete the copy in the library, as the tree does
    root = get_settings().users_dir / "anna" / "library"
    ops.delete(root, [lib_rel])
    await library.scan(anna.id)
    assert fit_path.is_file()  # the Garmin file is untouched
    by_id = {r["id"]: r for r in rows(db, anna.id)}
    assert lib_id not in by_id
    assert fit_id in by_id and not by_id[fit_id]["dup"] and not by_id[fit_id]["hidden"]
    assert organise.library_copy(db, anna, fit_id) is None  # nothing left to replace
    # and now it can be linked into the copy's folder (no copy needed)
    assert organise.link_garmin(db, anna, [fit_id], folder) == (1, 0)


async def test_garmin_activities_shared_directly(
    db: Database, anna: users.User, services, server: FakeServer
) -> None:
    """A Garmin activity shared one by one: read-only for the grantee, the rest stays private;
    no library folder needed."""
    from app.api.items import load_item
    from app.api.overview import view_scope
    from app.auth import groups as user_groups
    from app.library.organise import Forbidden, Target, update_hidden, update_note
    from app.library.tree import build_tree

    garmin, _ = services
    await connect(garmin, anna)
    await garmin.sync(anna.id)
    bob = users.create_user(db, "bob", PW)
    carl = users.create_user(db, "carl", PW)
    with db.connect() as conn:
        twin, solo, other = (
            conn.execute(
                "SELECT i.id FROM items i JOIN files f ON f.id = i.file_id WHERE "
                f"f.source = 'garmin' AND {'' if has else 'NOT'} EXISTS "
                "(SELECT 1 FROM items d WHERE d.duplicate_of = i.id) "
                f"ORDER BY i.id LIMIT 1 OFFSET {skip}"
            ).fetchone()[0]
            for has, skip in ((True, 0), (False, 0), (False, 1))
        )
        library_item = conn.execute(
            "SELECT i.id FROM items i JOIN files f ON f.id = i.file_id "
            "WHERE f.source = 'library' AND i.owner_id = ? LIMIT 1",
            (anna.id,),
        ).fetchone()[0]

    def seen(user_id: int) -> dict[int, dict]:
        return {r["id"]: r for r in rows(db, user_id)}

    def shared_nodes(user_id: int) -> dict:
        with db.connect() as conn:
            data = build_tree(conn, user_id)
        return {n["id"]: (n, data.targets[n["id"]]) for n in data.shared}

    with db.connect() as conn:
        before = view_scope(conn, bob.id)[1]
    assert not set(seen(bob.id))
    organise.set_garmin_share(db, anna, [solo, twin], "user", bob.id, True)
    with db.connect() as conn:
        assert view_scope(conn, bob.id)[1] != before  # bob's map reloads fully
    bobs = seen(bob.id)
    assert set(bobs) == {solo, twin}  # nothing else of anna's
    assert bobs[solo]["src"] == "library" and bobs[solo]["owner"] == "anna"
    # anna's library copy of the twin is not shared: bob sees (and counts) the activity
    assert not bobs[twin]["dup"] and not bobs[solo]["hidden"]
    item, perm = load_item(bob, solo) or (None, None)
    assert item is not None and perm == "r"
    assert load_item(bob, other) is None and load_item(carl, solo) is None
    with pytest.raises(Forbidden):
        update_note(db, bob, solo, "von Bob")

    # the shared section: the activity itself, for both (read-only for bob)
    node, target = shared_nodes(bob.id)[f"s|g:{solo}"]
    assert node["label"].endswith("· anna") and node["link"] and not node["drag"]
    assert (target.kind, target.perm, target.share_root, target.item_id) == (
        "link", "r", True, solo)  # fmt: skip
    assert shared_nodes(anna.id)[f"s|g:{solo}"][1].perm == "owner"
    with db.connect() as conn:  # marked in anna's Garmin tree
        tree = GarminTree(conn, anna.id)
    group_id = tree._leaf_group(tree.by_id[solo], "time")
    leaves = {n["id"]: n for n in tree.leaf_nodes(group_id or "", "time")}
    assert leaves[f"gi:{solo}"]["shared"] and not leaves.get(f"gi:{other}", {}).get("shared")

    # hiding is per viewer; anna hiding her Garmin activity does not hide it for bob
    update_hidden(db, bob, Target(anna.id, "item", str(solo), ""), True)
    assert seen(bob.id)[solo]["hidden"] and not seen(anna.id)[solo]["hidden"]
    update_hidden(db, bob, Target(anna.id, "item", str(solo), ""), None)
    update_hidden(db, anna, Target(anna.id, "folder", "", ""), True)
    assert not seen(bob.id)[solo]["hidden"]
    update_hidden(db, anna, Target(anna.id, "folder", "", ""), None)

    # only the owner shares, only Garmin activities, never with oneself
    with pytest.raises(Forbidden):
        organise.set_garmin_share(db, bob, [other], "user", carl.id, True)
    with pytest.raises(Forbidden):
        organise.set_garmin_share(db, anna, [library_item], "user", bob.id, True)
    with pytest.raises(ValueError):
        organise.set_garmin_share(db, anna, [other], "user", anna.id, True)

    # through a group
    team = user_groups.create_group(db, "Team")
    user_groups.set_members(db, team, {carl.id})
    organise.set_garmin_share(db, anna, [other], "group", team, True)
    assert set(seen(carl.id)) == {other}
    assert [s.name for s in organise.list_garmin_shares(db, anna.id, other)] == ["Team"]

    # stopped: gone for bob, and its rows go with deleted users/groups
    organise.set_garmin_share(db, anna, [solo, twin], "user", bob.id, False)
    assert not set(seen(bob.id)) and load_item(bob, solo) is None
    assert not shared_nodes(bob.id)
    organise.set_garmin_share(db, anna, [solo], "user", bob.id, True)
    users.delete_user(db, bob.id)
    user_groups.delete_group(db, team)
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) FROM garmin_shares").fetchone()[0] == 0


async def test_equipment_from_garmin(
    db: Database, anna: users.User, services, server: FakeServer
) -> None:
    """Bikes and shoes from Garmin: which activity used which, a bike's style from its rides,
    on the items (own ones only), in the filter's catalogue and in the details; read once a
    day, retired gear only once."""
    garmin, _ = services
    ids = sorted(server.fits)
    server.types.update({ids[0]: "mountain_biking", ids[1]: "mountain_biking"})
    server.gear = [
        {"uuid": "b1", "displayName": "Trailbike", "gearTypeName": "Bike",
         "gearStatusName": "active", "gearMakeName": "Other", "gearModelName": "Unknown"},
        {"uuid": "s1", "customMakeModel": "Pegasus 40", "gearTypeName": "Shoes",
         "gearStatusName": "retired"},
        {"displayName": "ohne uuid"},
        "kaputt",
    ]  # fmt: skip
    server.gear_acts = {"b1": ids[:2], "s1": [ids[2]]}
    await connect(garmin, anna)
    await garmin.sync(anna.id)
    assert server.gear_calls == ["list", "b1", "s1"]
    with db.connect() as conn:
        cat = gg.catalogue(conn, anna.id)
        assert [(g["id"], g["icon"], g["retired"]) for g in cat] == [
            ("b1", "mtb", False), ("s1", "shoe", True)]  # fmt: skip
        item = conn.execute(
            "SELECT i.id FROM items i JOIN files f ON f.id = i.file_id "
            "WHERE f.garmin_activity_id = ?",
            (ids[0],),
        ).fetchone()[0]
        detail = gg.for_item(conn, anna.id, item)
        assert [(g["name"], g["label"]) for g in detail] == [("Trailbike", "Mountainbike")]
        assert gg.for_item(conn, anna.id + 99, item) == []  # someone else: nothing
        _, _, raw = build_payload(conn, anna.id, 0, None)
    assert [g["id"] for g in json.loads(raw)["gear"]] == ["b1", "s1"]
    by_item = {r["id"]: r["gear"] for r in rows(db, anna.id)}
    assert by_item[item] == ["b1"]
    # ... and on the tour's picture (detail "Teilen")
    found = load_item(anna, item)
    assert found is not None
    info = _share_info(anna, found[0], pace=False)
    assert info["gear"] == [{"name": "Trailbike", "label": "Mountainbike", "icon": "mtb"}]
    assert info["stats"][0]["label"] == "Länge" and len(info["stats"]) <= 9
    assert sum(1 for g in by_item.values() if g) >= 3  # (+ library twins of those activities)
    # the next sync on the same day does not ask again; a day later only active gear
    server.gear_calls.clear()
    await garmin.sync(anna.id)
    assert server.gear_calls == []
    with db.transaction() as conn:
        conn.execute(
            "UPDATE garmin_state SET gear_at = gear_at - 2 * 86400 WHERE user_id = ?", (anna.id,)
        )
    server.gear_acts["b1"] = ids[:3]
    await garmin.sync(anna.id)
    assert server.gear_calls == ["list", "b1"]
    after = {r["id"]: r["gear"] for r in rows(db, anna.id)}
    assert sum(1 for g in after.values() if g and "b1" in g) > sum(
        1 for g in by_item.values() if g and "b1" in g)  # fmt: skip


def test_parse_gear_defensively() -> None:
    assert gg.parse_gear(None) == [] and gg.parse_gear({"x": 1}) == []
    g = gg.parse_gear([{"uuid": "x", "gearTypeName": "Running Shoes"}])[0]
    assert g.kind == "shoes" and g.name == "Schuhe"
    assert gg.parse_activities([{"activityId": "12"}, {"activityId": None}, 5]) == [(12, None)]
    assert gg.bike_style(["road_biking", "road_biking", "gravel_cycling"]) == "road"
    assert gg.bike_style([]) == "bike"
    # the real model is the name, the display name a nickname; Garmin's placeholders are dropped
    g = gg.parse_gear([{"uuid": "g", "gearTypeName": "Bike", "displayName": "Gravel",
                        "customMakeModel": "Canyon Grail 7 AW", "gearMakeName": "Unknown Bike",
                        "gearModelName": "Unknown Bike"}])[0]  # fmt: skip
    assert (g.name, g.nickname, g.make, g.model) == ("Canyon Grail 7 AW", "Gravel", None, None)
    assert gg.bike_style(["cycling"] * 5, g.nickname, g.name) == "gravel"  # the name says so
    g = gg.parse_gear([{"uuid": "s", "gearTypeName": "Shoes", "displayName": "Pegasus 40",
                        "gearMakeName": "Nike", "gearModelName": "Pegasus 40"}])[0]  # fmt: skip
    assert (g.name, g.nickname) == ("Nike Pegasus 40", None)  # nothing new in the nickname
