"""Immich photos: layer data and a proxy for thumbnails, previews and originals.

The API key never reaches the browser. The proxy only serves assets from the requesting
user's own index (local ids), with the requesting user's own key.
"""

import asyncio
import io
import json
import os
import threading
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from starlette.background import BackgroundTask

from app.api.common import compress, encoded_response, not_modified, require_user
from app.api.overview import visible_scope_sql
from app.auth.secrets import SecretError
from app.config import get_settings
from app.db import get_db
from app.integrations.immich import ImmichError, ImmichNotFound
from app.integrations.immich_sync import MARGIN_S, get_immich_service
from app.library import repo
from app.library.access import scope_token, shares_for

PHOTOS_VERSION = 1
MINI_PX = 96  # map markers: a tiny square thumbnail (~3 KB instead of Immich's ~250 px)
IMAGE_CACHE = "private, max-age=604800"  # a week; the local id always means the same asset


def photo_layer(user_id: int, known_etags: str = "") -> tuple[str, bytes | None]:
    """(etag, payload): the viewer's located photos taken during tours they can see.
    A photo may appear once per matching tour; the browser shows it if any of them passes
    the current filter. The payload is None if the client already has this version."""
    with get_db().connect() as conn:
        conn.execute("BEGIN")
        try:
            shares = shares_for(conn, user_id)
            imm = conn.execute("SELECT rev FROM immich_state WHERE user_id = ?", (user_id,))
            imm_rev = (imm.fetchone() or [0])[0]
            etag = (
                f'"ph{PHOTOS_VERSION}-{user_id}-{repo.get_revision(conn)}-'
                f'{scope_token(shares)}-{imm_rev}"'
            )
            if etag in known_etags:
                return etag, None
            where, params = visible_scope_sql(user_id, shares)
            rows = conn.execute(
                "SELECT a.id, a.lon, a.lat, i.id FROM items i JOIN files f ON f.id = i.file_id "
                "JOIN immich_assets a ON a.user_id = ? AND a.lat IS NOT NULL AND a.taken_at "
                "  BETWEEN i.start_time - ? "
                "  AND COALESCE(i.end_time, i.start_time + COALESCE(i.duration_s, 0)) + ? "
                f"WHERE {where} AND i.kind = 'track' AND i.start_time IS NOT NULL "
                f"AND {repo.RECORDED_SQL} = 1 "
                # Garmin activities with a library twin are not drawn; the library copy is
                "AND NOT EXISTS (SELECT 1 FROM items d WHERE d.duplicate_of = i.id) "
                "ORDER BY a.id",
                (user_id, MARGIN_S, MARGIN_S, *params),
            ).fetchall()
        finally:
            conn.execute("ROLLBACK")
    photos = [[r[0], round(r[1], 5), round(r[2], 5), r[3]] for r in rows]
    return etag, json.dumps({"v": PHOTOS_VERSION, "photos": photos}, separators=(",", ":")).encode()


def all_photos_layer(user_id: int, known_etags: str = "") -> tuple[str, bytes | None]:
    """(etag, payload): every located photo of the viewer's own Immich index, with or without
    a tour - [id, lon, lat, taken (unix s)]. Changes only with the Immich index."""
    with get_db().connect() as conn:
        imm = conn.execute("SELECT rev FROM immich_state WHERE user_id = ?", (user_id,))
        etag = f'"pa{PHOTOS_VERSION}-{user_id}-{(imm.fetchone() or [0])[0]}"'
        if etag in known_etags:
            return etag, None
        rows = conn.execute(
            "SELECT id, lon, lat, taken_at FROM immich_assets "
            "WHERE user_id = ? AND lat IS NOT NULL AND lon IS NOT NULL ORDER BY taken_at",
            (user_id,),
        ).fetchall()
    photos = [[r[0], round(r[1], 5), round(r[2], 5), int(r[3])] for r in rows]
    return etag, json.dumps({"v": PHOTOS_VERSION, "photos": photos}, separators=(",", ":")).encode()


def _asset(user_id: int, photo_id: int) -> tuple[str, str, str, str | None]:
    """(url, key, asset uuid, file name) or HTTP 404."""
    service = get_immich_service()
    try:
        creds = service.credentials(user_id)
    except SecretError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    if creds is None:
        raise HTTPException(status_code=404, detail="Immich ist nicht verbunden")
    with get_db().connect() as conn:
        row = conn.execute(
            "SELECT asset_id, name FROM immich_assets WHERE id = ? AND user_id = ?",
            (photo_id, user_id),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Foto nicht gefunden")
    return creds[0], creds[1], row[0], row[1]


def mini_path(user_id: int, photo_id: int) -> Path:
    return get_settings().cache_dir / "immich-mini" / str(user_id) / f"{photo_id}.webp"


def make_mini(data: bytes) -> bytes:
    """Centre-cropped square WebP for the round photo markers on the map."""
    from PIL import Image, ImageOps

    with Image.open(io.BytesIO(data)) as img:
        img = ImageOps.exif_transpose(img).convert("RGB")
        img = ImageOps.fit(img, (MINI_PX, MINI_PX), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        img.save(out, "WEBP", quality=70, method=4)
    return out.getvalue()


def _http_error(e: ImmichError) -> HTTPException:
    if isinstance(e, ImmichNotFound):
        return HTTPException(status_code=404, detail="Foto in Immich nicht gefunden")
    return HTTPException(status_code=502, detail=str(e))


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def register(app: FastAPI) -> None:
    @app.get("/api/immich/photos/all", include_in_schema=False)
    async def all_photos(request: Request) -> Response:
        user = require_user()
        loop = asyncio.get_running_loop()
        etag, raw = await loop.run_in_executor(
            None, all_photos_layer, user.id, request.headers.get("if-none-match", "")
        )
        if raw is None or not_modified(request, etag):
            return Response(status_code=304, headers={"ETag": etag})
        br, gz = await loop.run_in_executor(None, compress, raw)
        return encoded_response(request, br=br, gz=gz, etag=etag)

    @app.get("/api/immich/photos", include_in_schema=False)
    async def photos(request: Request) -> Response:
        user = require_user()
        loop = asyncio.get_running_loop()
        etag, raw = await loop.run_in_executor(
            None, photo_layer, user.id, request.headers.get("if-none-match", "")
        )
        if raw is None or not_modified(request, etag):
            return Response(status_code=304, headers={"ETag": etag})
        br, gz = await loop.run_in_executor(None, compress, raw)
        return encoded_response(request, br=br, gz=gz, etag=etag)

    async def _image(photo_id: int, size: str) -> Response:
        user = require_user()
        url, key, asset_id, _ = _asset(user.id, photo_id)
        try:
            data, media_type = await get_immich_service().client.image(url, key, asset_id, size)
        except ImmichError as e:
            raise _http_error(e) from e
        return Response(
            content=data, media_type=media_type,
            headers={"Cache-Control": IMAGE_CACHE, "X-Content-Type-Options": "nosniff"},
        )  # fmt: skip

    @app.get("/api/immich/thumb/{photo_id}", include_in_schema=False)
    async def thumbnail(photo_id: int) -> Response:
        return await _image(photo_id, "thumbnail")

    @app.get("/api/immich/mini/{photo_id}", include_in_schema=False)
    async def mini(photo_id: int) -> Response:
        """Map marker thumbnail, made once from Immich's thumbnail and kept on disk."""
        user = require_user()
        url, key, asset_id, _ = _asset(user.id, photo_id)  # access check first, always
        path = mini_path(user.id, photo_id)
        loop = asyncio.get_running_loop()
        if not path.is_file():
            try:
                data, _ = await get_immich_service().client.image(url, key, asset_id, "thumbnail")
                mini_data = await loop.run_in_executor(None, make_mini, data)
            except ImmichError as e:
                raise _http_error(e) from e
            except OSError as e:  # not decodable
                raise HTTPException(status_code=502, detail="Bild nicht lesbar") from e
            await loop.run_in_executor(None, _write_atomic, path, mini_data)
        else:
            mini_data = await loop.run_in_executor(None, path.read_bytes)
        return Response(
            content=mini_data, media_type="image/webp",
            headers={"Cache-Control": IMAGE_CACHE, "X-Content-Type-Options": "nosniff"},
        )  # fmt: skip

    @app.get("/api/immich/preview/{photo_id}", include_in_schema=False)
    async def preview(photo_id: int) -> Response:
        return await _image(photo_id, "preview")

    @app.get("/api/immich/original/{photo_id}", include_in_schema=False)
    async def original(photo_id: int) -> Response:
        user = require_user()
        url, key, asset_id, name = _asset(user.id, photo_id)
        try:
            chunks, media_type, upstream = await get_immich_service().client.original(
                url, key, asset_id
            )
        except ImmichError as e:
            raise _http_error(e) from e
        filename = name or f"{asset_id}"
        headers = {
            # always a download: originals are never rendered in our origin
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        }
        length = upstream.headers.get("content-length")
        if length and "content-encoding" not in upstream.headers:  # aiter_bytes decodes
            headers["Content-Length"] = length
        close = BackgroundTask(upstream.aclose)
        return StreamingResponse(chunks, media_type=media_type, headers=headers, background=close)
