"""Shared helpers for /api routes: auth and compressed, ETag-validated responses."""

import gzip

import brotli
from fastapi import HTTPException, Request
from fastapi.responses import Response

from app.auth import session
from app.auth.users import User
from app.i18n import tr


def require_user() -> User:
    user = session.current_user()
    if user is None:
        raise HTTPException(status_code=401, detail=tr("Nicht angemeldet"))
    return user


def compress(data: bytes) -> tuple[bytes, bytes]:
    """(brotli, gzip) versions of a payload; done once per payload and cached by the caller."""
    return brotli.compress(data, quality=6), gzip.compress(data, compresslevel=6)


def not_modified(request: Request, etag: str) -> bool:
    header = request.headers.get("if-none-match", "")
    return etag in [t.strip() for t in header.split(",")]


def encoded_response(
    request: Request,
    *,
    br: bytes,
    gz: bytes,
    etag: str,
    media_type: str = "application/json",
    cache_control: str = "private, no-cache",
) -> Response:
    headers = {"ETag": etag, "Cache-Control": cache_control, "Vary": "Accept-Encoding"}
    if not_modified(request, etag):
        return Response(status_code=304, headers=headers)
    accept = request.headers.get("accept-encoding", "")
    if "br" in accept:
        body, encoding = br, "br"
    elif "gzip" in accept:
        body, encoding = gz, "gzip"
    else:
        body, encoding = gzip.decompress(gz), None
    if encoding:
        headers["Content-Encoding"] = encoding
    return Response(content=body, media_type=media_type, headers=headers)
