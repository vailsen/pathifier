"""Garmin health values for the dashboard. Only the requesting user's own values - they are
Garmin data and private, shares never carry them."""

import asyncio

from fastapi import FastAPI, Request
from fastapi.responses import Response

from app.api.common import compress, encoded_response, not_modified, require_user
from app.db import get_db
from app.integrations import garmin_wellness as gw


def wellness_layer(user_id: int, known_etags: str = "") -> tuple[str, bytes | None]:
    """(etag, payload); the payload is None if the client already has this version."""
    with get_db().connect() as conn:
        etag = f'"gw{gw.PAYLOAD_VERSION}-{user_id}-{gw.revision(conn, user_id)}"'
        if etag in known_etags:
            return etag, None
        return etag, gw.payload(conn, user_id)


def register(app: FastAPI) -> None:
    @app.get("/api/garmin/wellness", include_in_schema=False)
    async def wellness(request: Request) -> Response:
        user = require_user()
        loop = asyncio.get_running_loop()
        etag, raw = await loop.run_in_executor(
            None, wellness_layer, user.id, request.headers.get("if-none-match", "")
        )
        if raw is None or not_modified(request, etag):
            return Response(status_code=304, headers={"ETag": etag})
        br, gz = await loop.run_in_executor(None, compress, raw)
        return encoded_response(request, br=br, gz=gz, etag=etag)
