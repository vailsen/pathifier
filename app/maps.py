"""Map sources: which basemap and elevation model (DEM) a user's maps load.

- ``online`` (default): the style from ``PATHIFIER_MAP_STYLE_URL``; the browser loads tiles
  directly from that provider, no server traffic.
- ``local``: PMTiles extracts in ``$PATHIFIER_DATA_DIR/tiles/``, read by the browser with
  HTTP range requests (``/tiles/...``). Never tiles fetched in bulk from OSM servers.

Files in the tiles directory (all optional):

    basemap.pmtiles       vector basemap in the Protomaps schema (e.g. an extract of
                          build.protomaps.com: ``pmtiles extract ... --bbox=...``)
    basemap.style.json    own MapLibre style instead of the generated Protomaps "light"
                          style; sources may point to ``pmtiles:///tiles/basemap.pmtiles``
    basemap.dark.style.json   the same for dark mode (else the generated "dark" flavor,
                          or with an own light style: that one in dark mode, too)
    terrain.pmtiles       raster DEM (terrarium or mapbox encoding) for 3D, relief, contours
    satellite.pmtiles     raster aerial/satellite imagery (instead of the online imagery)
    fonts/, sprites/      glyphs and sprites for offline labels; otherwise the browser
                          loads them from protomaps.github.io
"""

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from app.config import DEFAULT_ROUTES_ATTRIBUTION, DEFAULT_ROUTES_URL, Settings
from app.i18n import current

SOURCES = {"online": "Online-Karte", "local": "Lokale Karte (PMTiles)"}
PROTOMAPS_ASSETS = "https://protomaps.github.io/basemaps-assets"


@dataclass(frozen=True)
class LocalTiles:
    basemap: bool
    style: bool
    dark_style: bool
    terrain: bool
    satellite: bool
    fonts: bool
    sprites: bool


def local_tiles(settings: Settings) -> LocalTiles:
    d = settings.tiles_dir
    return LocalTiles(
        basemap=(d / "basemap.pmtiles").is_file(),
        style=(d / "basemap.style.json").is_file(),
        dark_style=(d / "basemap.dark.style.json").is_file(),
        terrain=(d / "terrain.pmtiles").is_file(),
        satellite=(d / "satellite.pmtiles").is_file(),
        fonts=(d / "fonts").is_dir(),
        sprites=(d / "sprites").is_dir(),
    )


def get_source(conn: sqlite3.Connection, user_id: int) -> str:
    row = conn.execute("SELECT map_source FROM users WHERE id = ?", (user_id,)).fetchone()
    return row[0] if row and row[0] in SOURCES else "online"


def set_source(conn: sqlite3.Connection, user_id: int, source: str) -> None:
    if source not in SOURCES:
        raise ValueError(source)
    conn.execute("UPDATE users SET map_source = ? WHERE id = ?", (source, user_id))


def _protomaps(settings: Settings, tiles: LocalTiles, flavor: str) -> dict:
    local_sprite = (
        tiles.sprites and (settings.tiles_dir / "sprites" / "v4" / f"{flavor}.json").is_file()
    )
    return {
        "kind": "protomaps",
        "url": "/tiles/basemap.pmtiles",
        "flavor": flavor,
        "lang": current(),
        "glyphs": "/tiles/fonts/{fontstack}/{range}.pbf"
        if tiles.fonts
        else f"{PROTOMAPS_ASSETS}/fonts/{{fontstack}}/{{range}}.pbf",
        "sprite": f"/tiles/sprites/v4/{flavor}"
        if local_sprite or (tiles.sprites and flavor == "light")
        else f"{PROTOMAPS_ASSETS}/sprites/v4/{flavor}",
    }


def map_config(settings: Settings, source: str, theme: str = "app") -> dict:
    """What the browser needs to build its map style (both maps use the same config).
    ``basemap.dark`` is the dark variant (none: always the light one); ``theme`` says when the
    browser takes it: app (whenever the app is dark), light (never) or dark (always)."""
    tiles = local_tiles(settings)
    local = source == "local" and tiles.basemap
    dark: dict | None
    if local and tiles.style:
        basemap: dict = {"kind": "style", "url": "/tiles/basemap.style.json"}
        dark = (
            {"kind": "style", "url": "/tiles/basemap.dark.style.json"} if tiles.dark_style else None
        )
    elif local:
        basemap = _protomaps(settings, tiles, "light")
        dark = _protomaps(settings, tiles, "dark")
    else:
        basemap = {"kind": "style", "url": settings.map_style_url}
        dark = (
            {"kind": "style", "url": settings.map_style_dark_url}
            if settings.map_style_dark_url
            else None
        )
    if dark:
        basemap["dark"] = dark

    dem: dict | None
    if source == "local" and tiles.terrain:
        dem = {"kind": "pmtiles", "url": "/tiles/terrain.pmtiles"}
    elif settings.dem_url:
        dem = {
            "kind": "tiles",
            "tiles": [settings.dem_url],
            "encoding": settings.dem_encoding,
            "maxzoom": settings.dem_maxzoom,
        }
    else:
        dem = None

    # aerial imagery as an alternative base; relief and contours can lie over either base
    satellite: dict | None
    if source == "local" and tiles.satellite:
        satellite = {"kind": "pmtiles", "url": "/tiles/satellite.pmtiles"}
    elif settings.satellite_url:
        satellite = {
            "kind": "tiles",
            "tiles": [settings.satellite_url],
            "attribution": settings.satellite_attribution,
            "maxzoom": settings.satellite_maxzoom,
        }
    else:
        satellite = None
    routes = None
    if settings.routes_url:
        default = settings.routes_url == DEFAULT_ROUTES_URL
        routes = {
            "tiles": settings.routes_url,
            "kinds": ["hiking", "cycling", "mtb"] if "{kind}" in settings.routes_url
            else ["hiking"],
            "attribution": DEFAULT_ROUTES_ATTRIBUTION if default else "",
        }  # fmt: skip
    return {
        "source": "local" if local else "online",
        "theme": theme if theme in ("app", "light", "dark") else "app",
        "routes": routes,
        "basemap": basemap,
        "dem": dem,
        "satellite": satellite,
        "stops": bool(settings.overpass_url),  # map layer "Einkehr" (OSM via Overpass)
    }


def tile_file(settings: Settings, rel: str) -> Path | None:
    """The file below the tiles directory for a ``/tiles/...`` request, or None. Only PMTiles,
    the style, glyphs (.pbf) and sprites (.json/.png) are served; nothing outside the dir."""
    root = settings.tiles_dir.resolve()
    try:
        path = (root / rel).resolve()
        path.relative_to(root)
    except (ValueError, OSError):
        return None
    name = path.name
    allowed = (
        name.endswith(".pmtiles")
        or name == "basemap.style.json"
        or (rel.startswith("fonts/") and name.endswith(".pbf"))
        or (rel.startswith("sprites/") and name.endswith((".json", ".png")))
    )
    return path if allowed and path.is_file() else None
