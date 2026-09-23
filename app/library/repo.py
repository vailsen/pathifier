"""Index queries for files, items and folders. Every mutation bumps the owner's revision
*first*, so tombstones written by the delete trigger carry the new revision."""

import sqlite3
from dataclasses import asdict, dataclass

from app.ingest.pipeline import ItemRecord

ITEM_COLUMNS = [
    "kind", "name", "description", "icon", "start_time", "end_time", "duration_s", "moving_s",
    "distance_m", "ascent_m", "descent_m", "ele_min", "ele_max", "hr_avg", "hr_max",
    "speed_avg", "power_avg", "cadence_avg", "calories", "lon_min", "lat_min", "lon_max",
    "lat_max", "geom_overview", "lon", "lat", "n_points",
]  # fmt: skip


@dataclass(frozen=True)
class FileRow:
    id: int
    rel_path: str
    sha256: str | None
    size: int
    mtime_ns: int
    status: str
    format: str | None
    error: str | None


def bump_revision(conn: sqlite3.Connection, owner_id: int) -> int:
    return conn.execute(
        "INSERT INTO library_state (owner_id, revision) VALUES (?, 1) "
        "ON CONFLICT (owner_id) DO UPDATE SET revision = revision + 1 RETURNING revision",
        (owner_id,),
    ).fetchone()[0]


def get_revision(conn: sqlite3.Connection, owner_id: int) -> int:
    row = conn.execute(
        "SELECT revision FROM library_state WHERE owner_id = ?", (owner_id,)
    ).fetchone()
    return row[0] if row else 0


def type_ids(conn: sqlite3.Connection) -> dict[str, int]:
    return {r["key"]: r["id"] for r in conn.execute("SELECT id, key FROM activity_types")}


def library_files(
    conn: sqlite3.Connection, owner_id: int, source: str = "library"
) -> dict[str, FileRow]:
    rows = conn.execute(
        "SELECT id, rel_path, sha256, size, mtime_ns, status, format, error FROM files "
        "WHERE owner_id = ? AND source = ?",
        (owner_id, source),
    )
    return {r["rel_path"]: FileRow(**dict(r)) for r in rows}


def insert_file(
    conn: sqlite3.Connection,
    owner_id: int,
    rel_path: str,
    *,
    sha256: str | None,
    size: int,
    mtime_ns: int,
    status: str,
    fmt: str | None,
    source: str = "library",
) -> int:
    return conn.execute(
        "INSERT INTO files (owner_id, source, rel_path, sha256, size, mtime_ns, status, format) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
        (owner_id, source, rel_path, sha256, size, mtime_ns, status, fmt),
    ).fetchone()[0]


def update_file(conn: sqlite3.Connection, file_id: int, **fields: object) -> None:
    allowed = {"rel_path", "sha256", "size", "mtime_ns", "status", "format", "error"}
    assert fields and set(fields) <= allowed, fields
    sets = ", ".join(f"{k} = ?" for k in fields)
    conn.execute(f"UPDATE files SET {sets} WHERE id = ?", (*fields.values(), file_id))


def delete_file(conn: sqlite3.Connection, file_id: int) -> None:
    conn.execute("DELETE FROM files WHERE id = ?", (file_id,))


def clear_items(conn: sqlite3.Connection, file_id: int) -> None:
    conn.execute("DELETE FROM items WHERE file_id = ?", (file_id,))


def replace_items(
    conn: sqlite3.Connection,
    owner_id: int,
    file_id: int,
    records: list[ItemRecord],
    rev: int,
    types: dict[str, int],
) -> None:
    """Update items in place by position, so ids (and later notes/styles) survive edits."""
    existing = {
        r[0] for r in conn.execute("SELECT idx_in_file FROM items WHERE file_id = ?", (file_id,))
    }
    cols = ", ".join(ITEM_COLUMNS)
    placeholders = ", ".join("?" for _ in ITEM_COLUMNS)
    updates = ", ".join(f"{c} = ?" for c in ITEM_COLUMNS)
    for idx, rec in enumerate(records):
        data = asdict(rec)
        values = [data[c] for c in ITEM_COLUMNS]
        type_id = types.get(rec.type_key) if rec.type_key else None
        if idx in existing:
            conn.execute(
                f"UPDATE items SET {updates}, type_id = ?, updated_rev = ? "
                "WHERE file_id = ? AND idx_in_file = ?",
                (*values, type_id, rev, file_id, idx),
            )
        else:
            conn.execute(
                f"INSERT INTO items (file_id, owner_id, idx_in_file, type_id, updated_rev, {cols}) "
                f"VALUES (?, ?, ?, ?, ?, {placeholders})",
                (file_id, owner_id, idx, type_id, rev, *values),
            )
    conn.execute(
        "DELETE FROM items WHERE file_id = ? AND idx_in_file >= ?", (file_id, len(records))
    )


def touch_items_of_files(conn: sqlite3.Connection, file_ids: list[int], rev: int) -> None:
    """Mark items as changed (e.g. after a move, their folder changed)."""
    conn.executemany(
        "UPDATE items SET updated_rev = ? WHERE file_id = ?", [(rev, f) for f in file_ids]
    )


def set_folders(conn: sqlite3.Connection, owner_id: int, folders: set[str]) -> bool:
    current = {
        r[0] for r in conn.execute("SELECT rel_path FROM folders WHERE owner_id = ?", (owner_id,))
    }
    if current == folders:
        return False
    conn.executemany(
        "DELETE FROM folders WHERE owner_id = ? AND rel_path = ?",
        [(owner_id, f) for f in current - folders],
    )
    conn.executemany(
        "INSERT INTO folders (owner_id, rel_path) VALUES (?, ?)",
        [(owner_id, f) for f in folders - current],
    )
    return True


def get_item(conn: sqlite3.Connection, owner_id: int, item_id: int) -> sqlite3.Row | None:
    """Item with its file and type; None if it does not exist or belongs to someone else."""
    return conn.execute(
        "SELECT i.*, f.rel_path, f.source, f.sha256, f.format, f.status AS file_status, "
        "t.key AS type_key, t.name AS type_name, t.color AS type_color, t.icon AS type_icon "
        "FROM items i JOIN files f ON f.id = i.file_id "
        "LEFT JOIN activity_types t ON t.id = i.type_id "
        "WHERE i.id = ? AND i.owner_id = ?",
        (item_id, owner_id),
    ).fetchone()
