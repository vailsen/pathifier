"""Entry point: ``uv run python -m app.main``."""

import logging
import sys

from nicegui import app, ui

from app.api import export, geocode, health, immich, items, overview, tiles
from app.auth import routes as auth_routes
from app.auth.bootstrap import bootstrap_admin
from app.auth.forward import ForwardAuthMiddleware
from app.backup import get_backup_service
from app.config import ConfigError, Settings, get_settings
from app.db import get_db
from app.integrations.garmin_sync import get_garmin_service
from app.integrations.geocode import get_geocoder
from app.integrations.immich_sync import get_immich_service
from app.jobs import install_log_buffer
from app.library.service import get_library_service
from app.ui.pages import (  # noqa: F401  (registers pages)
    account,
    admin_system,
    admin_users,
    home,
    login,
    stats,
)
from app.ui.theme import setup_theme

log = logging.getLogger("pathifier")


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


async def shutdown() -> None:
    get_backup_service().stop()
    get_immich_service().stop()
    get_garmin_service().stop()
    get_library_service().stop()
    await get_immich_service().client.close()
    await get_geocoder().close()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per Immich thumbnail
    try:
        settings = get_settings()
    except ConfigError as e:
        sys.exit(f"Konfigurationsfehler: {e}")

    setup_theme()
    health.register(app)
    overview.register(app)
    items.register(app)
    export.register(app)
    immich.register(app)
    tiles.register(app)
    geocode.register(app)
    auth_routes.register(app)
    app.add_middleware(ForwardAuthMiddleware)
    app.on_startup(lambda: startup(settings))
    app.on_shutdown(shutdown)
    ui.run(
        host=settings.host,
        port=settings.port,
        title="Pathifier",
        favicon="🧭",
        language="de",
        storage_secret=settings.derive_secret("nicegui-storage"),
        reload=False,
        show=False,
        show_welcome_message=False,
        # default 3 s: a phone switching apps briefly would come back to a reloaded page
        # (and lose its client-side filters); slow 3D rendering can stall that long too
        reconnect_timeout=20,
    )


# not "__mp_main__": spawned worker processes must not start a second server
if __name__ == "__main__":
    main()
