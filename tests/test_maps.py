from pathlib import Path

import pytest
from nicegui import ElementFilter
from nicegui.testing import User

from app import maps, prefs
from app.auth import users
from app.config import (
    DEFAULT_DEM_URL,
    DEFAULT_MAP_STYLE_DARK,
    DEFAULT_SATELLITE_URL,
    ConfigError,
    get_settings,
    load_settings,
)
from app.db import get_db
from app.ui.components.map import OverviewMap
from tests.test_api import logged_in
from tests.tiles_fake import make_basemap, make_imagery, make_terrain

BBOX = (10.5, 51.8, 10.6, 51.9)


@pytest.fixture
def tiles_dir() -> Path:
    d = get_settings().tiles_dir
    make_basemap(d / "basemap.pmtiles", BBOX, maxzoom=6)
    return d


def test_dem_settings() -> None:
    env = {"PATHIFIER_SECRET_KEY": "x" * 40}
    s = load_settings(env)
    assert s.dem_url == DEFAULT_DEM_URL and s.dem_encoding == "terrarium" and s.dem_maxzoom == 15
    assert load_settings({**env, "PATHIFIER_DEM_URL": ""}).dem_url is None
    assert load_settings({**env, "PATHIFIER_DEM_ENCODING": "Mapbox"}).dem_encoding == "mapbox"
    with pytest.raises(ConfigError):
        load_settings({**env, "PATHIFIER_DEM_ENCODING": "lerc"})


def test_satellite_settings() -> None:
    env = {"PATHIFIER_SECRET_KEY": "x" * 40}
    s = load_settings(env)
    assert s.satellite_url == DEFAULT_SATELLITE_URL and "Esri" in s.satellite_attribution
    assert load_settings({**env, "PATHIFIER_SATELLITE_URL": ""}).satellite_url is None
    own = load_settings({**env, "PATHIFIER_SATELLITE_URL": "https://img.example/{z}/{x}/{y}.jpg",
                         "PATHIFIER_SATELLITE_MAXZOOM": "17"})  # fmt: skip
    assert own.satellite_attribution == "" and own.satellite_maxzoom == 17
    cfg = maps.map_config(own, "online")
    assert cfg["satellite"] == {"kind": "tiles", "tiles": ["https://img.example/{z}/{x}/{y}.jpg"],
                                "attribution": "", "maxzoom": 17}  # fmt: skip
    from dataclasses import replace

    assert maps.map_config(replace(own, satellite_url=None), "online")["satellite"] is None


def test_map_config_online_by_default() -> None:
    settings = get_settings()
    cfg = maps.map_config(settings, "online")
    assert cfg["source"] == "online"
    assert cfg["basemap"] == {
        "kind": "style", "url": settings.map_style_url,
        "dark": {"kind": "style", "url": DEFAULT_MAP_STYLE_DARK},  # the provider's dark style
    }  # fmt: skip
    assert cfg["dem"]["kind"] == "tiles" and cfg["dem"]["tiles"] == [DEFAULT_DEM_URL]
    # "local" without an extract falls back to the online map
    assert maps.map_config(settings, "local")["source"] == "online"


def test_map_config_local(tiles_dir: Path) -> None:
    settings = get_settings()
    cfg = maps.map_config(settings, "local")
    assert cfg["source"] == "local"
    b = cfg["basemap"]
    assert b["kind"] == "protomaps" and b["url"] == "/tiles/basemap.pmtiles"
    assert b["glyphs"].startswith("https://protomaps.github.io/")  # no local fonts yet
    assert cfg["dem"]["kind"] == "tiles"  # no local terrain: online DEM

    (tiles_dir / "fonts" / "Noto Sans Regular").mkdir(parents=True)
    make_terrain(tiles_dir / "terrain.pmtiles", BBOX, maxzoom=3)
    cfg = maps.map_config(settings, "local")
    assert cfg["basemap"]["glyphs"] == "/tiles/fonts/{fontstack}/{range}.pbf"
    assert cfg["dem"] == {"kind": "pmtiles", "url": "/tiles/terrain.pmtiles"}
    # online users keep the online map and DEM, even with local files present
    assert maps.map_config(settings, "online")["dem"]["kind"] == "tiles"
    assert maps.map_config(settings, "local")["satellite"]["kind"] == "tiles"  # online imagery
    make_imagery(tiles_dir / "satellite.pmtiles", BBOX, maxzoom=2)
    assert maps.map_config(settings, "local")["satellite"] == {
        "kind": "pmtiles", "url": "/tiles/satellite.pmtiles",
    }  # fmt: skip

    (tiles_dir / "basemap.style.json").write_text("{}")
    assert maps.map_config(settings, "local")["basemap"] == {
        "kind": "style", "url": "/tiles/basemap.style.json",
    }  # fmt: skip


def test_tile_file_only_serves_tiles(tiles_dir: Path) -> None:
    settings = get_settings()
    (tiles_dir / "notes.txt").write_text("x")
    (tiles_dir / "fonts" / "Noto Sans Regular").mkdir(parents=True)
    (tiles_dir / "fonts" / "Noto Sans Regular" / "0-255.pbf").write_bytes(b"\x00")
    assert maps.tile_file(settings, "basemap.pmtiles") == (tiles_dir / "basemap.pmtiles").resolve()
    assert maps.tile_file(settings, "fonts/Noto Sans Regular/0-255.pbf") is not None
    for bad in ("notes.txt", "../index.sqlite", "../../etc/passwd", "missing.pmtiles",
                "fonts/../notes.txt", "/etc/passwd"):  # fmt: skip
        assert maps.tile_file(settings, bad) is None, bad


async def test_tiles_route_serves_ranges(user: User, tiles_dir: Path) -> None:
    await user.open("/login")
    assert (await user.http_client.get("/tiles/basemap.pmtiles")).status_code == 401
    await logged_in(user)
    data = (tiles_dir / "basemap.pmtiles").read_bytes()
    r = await user.http_client.get(
        "/tiles/basemap.pmtiles", headers={"Range": "bytes=0-126", "Accept-Encoding": "gzip"}
    )
    assert r.status_code == 206 and r.content == data[:127] and r.content.startswith(b"PMTiles")
    assert r.headers["content-range"] == f"bytes 0-126/{len(data)}"
    assert "content-encoding" not in r.headers  # range responses are never compressed
    assert r.headers["accept-ranges"] == "bytes" and "etag" in r.headers
    r = await user.http_client.get("/tiles/basemap.pmtiles", headers={"Range": "bytes=127-200"})
    assert r.content == data[127:201]
    assert (await user.http_client.get("/tiles/..%2Findex.sqlite")).status_code == 404


async def test_choose_local_map_on_account_page(user: User, tiles_dir: Path) -> None:
    await logged_in(user)
    with user:
        [overview] = list(ElementFilter(kind=OverviewMap))
    assert overview.props["mapConfig"]["source"] == "online"

    await user.open("/account")
    await user.should_see("Lokale Karte vom Server (PMTiles)")
    await user.should_see("3D und Relief: Höhenmodell online (s3.amazonaws.com)")
    user.find("Lokale Karte vom Server (PMTiles)").click()
    await user.should_see("Gespeichert – gilt beim nächsten Öffnen der Karte.")
    admin = users.list_users(get_db())[0]
    with get_db().connect() as conn:
        assert maps.get_source(conn, admin.id) == "local"

    await user.open("/")
    await user.should_see("Bibliothek", retries=30)
    with user:
        [overview] = list(ElementFilter(kind=OverviewMap))
    assert overview.props["mapConfig"]["basemap"]["kind"] == "protomaps"


async def test_no_local_map_hint_for_admin(user: User) -> None:
    await logged_in(user)
    await user.open("/account")
    await user.should_see("map-local-missing")
    await user.should_see(str(get_settings().tiles_dir), retries=5)


def test_dark_basemaps(tiles_dir: Path) -> None:
    """Dark mode: the online provider's dark style, Protomaps' "dark" flavor locally; an own
    online style has no known dark twin (unless configured), and the user may keep it light."""
    env = {"PATHIFIER_SECRET_KEY": "x" * 40}
    own = load_settings({**env, "PATHIFIER_MAP_STYLE_URL": "https://maps.example/style.json"})
    assert "dark" not in maps.map_config(own, "online")["basemap"]
    both = load_settings({
        **env, "PATHIFIER_MAP_STYLE_URL": "https://maps.example/style.json",
        "PATHIFIER_MAP_STYLE_DARK_URL": "https://maps.example/dark.json",
    })  # fmt: skip
    assert (
        maps.map_config(both, "online")["basemap"]["dark"]["url"]
        == "https://maps.example/dark.json"
    )
    assert maps.map_config(both, "online", "light")["theme"] == "light"
    assert maps.map_config(both, "online", "odd")["theme"] == "app"

    settings = get_settings()
    dark = maps.map_config(settings, "local")["basemap"]["dark"]
    assert dark["kind"] == "protomaps" and dark["flavor"] == "dark"
    assert dark["sprite"].endswith("/sprites/v4/dark")
    # an own local style: dark only with its own dark file
    (tiles_dir / "basemap.style.json").write_text("{}")
    assert "dark" not in maps.map_config(settings, "local")["basemap"]
    (tiles_dir / "basemap.dark.style.json").write_text("{}")
    assert (
        maps.map_config(settings, "local")["basemap"]["dark"]["url"]
        == "/tiles/basemap.dark.style.json"
    )


async def test_theme_on_account_page(user: User) -> None:
    await logged_in(user)
    admin = users.list_users(get_db())[0]
    with get_db().connect() as conn:
        assert prefs.theme(conn, admin.id) == "light" and prefs.map_theme(conn, admin.id) == "app"
    await user.open("/account")
    await user.should_see("Darstellung")
    with user:
        [toggle] = [e for e in ElementFilter(marker="theme")]
    toggle.value = "dark"
    with get_db().connect() as conn:
        assert prefs.theme(conn, admin.id) == "dark"
    with user:
        assert ui_dark_mode(user) is True  # the open page follows at once
    # the map's look is its own choice: a light map in the dark app
    with user:
        [map_toggle] = [e for e in ElementFilter(marker="map-theme")]
    assert map_toggle.value == "app"
    map_toggle.value = "light"
    with get_db().connect() as conn:
        assert prefs.map_theme(conn, admin.id) == "light"
        prefs.set_theme(conn, admin.id, "nonsense")  # ignored
        prefs.set_map_theme(conn, admin.id, "nonsense")
        assert prefs.theme(conn, admin.id) == "dark" and prefs.map_theme(conn, admin.id) == "light"
    await user.open("/")
    await user.should_see("Bibliothek", retries=30)
    with user:
        [overview] = list(ElementFilter(kind=OverviewMap))
        assert ui_dark_mode(user) is True
    cfg = overview.props["mapConfig"]
    assert cfg["theme"] == "light" and cfg["basemap"]["dark"]  # the browser keeps it light


def test_map_theme_from_the_old_switch(db) -> None:
    """Before: "dark_map: false" = a light map in dark mode - now the map style "light"."""
    owner = users.create_user(db, "owner", "password-1234")
    with db.transaction() as conn:
        prefs.set_pref(conn, owner.id, "dark_map", False)
        assert prefs.map_theme(conn, owner.id) == "light"
        prefs.set_map_theme(conn, owner.id, "dark")
        assert prefs.map_theme(conn, owner.id) == "dark"


def ui_dark_mode(user: User) -> bool | None:
    from nicegui import ui

    [dark] = list(ElementFilter(kind=ui.dark_mode))
    return dark.value
