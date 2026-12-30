"""Groups of similar tours (series) and favourite segments: data for the group dialog.

Both are private to their owner (they may contain Garmin activities).
"""

import asyncio
import json
import sqlite3
from dataclasses import dataclass

from app.auth.users import User
from app.config import get_settings
from app.db import Database
from app.i18n import group_name, tr
from app.library import repo
from app.library.access import direct_items, shared_links, shares_for
from app.library.colors import tour_shade
from app.library.organise import Forbidden, Target, update_hidden
from app.library.segments import (
    EFFORT_VERSION,
    compute_efforts,
    near_on_overview,
    reference_length,
)
from app.library.styles import Resolver, load_links, load_styles, load_visibility

GROUP_SPREAD = 1.6  # stronger shades than on the overview map: a group is one type, one route

MEMBER_SQL = (
    "SELECT i.id, i.owner_id, i.name, i.start_time, i.distance_m, i.duration_s, i.moving_s, "
    "i.speed_avg, i.ascent_m, i.hr_avg, i.power_avg, i.file_id, i.idx_in_file, i.geom_overview, "
    "f.rel_path, f.source, f.sha256, f.size, f.mtime_ns, u.username AS owner_name, t.color, "
    "t.name AS type_name, t.key AS type_key "
    "FROM items i JOIN files f ON f.id = i.file_id JOIN users u ON u.id = i.owner_id "
    "LEFT JOIN type_overrides o ON o.item_id = i.id "
    "LEFT JOIN activity_types t ON t.id = COALESCE(o.type_id, i.type_id) "
)


@dataclass(frozen=True)
class Group:
    id: int
    name: str
    hidden: bool
    count: int
    parts: int = 0  # groups merged into this one by hand (0: not merged)
    favorite: bool = False  # listed in the sidebar (the rest under "Alle …")


@dataclass(frozen=True)
class Segment:
    id: int
    name: str
    a: tuple[float, float]  # (lat, lon)
    b: tuple[float, float]
    distance_m: float
    series_id: int | None
    favorite: bool = False


# a shown group (merged parts resolved): name, hidden flag, tour count and number of parts
GROUP_SQL = (
    "SELECT s.id, s.name, s.hidden, s.favorite, "
    "(SELECT count(*) FROM merged_members x WHERE x.series_id = s.id) AS n, "
    "(SELECT count(*) FROM series p WHERE p.merged_into = s.id) AS parts FROM series s "
)


def _group(row: sqlite3.Row | None) -> Group | None:
    if row is None:
        return None
    return Group(row["id"], group_name(row["name"]), bool(row["hidden"]), row["n"], row["parts"],
                 bool(row["favorite"]))  # fmt: skip


def group_of(conn: sqlite3.Connection, user_id: int, item_id: int) -> Group | None:
    return _group(conn.execute(
        GROUP_SQL + "JOIN merged_members m ON m.series_id = s.id "
        "WHERE m.item_id = ? AND s.owner_id = ?",
        (item_id, user_id),
    ).fetchone())  # fmt: skip


def get_group(conn: sqlite3.Connection, user_id: int, series_id: int) -> Group | None:
    """The shown group; the id of a merged part leads to the group it was merged into."""
    return _group(conn.execute(
        GROUP_SQL + "WHERE s.id = (SELECT COALESCE(merged_into, id) FROM series WHERE id = ?) "
        "AND s.owner_id = ?",
        (series_id, user_id),
    ).fetchone())  # fmt: skip


def list_groups(conn: sqlite3.Connection, user_id: int) -> list[Group]:
    """The user's shown groups (merged parts inside their group), biggest first."""
    rows = conn.execute(
        GROUP_SQL + "WHERE s.owner_id = ? AND s.merged_into IS NULL", (user_id,)
    ).fetchall()
    found = [g for g in map(_group, rows) if g and g.count]
    return sorted(found, key=lambda g: (-g.count, g.name.casefold()))


def members(conn: sqlite3.Connection, user_id: int, series_id: int) -> list[dict]:
    """The group's tours with their whole-track metrics and visibility, newest first."""
    rows = conn.execute(
        MEMBER_SQL
        + "JOIN merged_members m ON m.item_id = i.id JOIN series s ON s.id = m.series_id "
        "WHERE m.series_id = ? AND s.owner_id = ? ORDER BY i.start_time DESC",
        (series_id, user_id),
    ).fetchall()
    resolver = Resolver(
        load_styles(conn, {user_id}), load_visibility(conn, user_id), load_links(conn, {user_id})
    )
    out = []
    for r in rows:
        style = resolver.style(user_id, r["rel_path"], r["file_id"], r["id"])
        out.append({
            "id": r["id"], "name": r["name"] or tr("Ohne Titel"), "start": r["start_time"],
            "distance_m": r["distance_m"], "duration_s": r["duration_s"],
            "moving_s": r["moving_s"],
            "speed_kmh": r["speed_avg"] * 3.6 if r["speed_avg"] else None,
            "ascent_m": r["ascent_m"], "hr_avg": r["hr_avg"], "power_avg": r["power_avg"],
            "hidden": resolver.hidden(user_id, r["rel_path"], r["file_id"], r["id"]),
            "src": r["source"], "rel_path": r["rel_path"], "type_key": r["type_key"],
            # an own colour per tour (shade of the type colour), unless the user styled it
            "color": style.color or tour_shade(r["color"] or "#6B7280", r["id"], GROUP_SPREAD),
        })  # fmt: skip
    return out


def collection(conn: sqlite3.Connection, user_id: int, item_ids: list[int]) -> list[dict]:
    """Any set of tours the viewer may see (e.g. one bar of the statistics chart), shaped like
    group members, newest first. Ids the viewer cannot see are dropped."""
    from app.api.overview import visible_scope_sql  # the overview's own access rule

    if not item_ids:
        return []
    shares = shares_for(conn, user_id)
    scope, params = visible_scope_sql(user_id, shares)
    rows: list[sqlite3.Row] = []
    for chunk in range(0, len(item_ids), 500):
        ids = item_ids[chunk : chunk + 500]
        rows += conn.execute(
            MEMBER_SQL + f"WHERE i.kind = 'track' AND {scope} "
            f"AND i.id IN ({','.join('?' for _ in ids)})",
            (*params, *ids),
        ).fetchall()
    rows.sort(key=lambda r: r["start_time"] or 0, reverse=True)
    owners = {r["owner_id"] for r in rows}
    resolver = Resolver(
        load_styles(conn, owners), load_visibility(conn, user_id),
        load_links(conn, {user_id}) | shared_links(conn, shares), viewer=user_id,
        direct=direct_items(shares),
    )  # fmt: skip
    return [
        {
            "id": r["id"], "name": r["name"] or tr("Ohne Titel"), "start": r["start_time"],
            "distance_m": r["distance_m"], "duration_s": r["duration_s"],
            "moving_s": r["moving_s"],
            "speed_kmh": r["speed_avg"] * 3.6 if r["speed_avg"] else None,
            "ascent_m": r["ascent_m"], "hr_avg": r["hr_avg"], "power_avg": r["power_avg"],
            "hidden": resolver.hidden(r["owner_id"], r["rel_path"], r["file_id"], r["id"]),
            "src": r["source"], "rel_path": r["rel_path"], "type_key": r["type_key"],
            "color": resolver.style(r["owner_id"], r["rel_path"], r["file_id"], r["id"]).color
            or tour_shade(r["color"] or "#6B7280", r["id"], GROUP_SPREAD),
        }
        for r in rows
    ]  # fmt: skip


def visibility(conn: sqlite3.Connection, user_id: int, item_ids: list[int]) -> list[dict]:
    """[{id, hidden}] for the viewer's own items (as the eye toggle sees them)."""
    if not item_ids:
        return []
    resolver = Resolver(
        load_styles(conn, {user_id}), load_visibility(conn, user_id), load_links(conn, {user_id})
    )
    rows = conn.execute(
        "SELECT i.id, i.file_id, f.rel_path FROM items i JOIN files f ON f.id = i.file_id "
        f"WHERE i.owner_id = ? AND i.id IN ({','.join('?' for _ in item_ids)})",
        (user_id, *item_ids),
    ).fetchall()
    return [{"id": r["id"], "hidden": resolver.hidden(user_id, r["rel_path"], r["file_id"],
                                                      r["id"])} for r in rows]  # fmt: skip


def show_items(db: Database, user: User, items: list[tuple[int, str]]) -> None:
    """Make the user's own tours ``[(item id, rel path)]`` visible: their own hide setting goes;
    one still hidden by its file or folder gets an explicit "shown" (the user asked to see it)."""
    for item_id, rel in items:
        update_hidden(db, user, Target(user.id, "item", str(item_id), rel), None)
    if not items:
        return
    with db.connect() as conn:
        still = [r for r in visibility(conn, user.id, [i for i, _ in items]) if r["hidden"]]
    rels = dict(items)
    for r in still:
        update_hidden(db, user, Target(user.id, "item", str(r["id"]), rels[r["id"]]), False)


def set_member_visibility(
    db: Database, user: User, series_id: int, show: set[int] | None, hide: set[int]
) -> None:
    """Show ``show`` (None: all members) and hide ``hide`` - per viewer, like the eye toggle."""
    with db.connect() as conn:
        if get_group(conn, user.id, series_id) is None:
            raise Forbidden(tr("Diese Gruppe gibt es nicht (mehr)."))
        rows = {r["id"]: r for r in conn.execute(
            "SELECT i.id, f.rel_path FROM merged_members m JOIN items i ON i.id = m.item_id "
            "JOIN files f ON f.id = i.file_id WHERE m.series_id = ?", (series_id,))}  # fmt: skip
    show_items(db, user, [(i, rows[i]["rel_path"]) for i in (set(rows) if show is None
                                                             else show & set(rows))])  # fmt: skip
    for item_id in hide & set(rows):
        update_hidden(db, user, Target(user.id, "item", str(item_id), rows[item_id]["rel_path"]),
                      True)  # fmt: skip


# ------------------------------------------------------------------ segments


def list_segments(conn: sqlite3.Connection, user_id: int) -> list[Segment]:
    return [
        Segment(
            r["id"],
            r["name"],
            (r["a_lat"], r["a_lon"]),
            (r["b_lat"], r["b_lon"]),
            r["distance_m"],
            r["series_id"],
            bool(r["favorite"]),
        )
        for r in conn.execute(
            "SELECT * FROM segments WHERE owner_id = ? ORDER BY name COLLATE NOCASE", (user_id,)
        )
    ]


def segments_for_group(conn: sqlite3.Connection, user_id: int, series_id: int) -> list[Segment]:
    """Saved segments that tours of this group pass (drawn here, or anywhere on their way)."""
    geoms = [r[0] for r in conn.execute(
        "SELECT i.geom_overview FROM merged_members m JOIN items i ON i.id = m.item_id "
        "WHERE m.series_id = ?", (series_id,))]  # fmt: skip
    return [
        s for s in list_segments(conn, user_id)
        if s.series_id == series_id or any(near_on_overview(g, s.a, s.b) for g in geoms)
    ]  # fmt: skip


def get_segment(conn: sqlite3.Connection, user_id: int, segment_id: int) -> Segment | None:
    return next((s for s in list_segments(conn, user_id) if s.id == segment_id), None)


def save_segment(
    db: Database,
    user: User,
    name: str,
    a: tuple[float, float],
    b: tuple[float, float],
    distance_m: float,
    series_id: int | None,
) -> int:
    name = name.strip()
    if not name:
        raise ValueError(tr("Bitte einen Namen angeben."))
    with db.transaction() as conn:
        return conn.execute(
            "INSERT INTO segments (owner_id, name, a_lat, a_lon, b_lat, b_lon, distance_m, "
            "series_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
            (user.id, name, a[0], a[1], b[0], b[1], distance_m, series_id),
        ).fetchone()[0]


def set_group_favorite(db: Database, user: User, series_id: int, on: bool) -> None:
    with db.transaction() as conn:
        conn.execute(
            "UPDATE series SET favorite = ? WHERE id = ? AND owner_id = ?",
            (int(on), series_id, user.id),
        )


def set_segment_favorite(db: Database, user: User, segment_id: int, on: bool) -> None:
    with db.transaction() as conn:
        conn.execute(
            "UPDATE segments SET favorite = ? WHERE id = ? AND owner_id = ?",
            (int(on), segment_id, user.id),
        )


def rename_segment(db: Database, user: User, segment_id: int, name: str) -> None:
    name = name.strip()
    if not name:
        raise ValueError(tr("Bitte einen Namen angeben."))
    with db.transaction() as conn:
        conn.execute(
            "UPDATE segments SET name = ? WHERE id = ? AND owner_id = ?",
            (name, segment_id, user.id),
        )


def delete_segment(db: Database, user: User, segment_id: int) -> None:
    with db.transaction() as conn:
        conn.execute("DELETE FROM segments WHERE id = ? AND owner_id = ?", (segment_id, user.id))


def segment_length(conn: sqlite3.Connection, item_id: int, a, b) -> float:
    row = conn.execute("SELECT geom_overview FROM items WHERE id = ?", (item_id,)).fetchone()
    return reference_length(row[0] if row else "", a, b)


def _candidates(
    conn: sqlite3.Connection, user_id: int, a, b, among: list[int] | None
) -> list[sqlite3.Row]:
    """Recorded tours of the user that may pass A and B (bounding box, then the overview line)."""
    margin = 0.003  # ~300 m
    lat_lo, lat_hi = min(a[0], b[0]), max(a[0], b[0])
    lon_lo, lon_hi = min(a[1], b[1]), max(a[1], b[1])
    sql = (
        MEMBER_SQL + "WHERE i.owner_id = ? AND i.kind = 'track' AND f.status = 'ok' "
        f"AND i.start_time IS NOT NULL AND {repo.RECORDED_SQL} = 1 "
        "AND NOT EXISTS (SELECT 1 FROM items d WHERE d.duplicate_of = i.id) "
        "AND i.lat_min <= ? AND i.lat_max >= ? AND i.lon_min <= ? AND i.lon_max >= ? "
    )
    params: list = [user_id, lat_lo + margin, lat_hi - margin, lon_lo + margin, lon_hi - margin]
    if among is not None:
        sql += f"AND i.id IN ({','.join('?' for _ in among)}) "
        params += among
    rows = conn.execute(sql + "ORDER BY i.start_time DESC", params).fetchall()
    return [r for r in rows if near_on_overview(r["geom_overview"], a, b)]


def _sig(r: sqlite3.Row) -> str:
    """What a cached effort depends on: the file's content, the tour's place in it, the code."""
    content = r["sha256"] or f"{r['size']}-{r['mtime_ns']}"
    return f"{EFFORT_VERSION}:{content}:{r['idx_in_file']}"


async def _compute(
    db: Database, pool, rows: list[sqlite3.Row], a, b, ref_m: float, cache: int | None
) -> dict[int, dict | None]:
    """Effort (or None) per candidate row; with ``cache`` (a saved segment's id) only the tours
    not computed before - or changed since - are parsed, and their results are kept."""
    found: dict[int, dict | None] = {}
    if cache is not None and rows:
        with db.connect() as conn:
            known = {
                r["item_id"]: (r["sig"], r["effort"])
                for r in conn.execute(
                    "SELECT item_id, sig, effort FROM segment_efforts WHERE segment_id = ?",
                    (cache,),
                )
            }
        for r in rows:
            hit = known.get(r["id"])
            if hit and hit[0] == _sig(r):
                found[r["id"]] = json.loads(hit[1]) if hit[1] else None
    users_dir = get_settings().users_dir
    todo = [r for r in rows if r["id"] not in found]
    jobs = [
        (r["id"], str(users_dir / r["owner_name"] / r["source"] / r["rel_path"]), r["idx_in_file"])
        for r in todo
    ]
    if not jobs:
        return found
    # spread over the worker processes: a long history parses in parallel
    workers = max(1, getattr(pool, "_max_workers", 1))
    chunks = [jobs[i::workers] for i in range(workers) if jobs[i::workers]]
    loop = asyncio.get_running_loop()
    fresh: dict[int, dict | None] = {}
    for part in await asyncio.gather(*(
        loop.run_in_executor(pool, compute_efforts, chunk, tuple(a), tuple(b), ref_m)
        for chunk in chunks
    )):  # fmt: skip
        fresh.update(part)
    found.update(fresh)
    if cache is not None:
        with db.transaction() as conn:
            if conn.execute("SELECT 1 FROM segments WHERE id = ?", (cache,)).fetchone():
                conn.executemany(
                    "INSERT OR REPLACE INTO segment_efforts (segment_id, item_id, sig, effort) "
                    "VALUES (?, ?, ?, ?)",
                    [(cache, r["id"], _sig(r), json.dumps(e) if (e := fresh.get(r["id"])) else None)
                     for r in todo],
                )  # fmt: skip
    return found


async def efforts(
    db: Database,
    pool,
    user_id: int,
    a,
    b,
    ref_m: float,
    among: list[int] | None = None,
    cache: int | None = None,
) -> list[dict]:
    """Every recorded tour of the user (or only ``among``) on the segment A → B, with the
    metrics of that stretch; tours that do not pass both points are left out. ``cache``: the
    saved segment's id - its efforts are kept in ``segment_efforts``."""
    with db.connect() as conn:
        rows = _candidates(conn, user_id, a, b, among)
    found = await _compute(db, pool, rows, a, b, ref_m, cache)
    out = []
    for r in rows:
        e = found.get(r["id"])
        if e:
            out.append({
                "id": r["id"], "name": r["name"] or tr("Ohne Titel"), "src": r["source"],
                "color": tour_shade(r["color"] or "#6B7280", r["id"], GROUP_SPREAD),
                "type_name": r["type_name"], **e,
            })  # fmt: skip
    return out


async def segments_on(db: Database, pool, user_id: int, item_ids: list[int]) -> list[dict]:
    """The user's saved segments that these tours ride from A to B (cached efforts): for a light
    hint on the map. Per segment its name, length, A and B and when each tour passed it."""
    if not item_ids:
        return []
    with db.connect() as conn:
        saved = list_segments(conn, user_id)
        todo = [
            (s, rows) for s in saved if (rows := _candidates(conn, user_id, s.a, s.b, item_ids))
        ]
    out = []
    for seg, rows in todo:
        found = await _compute(db, pool, rows, seg.a, seg.b, seg.distance_m, seg.id)
        passes = {
            item_id: {"start": e["start"], "elapsed_s": e["elapsed_s"]}
            for item_id, e in found.items()
            if e
        }
        if passes:
            out.append({
                "id": seg.id, "name": seg.name, "distance_m": seg.distance_m,
                "a": list(seg.a), "b": list(seg.b), "passes": passes,
            })  # fmt: skip
    return out
