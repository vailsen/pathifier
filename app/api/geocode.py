"""GET /api/geocode: place search for the map's search box (see app/integrations/geocode.py)."""

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse

from app import prefs
from app.api.common import require_user
from app.config import get_settings
from app.db import get_db
from app.i18n import tr
from app.integrations.geocode import GeocodeError, get_geocoder

MIN_LENGTH = 3


def register(app: FastAPI) -> None:
    @app.get("/api/geocode", include_in_schema=False)
    async def geocode(
        q: str = Query(..., max_length=200),
        lon: float | None = Query(None, ge=-180, le=180),
        lat: float | None = Query(None, ge=-90, le=90),
        submit: bool = False,
    ) -> JSONResponse:
        user = require_user()
        with get_db().connect() as conn:
            provider = prefs.geocoder(conn, user.id, get_settings())
        if provider == "off":
            raise HTTPException(status_code=404, detail=tr("Ortssuche ist abgeschaltet"))
        q = " ".join(q.split())
        if len(q) < MIN_LENGTH:
            return JSONResponse({"provider": provider, "results": []})
        bias = (lon, lat) if lon is not None and lat is not None else None
        try:
            used, places = await get_geocoder().search(q, provider, bias=bias, submit=submit)
        except GeocodeError as e:
            raise HTTPException(status_code=502, detail=tr("Ortssuche {0}", e)) from e
        return JSONResponse(
            {"provider": used, "fallback": used != provider, "results": [p.json() for p in places]},
            # the same query may be asked again while typing back and forth
            headers={"Cache-Control": "private, max-age=3600"},
        )
