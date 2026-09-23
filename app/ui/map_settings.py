"""Map card on the account page: online or local (PMTiles) map, plus where 3D/relief come from."""

from urllib.parse import urlsplit

from nicegui import events, ui

from app import maps
from app.auth.users import User
from app.config import get_settings
from app.db import get_db


def map_card(user: User) -> None:
    settings = get_settings()
    tiles = maps.local_tiles(settings)
    with get_db().connect() as conn:
        current = maps.get_source(conn, user.id)
    online_host = urlsplit(settings.map_style_url).netloc or settings.map_style_url

    with ui.card().classes("w-full p-5 gap-3").props("flat bordered"):
        with ui.row().classes("w-full items-center gap-2 no-wrap"):
            ui.icon("map", size="sm", color="primary")
            ui.label("Karte").classes("text-lg font-medium")
        options = {"online": f"Online-Karte ({online_host})"}
        if tiles.basemap:
            options["local"] = "Lokale Karte vom Server (PMTiles)"

        def change(e: events.ValueChangeEventArguments) -> None:
            with get_db().connect() as conn:
                maps.set_source(conn, user.id, e.value)
            ui.notify("Gespeichert – gilt beim nächsten Öffnen der Karte.", type="positive")
            render_dem(e.value)

        ui.radio(options, value=current if current in options else "online", on_change=change).mark(
            "map-source"
        )
        ui.label(
            "Online lädt der Browser die Kacheln direkt vom Anbieter – ohne Umweg über den Server. "
            "Die lokale Karte kommt ohne Drittanbieter aus, belastet aber den Upload des Servers."
        ).classes("text-sm pf-muted")
        if not tiles.basemap:
            hint = "Eine lokale Karte ist noch nicht eingerichtet."
            if user.is_admin:
                hint += (
                    " Dafür eine Protomaps-PMTiles-Datei als basemap.pmtiles "
                    f"nach {settings.tiles_dir} legen."
                )
            ui.label(hint).classes("text-sm pf-muted").mark("map-local-missing")
        dem_label = ui.label().classes("text-sm").mark("map-dem")

        def render_dem(source: str) -> None:
            if source == "local" and tiles.terrain:
                dem_label.text = "3D und Relief: Höhenmodell vom Server (terrain.pmtiles)"
            elif settings.dem_url:
                host = urlsplit(settings.dem_url).netloc or settings.dem_url
                dem_label.text = f"3D und Relief: Höhenmodell online ({host})"
            else:
                dem_label.text = "3D und Relief: kein Höhenmodell eingerichtet"

        render_dem(current)
