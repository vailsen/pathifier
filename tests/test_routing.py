"""Route planner R0: BRouter client, map tiles, profiles, RoutingService (all against fakes)."""

import asyncio

import pytest

from app.config import get_settings
from app.db import Database
from app.routing import brouter, profiles, segments
from app.routing.brouter import BRouterClient, RouteError, tile_center, tile_name
from app.routing.segments import SegmentStore, is_newer, parse_listing
from app.routing.service import RoutingConfigError, RoutingService
from tests.brouter_fake import FakeBRouter, FakeSegments

URL = "http://brouter:17777"
A, B = (11.40, 47.26), (11.45, 47.28)


@pytest.fixture
def fake() -> FakeBRouter:
    return FakeBRouter()


@pytest.fixture
def client(fake: FakeBRouter) -> BRouterClient:
    return BRouterClient(URL, transport=fake.transport)


@pytest.fixture
def remote(monkeypatch: pytest.MonkeyPatch) -> FakeSegments:
    f = FakeSegments()
    monkeypatch.setattr(segments, "_transport", f.transport)
    return f


@pytest.fixture
def service(db: Database, fake: FakeBRouter, remote: FakeSegments,
            monkeypatch: pytest.MonkeyPatch) -> RoutingService:  # fmt: skip
    monkeypatch.setattr(brouter, "_transport", fake.transport)
    return RoutingService(db, get_settings())


# ------------------------------------------------------------------ tiles and names


def test_tile_names() -> None:
    assert tile_name(11.4, 47.3) == "E10_N45"
    assert tile_name(5.0, 50.0) == "E5_N50"
    assert tile_name(-3.7, 40.4) == "W5_N40"
    assert tile_name(-58.4, -34.6) == "W60_S35"
    assert tile_center("E10_N45") == (12.5, 47.5)
    assert tile_center("W5_S35") == (-2.5, -32.5)
    assert segments.valid_name("E10_N45") and not segments.valid_name("../etc")


def test_presets_cover_their_countries() -> None:
    for name, (lon, lat) in {"Deutschland": (13.4, 52.5), "Österreich": (16.37, 48.2),
                             "Schweiz": (8.54, 47.37), "Alpen": (7.0, 44.1)}.items():  # fmt: skip
        assert tile_name(lon, lat) in segments.PRESETS[name], name
    assert set(segments.PRESETS["DACH"]) >= set(segments.PRESETS["Deutschland"])


def test_parse_listing() -> None:
    html = ('<a href="E0_N10.rd5">E0_N10.rd5</a>              15-Nov-2026 01:03   12241775\n'
            '<a href="diff/">diff/</a>                       15-Nov-2026 03:14   -\n'
            '<a href="W5_N40.rd5">W5_N40.rd5</a>         14-Nov-2026 01:03   99\n')  # fmt: skip
    tiles = parse_listing(html)
    assert tiles["E0_N10"].size == 12241775 and tiles["W5_N40"].stamp == "14-Nov-2026 01:03"
    assert len(tiles) == 2


def test_is_newer() -> None:
    old = "Sun, 08 Nov 2026 01:03:01 GMT"
    new = segments.Remote(1, "Sun, 15 Nov 2026 01:03:01 GMT")
    assert is_newer(new, old, None)
    assert not is_newer(new, new.stamp, None)
    assert is_newer(segments.Remote(1, None, '"b"'), None, '"a"')


# ------------------------------------------------------------------ BRouter client


async def test_route_parses_geometry_metrics_and_tags(client: BRouterClient,
                                                      fake: FakeBRouter) -> None:  # fmt: skip
    route = await client.route([A, B], "trekking", params={"profile:avoid_unsafe": "1"})
    straight = brouter.distance_m(A, B)
    assert 1.1 * straight < route.length_m < 1.6 * straight
    assert route.coords[0][:2] == A and route.coords[-1][:2] == B
    assert all(c[2] is not None for c in route.coords)
    assert route.ascent_m > 0 and route.time_s > 0 and route.version == "1.7.10"
    assert route.sections and {"highway", "surface"} <= set(route.sections[0].tags)
    assert sum(s.dist_m for s in route.sections) == pytest.approx(route.length_m, abs=5)
    assert route.snap_m == (0.0, 0.0)
    q = fake.requests[-1]
    assert q["lonlats"] == "11.400000,47.260000|11.450000,47.280000"
    assert q["profile"] == "trekking" and q["profile:avoid_unsafe"] == "1"
    await client.close()


async def test_route_errors(client: BRouterClient, fake: FakeBRouter) -> None:
    with pytest.raises(RouteError) as e:
        await client.route([A, (120.0, 47.0)], "trekking")
    assert e.value.kind == "unmapped" and e.value.index == 1 and "E120_N45" in str(e.value)
    with pytest.raises(RouteError) as e:
        await client.route([A, (11.0, -85.0)], "trekking")
    assert e.value.kind == "no_route"
    with pytest.raises(RouteError) as e:
        await client.route([A, B], "nope")
    assert e.value.kind == "profile"
    fake.down = True
    with pytest.raises(RouteError) as e:
        await client.route([A, B], "trekking")
    assert e.value.kind == "unavailable"
    with pytest.raises(ValueError):
        await client.route([A], "trekking")


def test_error_mapping_of_real_brouter_texts() -> None:
    pts = [A, B]
    assert brouter._error(400, "from-position not mapped in existing datafile\n", pts).index == 0
    assert brouter._error(400, "to-position not mapped in existing datafile", pts).index == 1
    assert brouter._error(400, "target island detected for section 0", pts).kind == "no_route"
    assert brouter._error(500, "", pts).kind == "profile"
    assert brouter._error(400, "something odd", pts).kind == "unavailable"


async def test_upload_profile(client: BRouterClient, fake: FakeBRouter) -> None:
    pid = await client.upload_profile("---context:global\nassign x = 1\n")
    assert pid == "custom_1" and "assign x" in fake.uploaded[pid]
    route = await client.route([A, B], pid)
    assert route.length_m > 0
    # a profile that does not compile: BRouter answers with an id and an error - refused
    with pytest.raises(RouteError) as e:
        await client.upload_profile("---context:way\nassign costfactor = andd 1 2\n")
    assert e.value.kind == "profile" and "andd" in str(e.value)


async def test_health(client: BRouterClient, fake: FakeBRouter) -> None:
    h = await brouter.check(client, "E10_N45")
    assert h.ok and h.version == "1.7.10" and h.ms is not None and "Testroute" in h.message
    h = await brouter.check(client, "E120_N45")  # answers, but no data there
    assert h.ok and h.version is None and "Erreichbar" in h.message
    fake.down = True
    h = await brouter.check(client, "E10_N45")
    assert not h.ok


# ------------------------------------------------------------------ profiles


def test_profile_request_params() -> None:
    name, params = profiles.request_params("hike")
    assert name == "hiking-mountain"
    assert params["profile:SAC_scale_limit"] == "2"  # fixed: hiking = up to T2
    assert params["profile:consider_elevation"] == "0"
    name, params = profiles.request_params("bike", {"avoid_unsafe": "TRUE", "bogus": "1",
                                                    "consider_elevation": "maybe"})  # fmt: skip
    assert name == "pathifier-trekking" and profiles.CUSTOM[name] == "trekking"
    assert params == {
        "profile:avoid_unsafe": "1",
        "profile:consider_elevation": "1",
        "profile:smooth_descents": "0",
        "profile:stick_to_cycleroutes": "0",
    }
    # the bundled profile: stock trekking + the switch, which sets the downhill cost factor
    text = profiles.custom_text("pathifier-trekking")
    assert "%smooth_descents%" in text and "assign downhillcostfactor" in text
    assert "---context:way" in text and "---context:node" in text
    # gravel: its own bundled profile too; "Schotter" shows "egal" first but prefers gravel
    name, params = profiles.request_params("gravel")
    assert name == "pathifier-gravel" and profiles.CUSTOM[name] == "gravel"
    assert params["profile:prefer_unpaved_paths"] == "1"
    assert params["profile:smooth_descents"] == "0"
    assert "assign downhillcostfactor" in profiles.custom_text("pathifier-gravel")
    with pytest.raises(profiles.ProfileError):
        profiles.request_params("ski")


def test_profile_types_exist() -> None:
    from app.ingest.types import TYPE_KEYS

    for p in profiles.PROFILES.values():
        assert p.type_key in TYPE_KEYS, p.key


# ------------------------------------------------------------------ segments store


async def test_store_download_replace_delete(tmp_path, remote: FakeSegments) -> None:
    store = SegmentStore(tmp_path / "seg", "https://brouter.de/brouter/segments4/")
    cat = await store.catalogue()
    assert cat["E10_N45"].size == 1500
    seen = []
    meta = await store.download("E10_N45", lambda d, t: seen.append((d, t)))
    assert meta.size == 1500 and meta.stamp == remote.last_modified
    assert seen[-1] == (1500, 1500)
    assert store.local()["E10_N45"].size == 1500
    assert not list((tmp_path / "seg").glob("*.part"))
    remote.fail.add("E5_N45")
    with pytest.raises(segments.SegmentError):
        await store.download("E5_N45")
    assert "E5_N45" not in store.local() and not list((tmp_path / "seg").glob("*.part"))
    with pytest.raises(segments.SegmentError):
        await store.download("../../evil")
    assert store.delete("E10_N45") and not store.local()


# ------------------------------------------------------------------ service


async def test_service_setup_flow(service: RoutingService, remote: FakeSegments) -> None:
    cfg = service.config()
    assert not cfg.enabled and cfg.brouter_url is None and cfg.tiles == ()
    assert not service.enabled()
    assert service.status_line() == ("off", "nicht eingerichtet")
    with pytest.raises(RoutingConfigError, match="Adresse"):
        service.set_enabled(True)

    assert service.set_url("brouter:17777/") == URL  # scheme added, slash dropped
    with pytest.raises(RoutingConfigError, match="Verbindung"):
        service.set_enabled(True)
    assert (await service.check()).ok
    with pytest.raises(RoutingConfigError, match="Region"):
        service.set_enabled(True)

    service.set_tiles(["E10_N45", "E5_N45", "bogus", "E10_N45"])
    assert service.config().tiles == ("E10_N45", "E5_N45")
    assert await service.sync_tiles() == (2, 0)
    assert sorted(remote.downloads) == ["E10_N45", "E5_N45"]
    states = {t.name: t for t in service.tile_states()}
    assert states["E10_N45"].loaded and states["E10_N45"].last_modified == remote.last_modified
    assert await service.sync_tiles() == (0, 0)  # nothing missing

    service.set_enabled(True)
    assert service.enabled()
    assert service.status_line() == ("ok", "freigeschaltet · 2 Regionen")
    service.set_url("")  # no address: off again
    assert not service.enabled() and not service.config().enabled
    await service.close()


async def test_service_weekly_update_and_failures(service: RoutingService,
                                                  remote: FakeSegments) -> None:  # fmt: skip
    service.set_tiles(["E10_N45"])
    await service.sync_tiles()
    assert await service.sync_tiles(check_updates=True) == (0, 0)  # unchanged
    remote.last_modified = "Sun, 22 Nov 2026 01:03:01 GMT"
    assert await service.sync_tiles(check_updates=True) == (1, 0)
    assert remote.downloads == ["E10_N45", "E10_N45"]

    service.set_tiles(["E10_N45", "E5_N45"])
    remote.fail.add("E5_N45")
    assert await service.sync_tiles() == (0, 1)
    state = {t.name: t for t in service.tile_states()}["E5_N45"]
    assert not state.loaded and state.selected and "503" in state.error

    from app.jobs import jobs

    assert jobs.history[0].kind == "routing" and jobs.history[0].ok is False
    service.remove_tile("E10_N45")
    assert "E10_N45" not in service.store.local()
    assert service.config().tiles == ("E5_N45",)


# ------------------------------------------------------------------ admin page


@pytest.fixture
def fakes(monkeypatch: pytest.MonkeyPatch) -> tuple[FakeBRouter, FakeSegments]:
    """Before ``user``: the app's services pick the transports up when they are used."""
    b, s = FakeBRouter(), FakeSegments()
    monkeypatch.setattr(brouter, "_transport", b.transport)
    monkeypatch.setattr(segments, "_transport", s.transport)
    return b, s


async def test_admin_page_setup_flow(fakes, user) -> None:
    from app.routing.service import get_routing_service
    from tests.test_api import logged_in

    _, remote = fakes
    await logged_in(user)
    await user.open("/admin/routing")
    await user.should_see("BRouter-Adresse")
    assert user.find("routing-url").elements.pop().value == "http://brouter:17777"
    await user.should_see("Erst die BRouter-Adresse eintragen.")
    user.find("routing-url").clear().type("brouter:17777")
    user.find("routing-check").click()
    await user.should_see("Testroute", retries=30)
    assert get_routing_service().config().brouter_url == URL
    await user.should_see("Erst mindestens eine Region laden.")

    user.find("routing-preset-Schweiz").click()
    await user.should_see("noch nicht geladen")
    user.find("routing-sync").click()
    await user.should_see("Kartendaten werden geladen.")
    for _ in range(50):
        if len(get_routing_service().store.local()) == 2:
            break
        await asyncio.sleep(0.05)
    assert sorted(remote.downloads) == ["E10_N45", "E5_N45"]
    await user.should_see("geladen (Stand", retries=60)

    user.find("routing-enable").click()
    await user.should_see("Alle Benutzer sehen den Planer.", retries=30)
    assert get_routing_service().enabled()

    user.find("routing-remove-E5_N45").click()
    user.find("routing-remove-ok").click()
    await user.should_not_see("routing-tile-E5_N45", retries=30)
    assert list(get_routing_service().store.local()) == ["E10_N45"]


async def test_admin_page_is_admin_only(fakes, user) -> None:
    from app.auth import users
    from app.db import get_db
    from tests.test_ui import login

    users.create_user(get_db(), "bob", "bob-password-1")
    await login(user, "bob", "bob-password-1")
    await user.should_see("Bibliothek", retries=30)
    await user.open("/admin/routing")
    await user.should_not_see("BRouter-Adresse")


async def test_profile_params_are_accepted_by_brouter(client: BRouterClient) -> None:
    """BRouter takes only numbers for profile:<var> (the fake refuses the rest like it)."""
    for key in profiles.PROFILES:
        for options in ({}, {p.var: p.choices[-1][0] for p in profiles.get(key).params}):
            name, params = profiles.request_params(key, options)
            assert all(v.replace(".", "").isdigit() for v in params.values()), params
            if name in profiles.CUSTOM:  # our own: uploaded first (the service does that)
                name = await client.upload_profile(profiles.custom_text(name))
            assert (await client.route([A, B], name, params=params)).length_m > 0
    with pytest.raises(RouteError) as e:
        await client.route([A, B], "trekking", params={"profile:avoid_unsafe": "true"})
    assert e.value.kind == "profile"
