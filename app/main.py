"""Entry point: ``uv run python -m app.main``."""

import logging
import sys

from nicegui import app, ui

from app.api import health
from app.auth.bootstrap import bootstrap_admin
from app.config import ConfigError, Settings, get_settings
from app.db import get_db
from app.ui.pages import account, admin_users, home, login  # noqa: F401  (registers pages)
from app.ui.theme import setup_theme

log = logging.getLogger("pathifier")


def startup(settings: Settings) -> None:
    db = get_db()
    applied = db.init()
    if applied:
        log.info("Datenbank migriert: %s", applied)
    bootstrap_admin(db, settings)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    try:
        settings = get_settings()
    except ConfigError as e:
        sys.exit(f"Konfigurationsfehler: {e}")

    setup_theme()
    health.register(app)
    app.on_startup(lambda: startup(settings))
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
    )


if __name__ in {"__main__", "__mp_main__"}:
    main()
