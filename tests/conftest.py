import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from app.config import get_settings
from app.db import Database, get_db
from app.library.service import get_library_service

# the JS tests run the browser modules with their "/static/…" imports
os.environ["NODE_OPTIONS"] = f"--import={(Path(__file__).parent / 'js/register.mjs').as_uri()}"

ADMIN_USER = "admin"
ADMIN_PASSWORD = "admin-secret-123"


@pytest.fixture(autouse=True)
def pathifier_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Every test gets its own data dir and a fresh settings/DB cache."""
    data_dir = tmp_path / "data"
    monkeypatch.setenv("PATHIFIER_DATA_DIR", str(data_dir))
    monkeypatch.setenv("PATHIFIER_SECRET_KEY", "test-secret-key-" + "x" * 32)
    monkeypatch.setenv("PATHIFIER_ADMIN_USER", ADMIN_USER)
    monkeypatch.setenv("PATHIFIER_ADMIN_PASSWORD", ADMIN_PASSWORD)
    # tests trigger scans explicitly; no watcher/poller in the background
    monkeypatch.setenv("PATHIFIER_WATCH", "false")
    monkeypatch.setenv("PATHIFIER_RESCAN_INTERVAL", "0")
    monkeypatch.setenv("PATHIFIER_WORKERS", "1")
    monkeypatch.setenv("PATHIFIER_GARMIN_SYNC_INTERVAL", "0")
    monkeypatch.setenv("PATHIFIER_GARMIN_DOWNLOAD_DELAY_MS", "0")
    monkeypatch.setenv("PATHIFIER_IMMICH_SYNC_INTERVAL", "0")
    monkeypatch.setenv("PATHIFIER_BACKUP_INTERVAL", "0")
    monkeypatch.setenv("PATHIFIER_ROUTING_CHECK_INTERVAL", "0")
    for key in (
        "PATHIFIER_AUTH_MODE",
        "PATHIFIER_TRUSTED_PROXIES",
        "PATHIFIER_BACKUP_DIR",
        "PATHIFIER_GEOCODER",
        "PATHIFIER_OVERPASS_URL",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.delenv("PATHIFIER_IMMICH_URL", raising=False)
    _clear_caches()
    yield data_dir
    _clear_caches()


def _clear_caches() -> None:
    from app.auth.secrets import _fernet

    _fernet.cache_clear()
    get_settings.cache_clear()
    get_db.cache_clear()
    if get_library_service.cache_info().currsize:
        get_library_service().stop()
    get_library_service.cache_clear()
    from app.integrations.garmin_sync import get_garmin_service

    if get_garmin_service.cache_info().currsize:
        get_garmin_service().stop()
    get_garmin_service.cache_clear()
    from app.integrations.immich_sync import get_immich_service

    if get_immich_service.cache_info().currsize:
        get_immich_service().stop()
    get_immich_service.cache_clear()
    from app.backup import get_backup_service
    from app.jobs import jobs, log_buffer

    jobs.running.clear()
    jobs.history.clear()
    log_buffer.lines.clear()

    if get_backup_service.cache_info().currsize:
        get_backup_service().stop()
    get_backup_service.cache_clear()
    from app.integrations.geocode import get_geocoder

    get_geocoder.cache_clear()
    from app.integrations.overpass import get_stops_client

    get_stops_client.cache_clear()
    from app.routing.personal import get_personal
    from app.routing.service import get_routing_service

    get_personal.cache_clear()
    from app.routing.genjobs import get_generator_jobs

    get_generator_jobs.cache_clear()

    if get_routing_service.cache_info().currsize:
        get_routing_service().stop()
    get_routing_service.cache_clear()


@pytest.fixture
def db() -> Database:
    database = get_db()
    database.init()
    return database
