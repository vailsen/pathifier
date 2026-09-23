"""GET /api/overview: all items of the user as a compact payload for the map.

Tracks carry an encoded polyline (1e-5 deg) instead of GeoJSON coordinates: about a third
of the size. The browser turns it into GeoJSON and keeps it in IndexedDB; afterwards only
deltas (``?since=<revision>``, incl. deleted ids) travel.
"""

import asyncio
import json
from collections import OrderedDict

from fastapi import FastAPI, Request
from fastapi.responses import Response

from app.api.common import compress, encoded_response, require_user
from app.db import get_db
from app.library import repo

FORMAT_VERSION = 1
FIELDS = ["id", "kind", "type", "start", "dist", "dur", "moving", "asc", "name", "geom",
          "lon", "lat", "icon"]  # fmt: skip

# only full payloads are cached (a few MB each); deltas are small and cheap to rebuild
_cache: OrderedDict[tuple[int, int, int], tuple[bytes, bytes]] = OrderedDict()
_CACHE_SIZE = 4


def _round(value: float | None, digits: int = 0) -> float | int | None:
    if value is None:
        return None
    return round(value) if digits == 0 else round(value, digits)


def build_payload(owner_id: int, since: int) -> tuple[int, bytes]:
    db = get_db()
    with db.connect() as conn:
        rev = repo.get_revision(conn, owner_id)
        full = since <= 0 or since > rev
        rows = conn.execute(
            "SELECT i.id, i.kind, t.key AS type, i.start_time, i.distance_m, i.duration_s, "
            "i.moving_s, i.ascent_m, i.name, i.geom_overview, i.lon, i.lat, i.icon "
            "FROM items i LEFT JOIN activity_types t ON t.id = i.type_id "
            "WHERE i.owner_id = ? AND i.updated_rev > ? ORDER BY i.id",
            (owner_id, 0 if full else since),
        ).fetchall()
        deleted = (
            []
            if full
            else [
                r[0]
                for r in conn.execute(
                    "SELECT item_id FROM item_tombstones WHERE owner_id = ? AND deleted_rev > ?",
                    (owner_id, since),
                )
            ]
        )
        types = [
            dict(r)
            for r in conn.execute("SELECT key, name, icon, color FROM activity_types ORDER BY id")
        ]
    items = [
        [
            r["id"],
            r["kind"],
            r["type"],
            _round(r["start_time"]),
            _round(r["distance_m"]),
            _round(r["duration_s"]),
            _round(r["moving_s"]),
            _round(r["ascent_m"]),
            r["name"],
            r["geom_overview"],
            _round(r["lon"], 5),
            _round(r["lat"], 5),
            r["icon"],
        ]
        for r in rows
    ]
    payload = {
        "v": FORMAT_VERSION,
        "rev": rev,
        "full": full,
        "types": types,
        "fields": FIELDS,
        "items": items,
        "deleted": deleted,
    }
    return rev, json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()


def _payload(owner_id: int, since: int) -> tuple[int, int, bytes, bytes]:
    """(revision, effective since, brotli, gzip)"""
    db = get_db()
    with db.connect() as conn:
        rev = repo.get_revision(conn, owner_id)
    since = 0 if since <= 0 or since > rev else since
    key = (owner_id, rev, since)
    if key in _cache:
        _cache.move_to_end(key)
        return rev, since, *_cache[key]
    built_rev, raw = build_payload(owner_id, since)
    br, gz = compress(raw)
    # a scan may have committed in between; never cache a mislabeled entry
    if since == 0 and built_rev == rev:
        _cache[key] = (br, gz)
        while len(_cache) > _CACHE_SIZE:
            _cache.popitem(last=False)
    return built_rev, since, br, gz


def register(app: FastAPI) -> None:
    @app.get("/api/overview", include_in_schema=False)
    async def overview(request: Request, since: int = 0) -> Response:
        user = require_user()
        rev, since, br, gz = await asyncio.get_running_loop().run_in_executor(
            None, _payload, user.id, since
        )
        etag = f'"ov{FORMAT_VERSION}-{user.id}-{rev}-{since}"'
        return encoded_response(request, br=br, gz=gz, etag=etag)
