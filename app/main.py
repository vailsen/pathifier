"""Entry point: ``uv run python -m app.main``."""

import logging
import os
import sys

from nicegui import app, core, ui

from app import lifecycle, pwa
from app.api import (
    activities,
    export,
    geocode,
    health,
    immich,
    items,
    overview,
    routing,
    tiles,
    wellness,
)
from app.auth import routes as auth_routes
from app.auth.bootstrap import bootstrap_admin, check_first_start
from app.auth.forward import ForwardAuthMiddleware
from app.backup import get_backup_service
from app.cache_headers import RevalidateCodeMiddleware
from app.config import ConfigError, Settings, get_settings
from app.db import get_db
from app.i18n import LanguageMiddleware, in_language, tr
from app.integrations.garmin_sync import get_garmin_service
from app.integrations.geocode import get_geocoder
from app.integrations.immich_sync import get_immich_service
from app.integrations.overpass import get_stops_client
from app.integrations.weather_sync import get_weather_service
from app.jobs import install_log_buffer
from app.library.service import get_library_service
from app.routing.service import get_routing_service
from app.ui.pages import (  # noqa: F401  (registers pages)
    account,
    admin_routing,
    admin_system,
    admin_users,
    home,
    login,
    plan,
    reset,
    stats,
    vr,
)
from app.ui.theme import STATIC_DIR, setup_theme

log = logging.getLogger("pathifier")


def _keep_pings_short() -> None:
    """NiceGUI derives ping_interval = 0.8 x reconnect_timeout. A long reconnect window must
    not mean a 4-minute keep-alive: Nginx Proxy Manager cuts sockets idle for 60 s. Runs at
    startup because NiceGUI sets its derived values just before the startup handlers."""
    core.sio.eio.ping_interval = 25
    core.sio.eio.ping_timeout = 20


def startup(settings: Settings) -> None:
    install_log_buffer()  # warnings/errors for the admin's system page
    db = get_db()
    applied = db.init()
    if applied:
        log.info("Datenbank migriert: %s", applied)
    bootstrap_admin(db, settings)
    get_library_service().start()
    get_garmin_service().start()
    get_immich_service().start()
    get_backup_service().start()
    get_weather_service().start()
    get_routing_service().start()


async def shutdown() -> None:
    get_backup_service().stop()
    get_routing_service().stop()
    get_weather_service().stop()
    get_immich_service().stop()
    get_garmin_service().stop()
    get_library_service().stop()
    await get_immich_service().client.close()
    await get_geocoder().close()
    await get_stops_client().close()
    await get_weather_service().client.close()
    await get_routing_service().close()


def _checked_settings() -> Settings:
    """The settings, or an exit with one readable line. Whoever sets this up reads it in the
    container log, where no browser tells a language: English unless German is configured."""

    def check() -> Settings:
        settings = get_settings()
        check_first_start(get_db(), settings)
        return settings

    lang = "de" if os.environ.get("PATHIFIER_LANGUAGE", "").strip().lower() == "de" else "en"
    try:
        return in_language(lang, check)
    except ConfigError as e:
        sys.exit(in_language(lang, tr, "Konfigurationsfehler: {0}", e))


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per Immich thumbnail
    settings = _checked_settings()

    setup_theme()
    health.register(app)
    overview.register(app)
    items.register(app)
    export.register(app)
    immich.register(app)
    tiles.register(app)
    geocode.register(app)
    auth_routes.register(app)
    pwa.register(app)
    lifecycle.register(app, settings)
    wellness.register(app)
    activities.register(app)
    routing.register(app)
    app.add_middleware(LanguageMiddleware, default=settings.language)
    app.add_middleware(ForwardAuthMiddleware)
    app.add_middleware(RevalidateCodeMiddleware)
    app.on_startup(_keep_pings_short)
    app.on_startup(lambda: startup(settings))
    app.on_shutdown(shutdown)
    ui.run(
        host=settings.host,
        port=settings.port,
        title="Pathifier",
        favicon=str(STATIC_DIR / "pwa" / "favicon.png"),
        language="de",
        storage_secret=settings.derive_secret("nicegui-storage"),
        reload=False,
        show=False,
        show_welcome_message=False,
        # a phone switching apps (or the installed app in the background) would otherwise
        # come back to a reloaded page; pages really left are freed at once (app/lifecycle.py).
        # The keep-alive is pinned short separately (_keep_pings_short), else proxies cut
        # idle sockets
        reconnect_timeout=settings.reconnect_timeout_s,
    )


# not "__mp_main__": spawned worker processes must not start a second server
if __name__ == "__main__":
    main()
