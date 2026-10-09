"""Indexing of the sync-owned Garmin folder (``/data/users/<u>/garmin``)."""

import sqlite3
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from app.config import local_tz
from app.ingest.pipeline import ItemRecord
from app.ingest.types import map_activity_type


def garmin_enricher(
    conn: sqlite3.Connection, owner_id: int
) -> Callable[[sqlite3.Connection, str, list[ItemRecord]], None]:
    """Scanner hook: Garmin's title and (more specific) activity type for each FIT."""
    meta = {
        r["activity_id"]: (r["name"], r["type_key"])
        for r in conn.execute(
            "SELECT activity_id, name, type_key FROM garmin_activities WHERE user_id = ?",
            (owner_id,),
        )
    }

    def enrich(_: sqlite3.Connection, rel_path: str, records: list[ItemRecord]) -> None:
        stem = Path(rel_path).stem
        if not stem.isdigit() or int(stem) not in meta:
            return
        name, type_key = meta[int(stem)]
        for rec in records:
            if name:
                rec.name = name
            mapped = map_activity_type(type_key)
            if mapped != "other":
                rec.type_key = mapped

    return enrich


def refresh_garmin_titles(conn: sqlite3.Connection, owner_id: int, rev: int) -> int:
    """Titles and types of already indexed Garmin activities from ``garmin_activities``
    (metadata that arrived after the files were indexed, e.g. from an export import); without
    a title: "<type> <date>" instead of nothing. Returns the number of items changed."""
    types = {r["key"]: (r["id"], r["name"]) for r in conn.execute(
        "SELECT id, key, name FROM activity_types")}  # fmt: skip
    names_by_id = {tid: name for tid, name in types.values()}
    meta = {
        r["activity_id"]: (r["name"], r["type_key"])
        for r in conn.execute(
            "SELECT activity_id, name, type_key FROM garmin_activities WHERE user_id = ?",
            (owner_id,),
        )
    }
    changes: list[tuple[str | None, int | None, int, int]] = []
    for r in conn.execute(
        "SELECT i.id, i.name, i.type_id, i.start_time, f.rel_path FROM items i "
        "JOIN files f ON f.id = i.file_id WHERE i.owner_id = ? AND f.source = 'garmin' "
        "AND i.kind = 'track'",
        (owner_id,),
    ).fetchall():
        stem = Path(r["rel_path"]).stem
        name, type_key = meta.get(int(stem), (None, None)) if stem.isdigit() else (None, None)
        type_id = r["type_id"]
        mapped = map_activity_type(type_key)
        if type_key and mapped != "other" and mapped in types:
            type_id = types[mapped][0]
        if not name:
            name = r["name"]
        if not name and r["start_time"]:
            day = datetime.fromtimestamp(r["start_time"], local_tz()).strftime("%d.%m.%Y")
            name = f"{names_by_id.get(type_id) or 'Aktivität'} {day}"
        if name != r["name"] or type_id != r["type_id"]:
            changes.append((name, type_id, rev, r["id"]))
    conn.executemany(
        "UPDATE items SET name = ?, type_id = ?, updated_rev = ? WHERE id = ?", changes
    )
    return len(changes)
