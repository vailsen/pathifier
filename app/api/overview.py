"""GET /api/overview: every item the user may see, as a compact payload for the map.

Tracks carry an encoded polyline (1e-5 deg) instead of GeoJSON coordinates: about a third
of the size. The browser turns it into GeoJSON and keeps it in IndexedDB; afterwards only
deltas travel (``?since=<revision>&scope=<token>``, incl. deleted ids). The scope token
covers the set of shares: if it changed, the client gets everything again.
"""

import asyncio
import hashlib
import json
import sqlite3
from collections import OrderedDict

from fastapi import FastAPI, Request
from fastapi.responses import Response

from app.api.common import compress, encoded_response, require_user
from app.db import get_db
from app.ingest.symbols import SYMBOLS
from app.integrations import garmin_gear as gg
from app.library import repo
from app.library.access import Share, direct_items, scope_token, shared_links, shares_for
from app.library.styles import Resolver, load_links, load_styles, load_visibility

FORMAT_VERSION = 8  # 7: "wx" (weather during the tour), 8: "gear" (Garmin equipment)
FIELDS = ["id", "kind", "type", "start", "dist", "dur", "moving", "asc", "name", "geom",
          "lon", "lat", "icon", "color", "pattern", "hidden", "owner", "dup", "src",
          "plan", "grp", "linked", "wx", "gear"]  # fmt: skip
# "gear": the viewer's own Garmin equipment used on the tour - [uuid, ...] or null; the
# pieces are listed in the payload's "gear" (app/integrations/garmin_gear.py)
# "wx": weather during the tour or null - [category, °C mean, °C min, °C max, mm, cm snow,
# km/h wind max, km/h gusts] (see app/integrations/weather.py)

# only full payloads are cached (a few MB each); deltas are small and cheap to rebuild
_cache: OrderedDict[tuple[int, int, str], tuple[bytes, bytes]] = OrderedDict()
_CACHE_SIZE = 4


def _round(value: float | None, digits: int = 0) -> float | int | None:
    if value is None:
        return None
    return round(value) if digits == 0 else round(value, digits)


def visible_scope_sql(user_id: int, shares: list[Share]) -> tuple[str, list[object]]:
    """WHERE fragment (items i JOIN files f) for everything ``user_id`` may see. Shares cover
    library files; Garmin data is private except activities linked into a shared folder or
    shared directly."""
    parts, params = ["i.owner_id = ?"], [user_id]
    direct = sorted(direct_items(shares))
    if direct:  # Garmin activities shared one by one
        parts.append(f"(f.source = 'garmin' AND i.id IN ({','.join('?' for _ in direct)}))")
        params += direct
    for s in shares:
        if s.kind == "garmin":
            continue
        if s.kind == "file":
            parts.append("(i.owner_id = ? AND i.file_id = ? AND f.source = 'library')")
            params += [s.owner_id, s.file_id]
        elif s.path == "":
            parts.append("(i.owner_id = ? AND f.source = 'library')")
            params.append(s.owner_id)
        else:
            # substr instead of LIKE: folder names may contain % and _
            parts.append(
                "(i.owner_id = ? AND f.source = 'library' "
                "AND (f.rel_path = ? OR substr(f.rel_path, 1, ?) = ?))"
            )
            params += [s.owner_id, s.path, len(s.path) + 1, s.path + "/"]
        if s.kind == "folder":  # the owner's Garmin activities linked into the shared folder
            parts.append(
                "(i.owner_id = ? AND f.source = 'garmin' AND EXISTS (SELECT 1 "
                "FROM garmin_links l WHERE l.item_id = i.id "
                "AND (? = '' OR l.folder = ? OR substr(l.folder, 1, ?) = ?)))"
            )
            params += [s.owner_id, s.path, s.path, len(s.path) + 1, s.path + "/"]
    return "(" + " OR ".join(parts) + ")", params


def build_payload(
    conn: sqlite3.Connection, user_id: int, since: int, client_scope: str | None
) -> tuple[int, str, bytes]:
    rev = repo.get_revision(conn)
    shares, scope = view_scope(conn, user_id)
    full = since <= 0 or since > rev or client_scope != scope
    where, params = visible_scope_sql(user_id, shares)
    rows = conn.execute(
        "SELECT i.id, i.kind, i.file_id, f.rel_path, f.source, i.owner_id, "
        "EXISTS (SELECT 1 FROM items d WHERE d.duplicate_of = i.id) AS has_twin, "
        "u.username, t.key AS type, "
        "(SELECT MAX(s.hidden) FROM merged_members m JOIN series s ON s.id = m.series_id "
        " WHERE m.item_id = i.id) AS series_hidden, "
        "i.start_time, i.distance_m, i.duration_s, i.moving_s, i.ascent_m, i.name, "
        "i.geom_overview, i.lon, i.lat, i.icon, COALESCE(ro.recorded, i.recorded) AS recorded, "
        # the viewer's own group of similar tours (groups are private)
        "(SELECT m.series_id FROM merged_members m JOIN series s ON s.id = m.series_id "
        " WHERE m.item_id = i.id AND s.owner_id = ?) AS grp, "
        # equipment (Garmin, private: only on the viewer's own tours)
        "(SELECT group_concat(ag.uuid, '|') FROM garmin_activity_gear ag "
        " WHERE ag.user_id = i.owner_id AND i.owner_id = ? "
        f" AND ag.activity_id = {gg.ITEM_ACTIVITY_SQL}) AS gear, "
        "w.cat AS wx_cat, w.temp_avg, w.temp_min, w.temp_max, w.precip, w.snow, w.wind_max, "
        "w.gust_max "
        "FROM items i JOIN files f ON f.id = i.file_id JOIN users u ON u.id = i.owner_id "
        "LEFT JOIN item_weather w ON w.item_id = i.id "
        "LEFT JOIN type_overrides o ON o.item_id = i.id "
        "LEFT JOIN recorded_overrides ro ON ro.item_id = i.id "
        "LEFT JOIN activity_types t ON t.id = COALESCE(o.type_id, i.type_id) "
        f"WHERE {where} AND i.updated_rev > ? ORDER BY i.id",
        (user_id, user_id, *params, 0 if full else since),
    ).fetchall()
    deleted: list[int] = []
    if not full:
        owners = {user_id, *(s.owner_id for s in shares)}
        marks = ",".join("?" for _ in owners)
        deleted = [
            r[0]
            for r in conn.execute(
                f"SELECT item_id FROM item_tombstones WHERE owner_id IN ({marks}) "
                "AND deleted_rev > ?",
                (*owners, since),
            )
        ]
    links = load_links(conn, {user_id})  # the viewer's own Garmin links
    foreign = shared_links(conn, shares)  # others' activities linked into shared folders
    resolver = Resolver(
        load_styles(conn, {r["owner_id"] for r in rows}), load_visibility(conn, user_id),
        links | foreign, viewer=user_id, direct=direct_items(shares),
    )  # fmt: skip
    # someone else's activity with a library twin: the twin wins only if the viewer sees it
    twins = {
        r["id"]: t[0]
        for r in rows
        if r["owner_id"] != user_id and r["source"] == "garmin" and r["has_twin"]
        for t in conn.execute("SELECT id FROM items WHERE duplicate_of = ?", (r["id"],))
    }
    if twins:
        where_twin, params_twin = visible_scope_sql(user_id, shares)
        marks = ",".join("?" for _ in twins)
        seen = {
            t[0]
            for t in conn.execute(
                f"SELECT i.id FROM items i JOIN files f ON f.id = i.file_id "
                f"WHERE {where_twin} AND i.id IN ({marks})",
                (*params_twin, *twins.values()),
            )
        }
        twins = {k: v for k, v in twins.items() if v in seen}
    types = [
        dict(r)
        for r in conn.execute(
            "SELECT key, name, icon, color, chart_order AS ord FROM activity_types ORDER BY id"
        )
    ]
    items = []
    for r in rows:
        owner, rel, file_id = r["owner_id"], r["rel_path"], r["file_id"]
        style = resolver.style(owner, rel, file_id, r["id"])
        icon = (style.icon or r["icon"]) if r["kind"] == "poi" else None
        # planned routes: their times (if any) are made up by the planner, not a date of a tour
        plan = r["kind"] == "track" and not r["recorded"]
        start, dur, moving = (
            (None, None, None) if plan else (r["start_time"], r["duration_s"], r["moving_s"])
        )
        items.append([
            r["id"], r["kind"], r["type"], _round(start), _round(r["distance_m"]),
            _round(dur), _round(moving), _round(r["ascent_m"]), r["name"],
            r["geom_overview"], _round(r["lon"], 5), _round(r["lat"], 5), icon,
            style.color, style.pattern,
            resolver.hidden(owner, rel, file_id, r["id"]) or bool(r["series_hidden"]),
            None if owner == user_id else r["username"],
            # a Garmin activity with a library twin: the library copy is shown and counted
            r["id"] in twins if owner != user_id else bool(r["has_twin"]),
            # others' linked activities belong to the shared library folder for the viewer
            r["source"] if owner == user_id else "library",
            plan,
            r["grp"],
            # in both sections: the map hides it only when both sections are switched off
            r["id"] in links and owner == user_id,
            None if plan or not r["wx_cat"] else [
                r["wx_cat"], r["temp_avg"], r["temp_min"], r["temp_max"], r["precip"],
                r["snow"], r["wind_max"], r["gust_max"],
            ],
            r["gear"].split("|") if r["gear"] else None,
        ])  # fmt: skip
    payload = {
        "v": FORMAT_VERSION,
        "rev": rev,
        "scope": scope,
        "full": full,
        "types": types,
        "symbols": {s.key: s.glyph for s in SYMBOLS},
        "fields": FIELDS,
        "gear": gg.catalogue(conn, user_id),
        "items": items,
        "deleted": deleted,
    }
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()
    return rev, scope, body


def view_scope(conn: sqlite3.Connection, user_id: int) -> tuple[list[Share], str]:
    """The viewer's shares and a token that changes whenever the set of visible things changes
    beyond the revision's deltas (shares, Garmin activities linked into shared folders)."""
    shares = shares_for(conn, user_id)
    token = scope_token(shares)
    linked = sorted(shared_links(conn, shares))
    if linked:
        token += "-" + hashlib.sha1(",".join(map(str, linked)).encode()).hexdigest()[:8]
    return shares, token


def _payload(user_id: int, since: int, client_scope: str | None) -> tuple[str, bytes, bytes]:
    """(etag, brotli, gzip)"""
    with get_db().connect() as conn:
        rev = repo.get_revision(conn)
        _, scope = view_scope(conn, user_id)
        effective_since = since if 0 < since <= rev and client_scope == scope else 0
        key = (user_id, rev, scope)
        if effective_since == 0 and key in _cache:
            _cache.move_to_end(key)
            return f'"ov{FORMAT_VERSION}-{user_id}-{rev}-{scope}-0"', *_cache[key]
        conn.execute("BEGIN")  # one snapshot for revision, items and tombstones
        try:
            built_rev, built_scope, raw = build_payload(conn, user_id, effective_since, scope)
        finally:
            conn.execute("ROLLBACK")
    br, gz = compress(raw)
    if effective_since == 0:
        _cache[(user_id, built_rev, built_scope)] = (br, gz)
        while len(_cache) > _CACHE_SIZE:
            _cache.popitem(last=False)
    return f'"ov{FORMAT_VERSION}-{user_id}-{built_rev}-{built_scope}-{effective_since}"', br, gz


def register(app: FastAPI) -> None:
    @app.get("/api/overview", include_in_schema=False)
    async def overview(request: Request, since: int = 0, scope: str | None = None) -> Response:
        user = require_user()
        etag, br, gz = await asyncio.get_running_loop().run_in_executor(
            None, _payload, user.id, since, scope
        )
        return encoded_response(request, br=br, gz=gz, etag=etag)
