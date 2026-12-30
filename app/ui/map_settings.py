"""Map card on the account page: online or local (PMTiles) map, plus where 3D/relief come from."""

from urllib.parse import urlsplit

from nicegui import events, ui

from app import maps, prefs
from app.auth.users import User
from app.config import get_settings
from app.db import get_db
from app.i18n import tr


def map_card(user: User) -> None:
    settings = get_settings()
    tiles = maps.local_tiles(settings)
    with get_db().connect() as conn:
        current = maps.get_source(conn, user.id)
    online_host = urlsplit(settings.map_style_url).netloc or settings.map_style_url

    with ui.card().classes("w-full p-5 gap-3").props("flat bordered"):
        with ui.row().classes("w-full items-center gap-2 no-wrap"):
            ui.icon("map", size="sm", color="primary")
            ui.label(tr("Karte")).classes("text-lg font-medium")
        options = {"online": tr("Online-Karte ({0})", online_host)}
        if tiles.basemap:
            options["local"] = tr("Lokale Karte vom Server (PMTiles)")

        def change(e: events.ValueChangeEventArguments) -> None:
            with get_db().connect() as conn:
                maps.set_source(conn, user.id, e.value)
            ui.notify(tr("Gespeichert – gilt beim nächsten Öffnen der Karte."), type="positive")
            render_dem(e.value)

        ui.radio(options, value=current if current in options else "online", on_change=change).mark(
            "map-source"
        )
        ui.label(
            tr(
                "Online lädt der Browser die Kacheln direkt vom Anbieter – ohne Umweg über den "
                "Server. "
                "Die lokale Karte kommt ohne Drittanbieter aus, belastet aber den Upload des "
                "Servers."
            )
        ).classes("text-sm pf-muted")
        if not tiles.basemap:
            hint = tr("Eine lokale Karte ist noch nicht eingerichtet.")
            if user.is_admin:
                hint += tr(
                    " Dafür eine Protomaps-PMTiles-Datei als basemap.pmtiles nach {0} legen.",
                    settings.tiles_dir,
                )
            ui.label(hint).classes("text-sm pf-muted").mark("map-local-missing")
        dem_label = ui.label().classes("text-sm").mark("map-dem")

        def render_dem(source: str) -> None:
            if source == "local" and tiles.terrain:
                dem_label.text = tr("3D und Relief: Höhenmodell vom Server (terrain.pmtiles)")
            elif settings.dem_url:
                host = urlsplit(settings.dem_url).netloc or settings.dem_url
                dem_label.text = tr("3D und Relief: Höhenmodell online ({0})", host)
            else:
                dem_label.text = tr("3D und Relief: kein Höhenmodell eingerichtet")

        render_dem(current)
        _style_setting(user)
        _geocoder_setting(user)


STYLE_OPTIONS = {"app": "Wie die App", "light": "Hell", "dark": "Dunkel"}


def _style_setting(user: User) -> None:
    """The basemap's look on its own (a light map in a dark app, or the other way round)."""
    settings = get_settings()
    with get_db().connect() as conn:
        current = prefs.map_theme(conn, user.id)
        source = maps.get_source(conn, user.id)
    ui.separator().classes("my-1")
    ui.label(tr("Kartenstil")).classes("text-sm font-medium")

    def change(e: events.ValueChangeEventArguments) -> None:
        with get_db().transaction() as conn:
            prefs.set_map_theme(conn, user.id, e.value)
        ui.notify(tr("Gespeichert – gilt beim nächsten Öffnen der Karte."), type="positive")

    ui.toggle({k: tr(v) for k, v in STYLE_OPTIONS.items()}, value=current, on_change=change).props(
        "no-caps unelevated rounded toggle-color=primary"
    ).mark("map-theme")
    ui.label(
        tr(
            "„Wie die App“ folgt Hell/Dunkel unter „Darstellung“. Gilt für alle Karten; "
            "Satellit und „Einfarbig“ bleiben wählbar."
        )
    ).classes("text-sm pf-muted")
    if "dark" not in maps.map_config(settings, source)["basemap"]:
        ui.label(tr("Für diese Karte gibt es keine dunkle Variante – sie bleibt hell.")).classes(
            "text-sm pf-muted"
        ).mark("map-no-dark")


def _geocoder_setting(user: User) -> None:
    settings = get_settings()
    ui.separator().classes("my-1")
    ui.label(tr("Ortssuche")).classes("text-sm font-medium")
    if settings.geocoder == "off":
        ui.label(tr("Die Ortssuche ist auf diesem Server abgeschaltet.")).classes(
            "text-sm pf-muted"
        )
        return
    with get_db().connect() as conn:
        current = prefs.geocoder(conn, user.id, settings)

    def change(e: events.ValueChangeEventArguments) -> None:
        with get_db().connect() as conn:
            prefs.set_pref(conn, user.id, "geocoder", e.value)
        ui.notify(tr("Gespeichert – gilt beim nächsten Öffnen der Karte."), type="positive")

    ui.radio(
        {"photon": tr("Photon – Vorschläge schon beim Tippen (Standard)"),
         "nominatim": tr("OpenStreetMap Nominatim – Suche mit Enter")},
        value=current, on_change=change,
    ).mark("geocoder")  # fmt: skip
    ui.label(
        tr(
            "Beide durchsuchen OpenStreetMap. Die Anfragen laufen über diesen Server; fällt der "
            "gewählte Dienst aus, springt beim Suchen mit Enter der andere ein."
        )
    ).classes("text-sm pf-muted")
