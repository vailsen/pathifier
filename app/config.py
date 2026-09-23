"""Settings from environment variables (``PATHIFIER_*``). Defaults live here only."""

import hashlib
import hmac
import os
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

MIN_SECRET_KEY_LENGTH = 32
DEFAULT_MAP_STYLE = "https://tiles.openfreemap.org/styles/liberty"
# AWS Open Data "Terrain Tiles" (Mapzen), loaded by the browser on demand
DEFAULT_DEM_URL = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"
DEM_ENCODINGS = ("terrarium", "mapbox")


class ConfigError(RuntimeError):
    """Raised when the environment does not describe a valid configuration."""


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    secret_key: str
    host: str = "0.0.0.0"
    port: int = 8080
    admin_user: str | None = None
    admin_password: str | None = None
    watch: bool = True
    rescan_interval_s: int = 300
    workers: int = 2
    map_style_url: str = DEFAULT_MAP_STYLE
    max_upload_mb: int = 200
    overview_tolerance_m: float = 10.0
    garmin_sync_interval_s: int = 6 * 3600
    garmin_download_delay_s: float = 1.0
    immich_url: str | None = None
    immich_sync_interval_s: int = 900
    dem_url: str | None = DEFAULT_DEM_URL
    dem_encoding: str = "terrarium"
    dem_maxzoom: int = 15

    @property
    def db_path(self) -> Path:
        return self.data_dir / "index.sqlite"

    @property
    def users_dir(self) -> Path:
        return self.data_dir / "users"

    @property
    def tiles_dir(self) -> Path:
        return self.data_dir / "tiles"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    def derive_secret(self, purpose: str) -> str:
        """Derive an independent secret for one purpose, so the root key is never used twice."""
        return hmac.new(self.secret_key.encode(), purpose.encode(), hashlib.sha256).hexdigest()


def _int(env: Mapping[str, str], key: str, default: int, minimum: int = 0) -> int:
    raw = env.get(key)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError as e:
        raise ConfigError(f"{key} ist keine Zahl: {raw!r}") from e
    if value < minimum:
        raise ConfigError(f"{key} muss mindestens {minimum} sein.")
    return value


def _bool(env: Mapping[str, str], key: str, default: bool) -> bool:
    raw = env.get(key, "").strip().lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    raise ConfigError(f"{key} muss true oder false sein: {raw!r}")


def _choice(env: Mapping[str, str], key: str, choices: tuple[str, ...]) -> str:
    raw = env.get(key, "").strip().lower() or choices[0]
    if raw not in choices:
        raise ConfigError(f"{key} muss einer von {', '.join(choices)} sein: {raw!r}")
    return raw


def load_settings(env: Mapping[str, str] = os.environ) -> Settings:
    secret_key = env.get("PATHIFIER_SECRET_KEY", "")
    if len(secret_key) < MIN_SECRET_KEY_LENGTH:
        raise ConfigError(
            f"PATHIFIER_SECRET_KEY muss gesetzt und mindestens {MIN_SECRET_KEY_LENGTH} Zeichen "
            'lang sein, z. B.: python -c "import secrets; print(secrets.token_urlsafe(48))"'
        )
    return Settings(
        data_dir=Path(env.get("PATHIFIER_DATA_DIR", "./data")).resolve(),
        secret_key=secret_key,
        host=env.get("PATHIFIER_HOST", "0.0.0.0"),
        port=_int(env, "PATHIFIER_PORT", 8080, minimum=1),
        admin_user=env.get("PATHIFIER_ADMIN_USER") or None,
        admin_password=env.get("PATHIFIER_ADMIN_PASSWORD") or None,
        watch=_bool(env, "PATHIFIER_WATCH", True),
        rescan_interval_s=_int(env, "PATHIFIER_RESCAN_INTERVAL", 300),
        workers=_int(env, "PATHIFIER_WORKERS", min(4, os.cpu_count() or 2), minimum=1),
        map_style_url=env.get("PATHIFIER_MAP_STYLE_URL") or DEFAULT_MAP_STYLE,
        max_upload_mb=_int(env, "PATHIFIER_MAX_UPLOAD_MB", 200, minimum=1),
        overview_tolerance_m=_int(env, "PATHIFIER_OVERVIEW_TOLERANCE_M", 10, minimum=1),
        garmin_sync_interval_s=_int(env, "PATHIFIER_GARMIN_SYNC_INTERVAL", 6 * 3600),
        garmin_download_delay_s=_int(env, "PATHIFIER_GARMIN_DOWNLOAD_DELAY_MS", 1000) / 1000,
        immich_url=(env.get("PATHIFIER_IMMICH_URL") or "").strip() or None,
        immich_sync_interval_s=_int(env, "PATHIFIER_IMMICH_SYNC_INTERVAL", 900),
        # empty string: no online DEM (3D/relief only with a local terrain.pmtiles)
        dem_url=env.get("PATHIFIER_DEM_URL", DEFAULT_DEM_URL).strip() or None,
        dem_encoding=_choice(env, "PATHIFIER_DEM_ENCODING", DEM_ENCODINGS),
        dem_maxzoom=_int(env, "PATHIFIER_DEM_MAXZOOM", 15, minimum=1),
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return load_settings()
