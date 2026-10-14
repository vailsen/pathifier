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

import numpy as np
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from starlette.background import BackgroundTask

from app.api.common import compress, encoded_response, not_modified, require_user
from app.api.items import item_file_path
from app.api.overview import visible_scope_sql
from app.auth.secrets import SecretError
from app.config import get_settings
from app.db import get_db
from app.ingest.export import load_track
from app.ingest.models import ParseError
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


# smart search: Immich ranks every photo by similarity and has no cut-off, so a page holds only
# the best this many (like Immich's own results page); "Mehr" fetches the next page
SEARCH_SIZE = 100
SEARCH_PAGES = 10  # at most this many pages: the tail of the ranking fits less and less


NEAR_DEG = 0.01  # a located photo belongs to a tour within ~1 km of its bounding box


def search_tours(user_id: int, asset_ids: list[str]) -> dict:
    """Smart-search hits (Immich asset ids, best first) -> the photos on the map and the
    viewer's tours during which they were taken (own and shared tours, like the photo layer):
    {tours: [item ids, best first], photos: [[id, lon, lat, taken, [item ids]]], total,
    unlocated}. Every hit with a place is a photo on the map, with or without a tour.

    A photo with a position counts for a tour only near its route (the time alone also matches
    overlapping tours elsewhere, e.g. a shared one); a photo without a position is placed on
    its tour's track at the time it was taken (without a tour it has no place: ``unlocated``)."""
    if not asset_ids:
        return {"tours": [], "photos": [], "total": 0, "unlocated": 0}
    rank = {a: i for i, a in enumerate(asset_ids)}
    with get_db().connect() as conn:
        conn.execute("BEGIN")
        try:
            marks = ",".join("?" for _ in asset_ids)
            assets = {
                r[0]: r
                for r in conn.execute(
                    f"SELECT id, asset_id, lon, lat, taken_at FROM immich_assets "
                    f"WHERE user_id = ? AND asset_id IN ({marks})",
                    (user_id, *asset_ids),
                )
            }
            where, params = visible_scope_sql(user_id, shares_for(conn, user_id))
            ids = ",".join(str(i) for i in assets) or "0"
            rows = conn.execute(
                "SELECT a.id AS photo, i.id AS item, i.lat_min, i.lat_max, i.lon_min, i.lon_max "
                "FROM items i JOIN files f ON f.id = i.file_id "
                "JOIN immich_assets a ON a.user_id = ? AND a.taken_at "
                "  BETWEEN i.start_time - ? "
                "  AND COALESCE(i.end_time, i.start_time + COALESCE(i.duration_s, 0)) + ? "
                f"WHERE {where} AND a.id IN ({ids}) AND i.kind = 'track' "
                f"AND i.start_time IS NOT NULL AND {repo.RECORDED_SQL} = 1 "
                "AND NOT EXISTS (SELECT 1 FROM items d WHERE d.duplicate_of = i.id)",
                (user_id, MARGIN_S, MARGIN_S, *params),
            ).fetchall()
            tours_of: dict[int, list[int]] = {}
            for r in rows:
                a = assets[r["photo"]]
                if a["lat"] is not None and a["lon"] is not None and r["lat_min"] is not None:
                    pad = NEAR_DEG
                    near = (
                        r["lat_min"] - pad <= a["lat"] <= r["lat_max"] + pad
                        and r["lon_min"] - 1.5 * pad <= a["lon"] <= r["lon_max"] + 1.5 * pad
                    )
                    if not near:
                        continue  # taken at that time, but somewhere else
                tours_of.setdefault(r["photo"], []).append(r["item"])
            # photos without a position: their place on the tour at the time they were taken
            placed: dict[int, tuple[float, float]] = {}
            unplaced = [p for p in tours_of if assets[p]["lat"] is None or assets[p]["lon"] is None]
            tracks: dict[int, tuple | None] = {}  # several photos of one tour: one file read
            for pid in unplaced:
                pos = _position_at(conn, tours_of[pid][0], assets[pid]["taken_at"], tracks)
                if pos:
                    placed[pid] = pos
        finally:
            conn.execute("ROLLBACK")
    hits = sorted(assets, key=lambda pid: rank[assets[pid]["asset_id"]])
    tours: list[int] = []
    for pid in hits:
        tours += [t for t in tours_of.get(pid, []) if t not in tours]

    def where_(pid: int) -> tuple[float | None, float | None]:
        a = assets[pid]
        return (a["lon"], a["lat"]) if pid not in placed else placed[pid]

    photos = [
        [pid, _round(where_(pid)[0]), _round(where_(pid)[1]), assets[pid]["taken_at"],
         tours_of.get(pid, [])]
        for pid in hits
        if where_(pid)[0] is not None and where_(pid)[1] is not None
    ]  # fmt: skip
    return {"tours": tours, "photos": photos, "total": len(hits),
            "unlocated": len(hits) - len(photos)}  # fmt: skip


def _position_at(
    conn, item_id: int, taken: float, cache: dict[int, tuple | None]
) -> tuple[float, float] | None:
    """(lon, lat) of the tour at a moment, from its track file; None without times."""
    if item_id not in cache:
        cache[item_id] = _timed_track(conn, item_id)
    if cache[item_id] is None:
        return None
    t, lat, lon = cache[item_id]
    taken = min(max(taken, float(t[0])), float(t[-1]))  # photos just before/after: the ends
    return float(np.interp(taken, t, lon)), float(np.interp(taken, t, lat))


def _timed_track(conn, item_id: int) -> tuple | None:
    """(times, lats, lons) of the track's points with a time; None without (enough) times."""
    item = repo.get_item(conn, item_id)
    if item is None:
        return None
    try:
        track = load_track(item_file_path(item), item["idx_in_file"])
    except (ParseError, OSError):
        return None
    ok = ~np.isnan(track.time)
    if ok.sum() < 2:
        return None
    return track.time[ok], track.lat[ok], track.lon[ok]


def _round(v: float | None) -> float | None:
    return None if v is None else round(v, 5)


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

    @app.get("/api/immich/search", include_in_schema=False)
    async def smart_search(q: str = "", page: int = 1) -> Response:
        """Free-text search in the viewer's Immich photos (CLIP) -> the photos and the tours
        with such photos; ``page`` 2, 3, ... the next best."""
        user = require_user()
        query = q.strip()[:200]
        page = min(max(page, 1), SEARCH_PAGES)
        if len(query) < 2:
            empty = {**search_tours(user.id, []), "more": False}
            return Response(json.dumps(empty), media_type="application/json")
        service = get_immich_service()
        try:
            creds = service.credentials(user.id)
        except SecretError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        if creds is None:
            raise HTTPException(status_code=404, detail="Immich ist nicht verbunden")
        try:
            asset_ids, more = await service.client.smart_search(*creds, query, SEARCH_SIZE, page)
        except ImmichError as e:
            raise HTTPException(status_code=502, detail=str(e)) from e
        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(None, search_tours, user.id, asset_ids)
        result["more"] = more and page < SEARCH_PAGES
        return Response(
            json.dumps(result, separators=(",", ":")), media_type="application/json",
            headers={"Cache-Control": "private, no-store"},
        )  # fmt: skip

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
