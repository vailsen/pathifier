"""Settings from environment variables (``PATHIFIER_*``). Defaults live here only."""

import hashlib
import hmac
import os
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from ipaddress import IPv4Network, IPv6Network, ip_network
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.i18n import CHOICES, tr

MIN_SECRET_KEY_LENGTH = 32
DEFAULT_MAP_STYLE = "https://tiles.openfreemap.org/styles/liberty"
DEFAULT_MAP_STYLE_DARK = "https://tiles.openfreemap.org/styles/dark"  # dark mode, same provider
# AWS Open Data "Terrain Tiles" (Mapzen), loaded by the browser on demand
DEFAULT_DEM_URL = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"
DEM_ENCODINGS = ("terrarium", "mapbox")
# Esri World Imagery: aerial/satellite imagery without an API key, loaded by the browser.
# Esri's terms apply (attribution required); PATHIFIER_SATELLITE_URL switches to another source.
DEFAULT_SATELLITE_URL = (
    "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
)
DEFAULT_SATELLITE_ATTRIBUTION = "Esri, Maxar, Earthstar Geographics, GIS User Community"
# Waymarked Trails: signposted hiking/cycling/MTB routes from OSM as transparent overlay tiles,
# loaded by the browser ({kind} = hiking | cycling | mtb). CC BY-SA, attribution required.
DEFAULT_ROUTES_URL = "https://tile.waymarkedtrails.org/{kind}/{z}/{x}/{y}.png"
DEFAULT_ROUTES_ATTRIBUTION = (
    '<a href="https://waymarkedtrails.org" target="_blank">Waymarked Trails</a> (CC BY-SA)'
)
# BRouter's map data (rd5, 5°x5° tiles, rebuilt weekly from OSM)
DEFAULT_ROUTING_SEGMENTS_URL = "https://brouter.de/brouter/segments4/"
AUTH_MODES = ("local", "header", "oidc")
GEOCODERS = ("photon", "nominatim", "off")
OIDC_TOKEN_AUTH = ("client_secret_basic", "client_secret_post")


DEFAULT_TIMEZONE = "Europe/Berlin"


class ConfigError(RuntimeError):
    """Raised when the environment does not describe a valid configuration."""


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    secret_key: str
    timezone: str = DEFAULT_TIMEZONE
    host: str = "0.0.0.0"
    port: int = 8080
    admin_user: str | None = None
    admin_password: str | None = None
    watch: bool = True
    rescan_interval_s: int = 300
    workers: int = 2
    map_style_url: str = DEFAULT_MAP_STYLE
    # the basemap in dark mode; without one (an own light style) dark mode keeps the light map
    map_style_dark_url: str | None = DEFAULT_MAP_STYLE_DARK
    max_upload_mb: int = 200
    garmin_import_max_mb: int = 8192
    overview_tolerance_m: float = 10.0
    garmin_sync_interval_s: int = 6 * 3600
    garmin_download_delay_s: float = 1.0
    immich_url: str | None = None
    immich_public_url: str | None = None
    immich_sync_interval_s: int = 900
    dem_url: str | None = DEFAULT_DEM_URL
    dem_encoding: str = "terrarium"
    dem_maxzoom: int = 15
    satellite_url: str | None = DEFAULT_SATELLITE_URL
    satellite_attribution: str = DEFAULT_SATELLITE_ATTRIBUTION
    satellite_maxzoom: int = 19
    routes_url: str | None = DEFAULT_ROUTES_URL
    # login: local accounts, Authelia forward-auth headers or OpenID Connect
    auth_mode: str = "local"
    auth_local_login: bool = True
    auth_autocreate: bool = True
    auth_admin_group: str | None = None
    auth_logout_url: str | None = None
    trusted_proxies: tuple[IPv4Network | IPv6Network, ...] = ()
    auth_header_user: str = "Remote-User"
    auth_header_groups: str = "Remote-Groups"
    public_url: str | None = None
    oidc_issuer: str | None = None
    oidc_client_id: str | None = None
    oidc_client_secret: str | None = None
    oidc_scopes: str = "openid profile email groups"
    oidc_token_auth: str = "client_secret_basic"
    oidc_name: str = "Authelia"
    # place search (see app/integrations/geocode.py)
    geocoder: str = "photon"
    language: str = "auto"  # auto (the browser's) | de | en, for users who have not chosen
    photon_url: str = "https://photon.komoot.io"
    nominatim_url: str = "https://nominatim.openstreetmap.org"
    geocoder_contact: str | None = None
    # places to stop for a bite on planned tours (OSM via Overpass; None = off), see
    # app/integrations/overpass.py
    overpass_url: str | None = "https://overpass-api.de/api/interpreter"
    # historical weather per tour (Open-Meteo; None = off); see app/integrations/weather.py
    weather_url: str | None = "https://archive-api.open-meteo.com/v1/archive"
    weather_recent_url: str | None = "https://api.open-meteo.com/v1/forecast"
    weather_interval_s: int = 3600
    # how long the server keeps a page whose connection dropped (phone locked, app in the
    # background): coming back within it continues the page, after it the page reloads
    reconnect_timeout_s: int = 6 * 3600
    # consistent SQLite snapshots under backup_dir
    backup_interval_s: int = 24 * 3600
    backup_keep: int = 7
    backup_dir_override: Path | None = None
    # route planner (docs/ROUTING.md): BRouter's map data and profiles live in volumes shared
    # with the BRouter container; the address itself is set by the admin in the UI
    routing_segments_dir_override: Path | None = None
    routing_profiles_dir_override: Path | None = None
    brouter_url: str | None = None  # only pre-fills the admin page
    routing_segments_url: str = DEFAULT_ROUTING_SEGMENTS_URL
    routing_check_interval_s: int = 7 * 24 * 3600  # weekly check for newer map data

    @property
    def db_path(self) -> Path:
        return self.data_dir / "index.sqlite"

    @property
    def users_dir(self) -> Path:
        return self.data_dir / "users"

    @property
    def geocoder_user_agent(self) -> str:
        """Nominatim's policy asks for an identifying User-Agent (with contact, if given)."""
        return "Pathifier/1.0 (self-hosted" + (
            f"; {self.geocoder_contact})" if self.geocoder_contact else ")"
        )

    @property
    def backup_dir(self) -> Path:
        return self.backup_dir_override or self.data_dir / "backups"

    @property
    def tiles_dir(self) -> Path:
        return self.data_dir / "tiles"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def routing_segments_dir(self) -> Path:
        return self.routing_segments_dir_override or self.data_dir / "routing" / "segments"

    @property
    def routing_profiles_dir(self) -> Path:
        return self.routing_profiles_dir_override or self.data_dir / "routing" / "profiles"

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
        raise ConfigError(tr("{0} ist keine Zahl: {1!r}", key, raw)) from e
    if value < minimum:
        raise ConfigError(tr("{0} muss mindestens {1} sein.", key, minimum))
    return value


def _bool(env: Mapping[str, str], key: str, default: bool) -> bool:
    raw = env.get(key, "").strip().lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    raise ConfigError(tr("{0} muss true oder false sein: {1!r}", key, raw))


def _choice(env: Mapping[str, str], key: str, choices: tuple[str, ...]) -> str:
    raw = env.get(key, "").strip().lower() or choices[0]
    if raw not in choices:
        raise ConfigError(tr("{0} muss einer von {1} sein: {2!r}", key, ", ".join(choices), raw))
    return raw


def _networks(env: Mapping[str, str], key: str) -> tuple[IPv4Network | IPv6Network, ...]:
    out = []
    for part in env.get(key, "").replace(";", ",").split(","):
        if part.strip():
            try:
                out.append(ip_network(part.strip(), strict=False))
            except ValueError as e:
                raise ConfigError(
                    tr("{0}: {1!r} ist keine IP-Adresse/-Netz.", key, part.strip())
                ) from e
    return tuple(out)


def _url(env: Mapping[str, str], key: str) -> str | None:
    raw = (env.get(key) or "").strip().rstrip("/")
    if raw and not raw.startswith(("http://", "https://")):
        raise ConfigError(tr("{0} muss mit http:// oder https:// beginnen: {1!r}", key, raw))
    return raw or None


def _auth_settings(env: Mapping[str, str]) -> dict:
    mode = _choice(env, "PATHIFIER_AUTH_MODE", AUTH_MODES)
    out = {
        "auth_mode": mode,
        "auth_local_login": _bool(env, "PATHIFIER_AUTH_LOCAL_LOGIN", True),
        "auth_autocreate": _bool(env, "PATHIFIER_AUTH_AUTOCREATE", True),
        "auth_admin_group": (env.get("PATHIFIER_AUTH_ADMIN_GROUP") or "").strip() or None,
        "auth_logout_url": _url(env, "PATHIFIER_AUTH_LOGOUT_URL"),
        "trusted_proxies": _networks(env, "PATHIFIER_TRUSTED_PROXIES"),
        "auth_header_user": env.get("PATHIFIER_AUTH_HEADER_USER") or "Remote-User",
        "auth_header_groups": env.get("PATHIFIER_AUTH_HEADER_GROUPS") or "Remote-Groups",
        "public_url": _url(env, "PATHIFIER_PUBLIC_URL"),
        "oidc_issuer": _url(env, "PATHIFIER_OIDC_ISSUER"),
        "oidc_client_id": (env.get("PATHIFIER_OIDC_CLIENT_ID") or "").strip() or None,
        "oidc_client_secret": env.get("PATHIFIER_OIDC_CLIENT_SECRET") or None,
        "oidc_scopes": env.get("PATHIFIER_OIDC_SCOPES") or "openid profile email groups",
        "oidc_token_auth": _choice(env, "PATHIFIER_OIDC_TOKEN_AUTH", OIDC_TOKEN_AUTH),
        "oidc_name": env.get("PATHIFIER_OIDC_NAME") or "Authelia",
    }
    if mode == "header" and not out["trusted_proxies"]:
        raise ConfigError(
            tr(
                "PATHIFIER_AUTH_MODE=header braucht PATHIFIER_TRUSTED_PROXIES (Adresse des Reverse "
                "Proxys): sonst könnte jeder den Benutzer-Header selbst setzen."
            )
        )
    if mode == "oidc":
        missing = [k for k in ("PATHIFIER_OIDC_ISSUER", "PATHIFIER_OIDC_CLIENT_ID",
                               "PATHIFIER_OIDC_CLIENT_SECRET", "PATHIFIER_PUBLIC_URL")
                   if not (env.get(k) or "").strip()]  # fmt: skip
        if missing:
            raise ConfigError(tr("PATHIFIER_AUTH_MODE=oidc braucht {0}.", ", ".join(missing)))
        if "openid" not in out["oidc_scopes"].split():
            raise ConfigError(tr("PATHIFIER_OIDC_SCOPES muss „openid“ enthalten."))
    return out


def load_settings(env: Mapping[str, str] = os.environ) -> Settings:
    secret_key = env.get("PATHIFIER_SECRET_KEY", "")
    if len(secret_key) < MIN_SECRET_KEY_LENGTH:
        raise ConfigError(
            tr(
                "PATHIFIER_SECRET_KEY muss gesetzt und mindestens {0} Zeichen lang sein, z. B.: "
                'python -c "import secrets; print(secrets.token_urlsafe(48))"',
                MIN_SECRET_KEY_LENGTH,
            )
        )
    return Settings(
        data_dir=Path(env.get("PATHIFIER_DATA_DIR", "./data")).resolve(),
        secret_key=secret_key,
        timezone=_timezone(env),
        host=env.get("PATHIFIER_HOST", "0.0.0.0"),
        port=_int(env, "PATHIFIER_PORT", 8080, minimum=1),
        admin_user=env.get("PATHIFIER_ADMIN_USER") or None,
        admin_password=env.get("PATHIFIER_ADMIN_PASSWORD") or None,
        watch=_bool(env, "PATHIFIER_WATCH", True),
        rescan_interval_s=_int(env, "PATHIFIER_RESCAN_INTERVAL", 300),
        workers=_int(env, "PATHIFIER_WORKERS", min(4, os.cpu_count() or 2), minimum=1),
        map_style_url=env.get("PATHIFIER_MAP_STYLE_URL") or DEFAULT_MAP_STYLE,
        map_style_dark_url=env.get("PATHIFIER_MAP_STYLE_DARK_URL")
        or (DEFAULT_MAP_STYLE_DARK if not env.get("PATHIFIER_MAP_STYLE_URL") else None),
        max_upload_mb=_int(env, "PATHIFIER_MAX_UPLOAD_MB", 200, minimum=1),
        garmin_import_max_mb=_int(env, "PATHIFIER_GARMIN_IMPORT_MAX_MB", 8192, minimum=1),
        overview_tolerance_m=_int(env, "PATHIFIER_OVERVIEW_TOLERANCE_M", 10, minimum=1),
        garmin_sync_interval_s=_int(env, "PATHIFIER_GARMIN_SYNC_INTERVAL", 6 * 3600),
        garmin_download_delay_s=_int(env, "PATHIFIER_GARMIN_DOWNLOAD_DELAY_MS", 1000) / 1000,
        immich_url=(env.get("PATHIFIER_IMMICH_URL") or "").strip() or None,
        # links in the browser ("In Immich öffnen"), if the server reaches Immich differently
        immich_public_url=(env.get("PATHIFIER_IMMICH_PUBLIC_URL") or "").strip().rstrip("/")
        or None,
        immich_sync_interval_s=_int(env, "PATHIFIER_IMMICH_SYNC_INTERVAL", 900),
        # empty string: no online DEM (3D/relief only with a local terrain.pmtiles)
        dem_url=env.get("PATHIFIER_DEM_URL", DEFAULT_DEM_URL).strip() or None,
        dem_encoding=_choice(env, "PATHIFIER_DEM_ENCODING", DEM_ENCODINGS),
        dem_maxzoom=_int(env, "PATHIFIER_DEM_MAXZOOM", 15, minimum=1),
        # empty string: no satellite layer (unless a local satellite.pmtiles exists)
        satellite_url=env.get("PATHIFIER_SATELLITE_URL", DEFAULT_SATELLITE_URL).strip() or None,
        satellite_attribution=env.get("PATHIFIER_SATELLITE_ATTRIBUTION")
        or (DEFAULT_SATELLITE_ATTRIBUTION if "PATHIFIER_SATELLITE_URL" not in env else ""),
        satellite_maxzoom=_int(env, "PATHIFIER_SATELLITE_MAXZOOM", 19, minimum=1),
        # empty string: no route overlays (hiking/cycling/MTB)
        routes_url=env.get("PATHIFIER_ROUTES_URL", DEFAULT_ROUTES_URL).strip() or None,
        backup_interval_s=_int(env, "PATHIFIER_BACKUP_INTERVAL", 24 * 3600),
        backup_keep=_int(env, "PATHIFIER_BACKUP_KEEP", 7, minimum=1),
        backup_dir_override=Path(env["PATHIFIER_BACKUP_DIR"]).resolve()
        if env.get("PATHIFIER_BACKUP_DIR")
        else None,
        routing_segments_dir_override=Path(env["PATHIFIER_ROUTING_SEGMENTS_DIR"]).resolve()
        if env.get("PATHIFIER_ROUTING_SEGMENTS_DIR")
        else None,
        routing_profiles_dir_override=Path(env["PATHIFIER_ROUTING_PROFILES_DIR"]).resolve()
        if env.get("PATHIFIER_ROUTING_PROFILES_DIR")
        else None,
        brouter_url=_url(env, "PATHIFIER_BROUTER_URL"),
        routing_segments_url=(
            _url(env, "PATHIFIER_ROUTING_SEGMENTS_URL") or DEFAULT_ROUTING_SEGMENTS_URL.rstrip("/")
        )
        + "/",
        routing_check_interval_s=_int(env, "PATHIFIER_ROUTING_CHECK_INTERVAL", 7 * 24 * 3600),
        geocoder=_choice(env, "PATHIFIER_GEOCODER", GEOCODERS),
        language=_choice(env, "PATHIFIER_LANGUAGE", CHOICES),
        photon_url=_url(env, "PATHIFIER_PHOTON_URL") or "https://photon.komoot.io",
        nominatim_url=_url(env, "PATHIFIER_NOMINATIM_URL") or "https://nominatim.openstreetmap.org",
        geocoder_contact=(env.get("PATHIFIER_GEOCODER_CONTACT") or "").strip() or None,
        # empty string: no stop search (the planned area goes to Overpass)
        overpass_url=_url(env, "PATHIFIER_OVERPASS_URL")
        if "PATHIFIER_OVERPASS_URL" in env
        else "https://overpass-api.de/api/interpreter",
        # empty string: no weather lookups (tour times and rough places go to Open-Meteo)
        weather_url=_url(env, "PATHIFIER_WEATHER_URL")
        if "PATHIFIER_WEATHER_URL" in env
        else "https://archive-api.open-meteo.com/v1/archive",
        weather_recent_url=_url(env, "PATHIFIER_WEATHER_RECENT_URL")
        if "PATHIFIER_WEATHER_RECENT_URL" in env
        else "https://api.open-meteo.com/v1/forecast",
        weather_interval_s=_int(env, "PATHIFIER_WEATHER_INTERVAL", 3600),
        reconnect_timeout_s=_int(env, "PATHIFIER_RECONNECT_TIMEOUT", 6 * 3600, minimum=60),
        **_auth_settings(env),
    )


def _timezone_name(env: Mapping[str, str]) -> str:
    """PATHIFIER_TIMEZONE, else the container's TZ, else Europe/Berlin."""
    return (env.get("PATHIFIER_TIMEZONE") or env.get("TZ") or DEFAULT_TIMEZONE).lstrip(":")


def _timezone(env: Mapping[str, str]) -> str:
    name = _timezone_name(env)
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as e:
        raise ConfigError(tr("Unbekannte Zeitzone {0!r} (z. B. Europe/Berlin).", name)) from e
    return name


@lru_cache(maxsize=1)
def local_tz() -> ZoneInfo:
    """The zone the server shows dates and times in (tree labels, details, titles). The map
    and charts run in the browser and use the browser's zone. Works without settings (worker
    processes); an invalid name falls back to UTC here - ``load_settings`` reports it."""
    try:
        return ZoneInfo(_timezone_name(os.environ))
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return load_settings()
