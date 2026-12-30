"""Immich REST client (API key auth, ``x-api-key``).

Used endpoints (Immich >= 1.118): ``GET /api/users/me`` (connection test),
``POST /api/search/metadata`` (index), ``POST /api/search/smart`` (CLIP search by text),
``GET /api/assets/{id}/thumbnail`` and ``GET /api/assets/{id}/original`` (proxied to the
browser; the key stays on the server); for "Fotoorte korrigieren" ``GET /api/assets/{id}`` and
``PUT /api/assets/{id}`` (location); videos play via ``GET /api/assets/{id}/video/playback``.
Needed API key permissions: ``user.read``, ``asset.read``, ``asset.view``, ``asset.download``
(and ``asset.update`` only to correct photo locations).
"""

import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlsplit

import httpx

from app.config import local_tz
from app.i18n import tr

PAGE_SIZE = 1000
TIMEOUT = httpx.Timeout(20.0, connect=10.0)
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
# the proxy only passes real image types on (never e.g. SVG/HTML from a misconfigured server)
IMAGE_TYPES = {"image/jpeg", "image/webp", "image/png", "image/avif"}


class ImmichError(RuntimeError):
    """Immich unreachable or answered unexpectedly; the message is shown to the user."""


class ImmichAuthError(ImmichError):
    """The API key was rejected or lacks permissions."""


class ImmichNotFound(ImmichError):
    """404: wrong address, or the asset was deleted in Immich."""


@dataclass(frozen=True)
class Asset:
    asset_id: str
    taken_at: float
    lat: float | None
    lon: float | None
    kind: str  # image | video
    name: str | None
    updated_at: str | None


def normalize_url(raw: str) -> str:
    """``https://photos.example.org/`` or ``…/api`` -> ``https://photos.example.org``."""
    url = raw.strip().rstrip("/")
    if url.endswith("/api"):
        url = url[:-4]
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ImmichError(tr("Bitte die Adresse mit http:// oder https:// angeben."))
    return url


def is_asset_id(value: str) -> bool:
    return bool(_UUID.match(value))


def _timestamp(raw: object) -> float | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _wall_clock(raw: object) -> float | None:
    """A clock time without a zone ("15:59:44", whatever offset the string carries) as the
    server's local time (``PATHIFIER_TIMEZONE``, summer/winter time included)."""
    if not isinstance(raw, str) or not raw:
        return None
    try:
        clock = datetime.fromisoformat(raw.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None
    return clock.replace(tzinfo=local_tz()).timestamp()


def _coord(raw: object, limit: float) -> float | None:
    if isinstance(raw, int | float) and -limit <= raw <= limit and raw != 0:
        return float(raw)
    return None


def parse_asset(data: dict) -> Asset | None:
    """None for assets that do not belong on a map: trashed, hidden (motion part of a live
    photo), locked, or without a usable time."""
    asset_id = data.get("id")
    if not isinstance(asset_id, str) or not is_asset_id(asset_id):
        return None
    if data.get("isTrashed") or data.get("visibility") in ("hidden", "locked"):
        return None
    if data.get("isVisible") is False:  # before Immich 1.133
        return None
    taken = _timestamp(data.get("fileCreatedAt"))
    if taken is None:
        return None
    exif = data.get("exifInfo") or {}
    # a camera that writes only the clock time (no zone, no position to infer one): Immich takes
    # it as UTC, so the photo lands hours late (CEST: 2 h) - it was the local time. Videos keep
    # Immich's moment (their container times are UTC by definition)
    if data.get("type") != "VIDEO" and exif.get("dateTimeOriginal") and not exif.get("timeZone"):
        local = _wall_clock(data.get("localDateTime") or exif.get("dateTimeOriginal"))
        if local is not None:
            taken = local
    lat, lon = _coord(exif.get("latitude"), 90), _coord(exif.get("longitude"), 180)
    if lat is None or lon is None:
        lat = lon = None
    name, updated = data.get("originalFileName"), data.get("updatedAt")
    return Asset(
        asset_id=asset_id,
        taken_at=taken,
        lat=lat,
        lon=lon,
        kind="video" if data.get("type") == "VIDEO" else "image",
        name=name if isinstance(name, str) else None,
        updated_at=updated if isinstance(updated, str) else None,
    )


class ImmichClient:
    """One shared ``httpx.AsyncClient`` for all users (connection reuse for thumbnails)."""

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._http = httpx.AsyncClient(timeout=TIMEOUT, transport=transport)

    async def close(self) -> None:
        await self._http.aclose()

    async def _request(
        self, method: str, url: str, key: str, path: str, **kwargs: object
    ) -> httpx.Response:
        try:
            response = await self._http.request(
                method, f"{url}{path}", headers={"x-api-key": key, "Accept": "application/json"},
                **kwargs,  # type: ignore[arg-type]
            )  # fmt: skip
        except httpx.TimeoutException as e:
            raise ImmichError(tr("Immich antwortet nicht (Zeitüberschreitung).")) from e
        except httpx.HTTPError as e:
            raise ImmichError(tr("Immich ist nicht erreichbar ({0}).", type(e).__name__)) from e
        _check(response)
        return response

    async def whoami(self, url: str, key: str) -> str:
        """Connection test; returns the account's display name (name and e-mail)."""
        response = await self._request("GET", url, key, "/api/users/me")
        try:
            me = response.json()
        except ValueError as e:
            raise ImmichError(tr("Unter dieser Adresse antwortet kein Immich-Server.")) from e
        if not isinstance(me, dict) or "email" not in me:
            raise ImmichError(tr("Unter dieser Adresse antwortet kein Immich-Server."))
        name = me.get("name") or ""
        return f"{name} ({me['email']})" if name else str(me["email"])

    async def assets(
        self, url: str, key: str, updated_after: str | None = None
    ) -> AsyncIterator[dict]:
        """All assets (raw JSON), incl. trashed ones so the index can drop them."""
        page: int | None = 1
        while page is not None:
            body: dict[str, object] = {
                "page": page, "size": PAGE_SIZE, "withExif": True, "withDeleted": True,
            }  # fmt: skip
            if updated_after:
                body["updatedAfter"] = updated_after
            response = await self._request("POST", url, key, "/api/search/metadata", json=body)
            try:
                result = response.json()["assets"]
                items = result["items"]
            except (ValueError, KeyError, TypeError) as e:
                raise ImmichError(tr("Unerwartete Antwort von Immich (Suche).")) from e
            for item in items:
                if isinstance(item, dict):
                    yield item
            next_page = result.get("nextPage")
            page = int(next_page) if next_page and items else None

    async def smart_search(
        self, url: str, key: str, query: str, size: int, page: int = 1
    ) -> tuple[list[str], bool]:
        """(asset ids, more pages) for a free text ("Schnee", "Gipfelkreuz"), best match first -
        Immich's semantic search (CLIP; needs its machine learning). It ranks, it does not
        filter: the tail of the list fits less and less."""
        body = {"query": query, "page": page, "size": size, "withExif": False}
        try:
            response = await self._request("POST", url, key, "/api/search/smart", json=body)
        except ImmichNotFound as e:
            raise ImmichError(tr("Diese Immich-Version kennt die Smart-Suche nicht.")) from e
        except ImmichError as e:
            if "400" in str(e) or "500" in str(e):
                raise ImmichError(
                    tr("Immich kann gerade nicht nach Inhalten suchen (Machine Learning aus?).")
                ) from e
            raise
        try:
            assets = response.json()["assets"]
            items = assets["items"]
        except (ValueError, KeyError, TypeError) as e:
            raise ImmichError(tr("Unerwartete Antwort von Immich (Smart-Suche).")) from e
        ids = [i["id"] for i in items if isinstance(i, dict) and isinstance(i.get("id"), str)]
        return ids, bool(assets.get("nextPage")) and len(items) >= size

    async def location(self, url: str, key: str, asset_id: str) -> tuple[float, float] | None:
        """The asset's current (lat, lon) in Immich, None without one."""
        response = await self._request("GET", url, key, f"/api/assets/{asset_id}")
        try:
            exif = response.json().get("exifInfo") or {}
        except (ValueError, AttributeError) as e:
            raise ImmichError(tr("Unerwartete Antwort von Immich (Foto).")) from e
        lat, lon = _coord(exif.get("latitude"), 90), _coord(exif.get("longitude"), 180)
        return (lat, lon) if lat is not None and lon is not None else None

    async def set_location(self, url: str, key: str, asset_id: str, lat: float, lon: float) -> None:
        """Write a new location (Immich keeps it in its database and the XMP sidecar)."""
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ImmichError(tr("Ungültige Koordinaten."))
        try:
            await self._request(
                "PUT", url, key, f"/api/assets/{asset_id}",
                json={"latitude": lat, "longitude": lon},
            )  # fmt: skip
        except ImmichAuthError as e:
            raise ImmichAuthError(
                tr(
                    "Der API-Schlüssel darf keine Fotos ändern – in Immich das Recht "
                    "„asset.update“ ergänzen (oder einen neuen Schlüssel anlegen)."
                )
            ) from e

    async def image(self, url: str, key: str, asset_id: str, size: str) -> tuple[bytes, str]:
        """Thumbnail (``thumbnail``, ~250 px) or preview (``preview``, ~1440 px)."""
        response = await self._request(
            "GET", url, key, f"/api/assets/{asset_id}/thumbnail", params={"size": size}
        )
        media_type = response.headers.get("content-type", "").split(";")[0].strip()
        if media_type not in IMAGE_TYPES:
            raise ImmichError(tr("Immich lieferte kein Bild."))
        return response.content, media_type

    async def playback(
        self, url: str, key: str, asset_id: str, byte_range: str | None
    ) -> httpx.Response:
        """A video as Immich plays it (``/video/playback``, its web-friendly encoding), streamed
        and range-aware so the browser can seek; the caller must close the response."""
        headers = {"x-api-key": key}
        if byte_range:
            headers["Range"] = byte_range
        request = self._http.build_request(
            "GET", f"{url}/api/assets/{asset_id}/video/playback", headers=headers
        )
        try:
            response = await self._http.send(request, stream=True)
        except httpx.HTTPError as e:
            raise ImmichError(tr("Immich ist nicht erreichbar.")) from e
        if response.status_code not in (200, 206, 416):
            await response.aclose()
            _check(response)
            raise ImmichError(tr("Immich-Fehler {0}.", response.status_code))
        return response

    async def original(
        self, url: str, key: str, asset_id: str
    ) -> tuple[AsyncIterator[bytes], str, httpx.Response]:
        """Streamed original; the caller must close the returned response."""
        request = self._http.build_request(
            "GET", f"{url}/api/assets/{asset_id}/original", headers={"x-api-key": key}
        )
        try:
            response = await self._http.send(request, stream=True)
        except httpx.HTTPError as e:
            raise ImmichError(tr("Immich ist nicht erreichbar.")) from e
        if response.status_code != 200:
            await response.aclose()
            _check(response)
            raise ImmichError(tr("Immich-Fehler {0}.", response.status_code))
        media_type = response.headers.get("content-type", "application/octet-stream")
        return response.aiter_bytes(), media_type, response


def _check(response: httpx.Response) -> None:
    if response.status_code in (401, 403):
        raise ImmichAuthError(
            tr("Immich hat den API-Schlüssel abgelehnt (ungültig oder fehlende Berechtigungen).")
        )
    if response.status_code == 404:
        raise ImmichNotFound(tr("Nicht gefunden – ist das die Adresse eines Immich-Servers?"))
    if response.status_code >= 400:
        raise ImmichError(tr("Immich-Fehler {0}.", response.status_code))
