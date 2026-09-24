"""Entry point: ``uv run python -m app.main``."""

import logging
import sys

from nicegui import app, ui

from app.api import export, health, immich, items, overview, tiles
from app.auth.bootstrap import bootstrap_admin
from app.config import ConfigError, Settings, get_settings
from app.db import get_db
from app.integrations.garmin_sync import get_garmin_service
from app.integrations.immich_sync import get_immich_service
from app.library.service import get_library_service
from app.ui.pages import account, admin_users, home, login, stats  # noqa: F401  (registers pages)
from app.ui.theme import setup_theme

log = logging.getLogger("pathifier")


def startup(settings: Settings) -> None:
    db = get_db()
    applied = db.init()
    if applied:
        log.info("Datenbank migriert: %s", applied)
    bootstrap_admin(db, settings)
    get_library_service().start()
    get_garmin_service().start()
    get_immich_service().start()


async def shutdown() -> None:
    get_immich_service().stop()
    get_garmin_service().stop()
    get_library_service().stop()
    await get_immich_service().client.close()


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
