from pathlib import Path

import pytest
from nicegui import ElementFilter
from nicegui.testing import User

from app import maps
from app.auth import users
from app.config import (
    DEFAULT_DEM_URL,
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
    assert cfg["basemap"] == {"kind": "style", "url": settings.map_style_url}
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
