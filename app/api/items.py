"""Item detail streams and map screenshots (thumbnails)."""

import asyncio
import hashlib
import json
import sqlite3
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response

from app.api.common import compress, encoded_response, not_modified, require_user
from app.auth.users import User
from app.config import get_settings
from app.db import get_db
from app.ingest.models import ParseError
from app.ingest.pipeline import item_streams
from app.library import repo
from app.library.access import Perm, can_write, permission_for
from app.library.service import get_library_service

STREAMS_VERSION = 1
MAX_THUMBNAIL_BYTES = 512 * 1024
_IMAGE_MAGIC = {b"RIFF": "image/webp", b"\x89PNG": "image/png", b"\xff\xd8\xff": "image/jpeg"}


def item_file_path(item: sqlite3.Row) -> Path:
    """Absolute path of the item's file (below its *owner's* data directory)."""
    return get_settings().users_dir / item["owner_name"] / item["source"] / item["rel_path"]


def load_item(user: User, item_id: int) -> tuple[sqlite3.Row, Perm] | None:
    """The item and the user's permission on it; None if it is invisible to the user."""
    with get_db().connect() as conn:
        item = repo.get_item(conn, item_id)
        if item is None:
            return None
        if item["source"] != "library" and item["owner_id"] != user.id:
            return None  # Garmin data is private
        perm = permission_for(conn, user.id, item["owner_id"], item["rel_path"])
    return (item, perm) if perm else None


def _load_item(user: User, item_id: int, *, write: bool = False) -> sqlite3.Row:
    found = load_item(user, item_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Nicht gefunden")
    if write and not can_write(found[1]):
        raise HTTPException(status_code=403, detail="Nur lesender Zugriff")
    return found[0]


def thumbnail_key(item: sqlite3.Row) -> str:
    """Changes whenever the drawn geometry changes, so stale screenshots are never served."""
    return hashlib.sha1((item["geom_overview"] or "").encode()).hexdigest()[:12]


def thumbnail_path(item: sqlite3.Row) -> Path:
    return get_settings().cache_dir / "thumbs" / f"{item['id']}-{thumbnail_key(item)}.img"


def _sniff_image(data: bytes) -> str | None:
    for magic, media_type in _IMAGE_MAGIC.items():
        if data.startswith(magic):
            if media_type == "image/webp" and data[8:12] != b"WEBP":
                return None
            return media_type
    return None


def register(app: FastAPI) -> None:
    @app.get("/api/items/{item_id}", include_in_schema=False)
    async def item_detail(request: Request, item_id: int) -> Response:
        user = require_user()
        item = _load_item(user, item_id)
        etag = f'"it{STREAMS_VERSION}-{item["sha256"]}-{item["idx_in_file"]}"'
        if not_modified(request, etag):
            return Response(status_code=304, headers={"ETag": etag})
        path = item_file_path(item)
        loop = asyncio.get_running_loop()
        try:
            streams = await loop.run_in_executor(
                get_library_service().pool, item_streams, str(path), item["idx_in_file"]
            )
        except (ParseError, OSError) as e:
            raise HTTPException(status_code=409, detail="Datei nicht lesbar") from e
        raw = json.dumps(streams, separators=(",", ":")).encode()
        br, gz = await loop.run_in_executor(None, compress, raw)
        return encoded_response(
            request, br=br, gz=gz, etag=etag, cache_control="private, max-age=0, must-revalidate"
        )

    @app.get("/api/items/{item_id}/thumbnail", include_in_schema=False)
    async def get_thumbnail(item_id: int) -> Response:
        user = require_user()
        path = thumbnail_path(_load_item(user, item_id))
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Kein Vorschaubild")
        media_type = _sniff_image(path.read_bytes()[:16]) or "application/octet-stream"
        # the URL carries no version, so revalidate; the ETag makes that a cheap 304
        return FileResponse(
            path, media_type=media_type, headers={"Cache-Control": "private, no-cache"}
        )

    @app.post("/api/items/{item_id}/thumbnail", include_in_schema=False)
    async def put_thumbnail(request: Request, item_id: int) -> Response:
        user = require_user()
        item = _load_item(user, item_id)  # read access suffices: the screenshot is derived data
        data = await request.body()
        if len(data) > MAX_THUMBNAIL_BYTES:
            raise HTTPException(status_code=413, detail="Bild zu groß")
        if _sniff_image(data) is None:
            raise HTTPException(status_code=415, detail="Nur WebP, PNG oder JPEG")
        path = thumbnail_path(item)
        path.parent.mkdir(parents=True, exist_ok=True)
        for old in path.parent.glob(f"{item['id']}-*.img"):
            old.unlink(missing_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(path)
        return Response(status_code=204)
