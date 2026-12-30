"""GET /tiles/...: local PMTiles extracts and their assets, read with HTTP range requests.

Range handling comes from Starlette's FileResponse (206 responses are never gzipped).
Logged-in users only: the extracts are the server's upload budget, not a public tile server.
"""

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

from app.api.common import require_user
from app.config import get_settings
from app.i18n import tr
from app.maps import tile_file

MEDIA_TYPES = {
    ".pmtiles": "application/octet-stream",
    ".json": "application/json",
    ".png": "image/png",
    ".pbf": "application/x-protobuf",
}


def register(app: FastAPI) -> None:
    @app.get("/tiles/{rel:path}", include_in_schema=False)
    async def tiles(rel: str) -> FileResponse:
        require_user()
        path = tile_file(get_settings(), rel)
        if path is None:
            raise HTTPException(status_code=404, detail=tr("Nicht gefunden"))
        return FileResponse(
            path,
            media_type=MEDIA_TYPES.get(path.suffix, "application/octet-stream"),
            # revalidated daily; the ETag changes when an extract is replaced
            headers={
                "Cache-Control": "private, max-age=86400",
                "X-Content-Type-Options": "nosniff",
            },
        )
