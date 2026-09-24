"""Indexing of the sync-owned Garmin folder (``/data/users/<u>/garmin``)."""

import sqlite3
from collections.abc import Callable
from pathlib import Path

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
