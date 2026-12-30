"""Garmin's summaries of the user's activities (``garmin_summary``) for the dashboard: also
those without a track; and the fitness on the home loops (``loops``). Only the requesting
user's own - Garmin data and groups are private."""

import asyncio
import json

from fastapi import FastAPI, Request
from fastapi.responses import Response

from app.api.common import compress, encoded_response, not_modified, require_user
from app.db import get_db
from app.i18n import current, in_language
from app.integrations import garmin_summary as gs
from app.library import repo
from app.library.loops import loop_fitness


def activities_layer(user_id: int, known_etags: str = "") -> tuple[str, bytes | None]:
    """(etag, payload); None if the client already has this version. The global revision
    is part of the tag: the types of indexed activities follow the map's (overrides)."""
    with get_db().connect() as conn:
        etag = (
            f'"ga{gs.PAYLOAD_VERSION}-{user_id}-{gs.revision(conn, user_id)}-'
            f'{repo.get_revision(conn)}"'
        )
        if etag in known_etags:
            return etag, None
        return etag, gs.payload(conn, user_id)


def loops_layer(user_id: int, known_etags: str = "") -> tuple[str, bytes | None]:
    with get_db().connect() as conn:
        etag = f'"lf2-{current()}-{user_id}-{repo.get_revision(conn)}"'
        if etag in known_etags:
            return etag, None
        data = {"groups": loop_fitness(conn, user_id)}
    return etag, json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode()


def register(app: FastAPI) -> None:
    @app.get("/api/stats/loops", include_in_schema=False)
    async def loops(request: Request) -> Response:
        user = require_user()
        loop = asyncio.get_running_loop()
        etag, raw = await loop.run_in_executor(
            None,
            in_language,
            current(),
            loops_layer,
            user.id,
            request.headers.get("if-none-match", ""),
        )
        if raw is None or not_modified(request, etag):
            return Response(status_code=304, headers={"ETag": etag})
        br, gz = await loop.run_in_executor(None, compress, raw)
        return encoded_response(request, br=br, gz=gz, etag=etag)

    @app.get("/api/garmin/activities", include_in_schema=False)
    async def activities(request: Request) -> Response:
        user = require_user()
        loop = asyncio.get_running_loop()
        etag, raw = await loop.run_in_executor(
            None, activities_layer, user.id, request.headers.get("if-none-match", "")
        )
        if raw is None or not_modified(request, etag):
            return Response(status_code=304, headers={"ETag": etag})
        br, gz = await loop.run_in_executor(None, compress, raw)
        return encoded_response(request, br=br, gz=gz, etag=etag)
