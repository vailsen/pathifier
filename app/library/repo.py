"""Index queries for files, items and folders. Every mutation bumps the (global) revision
*first*, so tombstones written by the delete trigger carry the new revision."""

import sqlite3
from dataclasses import asdict, dataclass

from app.ingest.pipeline import ItemRecord

# effective "recorded" of items aliased ``i`` (the user's override wins); 0 = planned route
RECORDED_SQL = (
    "COALESCE((SELECT ro.recorded FROM recorded_overrides ro WHERE ro.item_id = i.id), "
    "i.recorded, 1)"
)

ITEM_COLUMNS = [
    "kind", "name", "description", "icon", "start_time", "end_time", "duration_s", "moving_s",
    "distance_m", "ascent_m", "descent_m", "ele_min", "ele_max", "hr_avg", "hr_max",
    "speed_avg", "power_avg", "cadence_avg", "calories", "lon_min", "lat_min", "lon_max",
    "lat_max", "geom_overview", "lon", "lat", "n_points", "recorded",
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


def bump_revision(conn: sqlite3.Connection, owner_id: int | None = None) -> int:
    """Next global revision. ``owner_id`` is kept for readability at call sites."""
    return conn.execute(
        "UPDATE revision SET value = value + 1 WHERE id = 1 RETURNING value"
    ).fetchone()[0]


def get_revision(conn: sqlite3.Connection, owner_id: int | None = None) -> int:
    return conn.execute("SELECT value FROM revision WHERE id = 1").fetchone()[0]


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
    garmin_activity_id: int | None = None,
) -> int:
    return conn.execute(
        "INSERT INTO files (owner_id, source, rel_path, sha256, size, mtime_ns, status, format, "
        "garmin_activity_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
        (owner_id, source, rel_path, sha256, size, mtime_ns, status, fmt, garmin_activity_id),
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
    fill_folder_dates(conn, owner_id)
    return True


def fill_folder_dates(conn: sqlite3.Connection, owner_id: int) -> None:
    """Creation date of newly seen folders: the oldest file inside, else now."""
    conn.execute(
        "UPDATE folders SET created_at = COALESCE("
        " (SELECT MIN(f.mtime_ns) / 1e9 FROM files f WHERE f.owner_id = folders.owner_id "
        "  AND f.source = 'library' "
        "  AND substr(f.rel_path, 1, length(folders.rel_path) + 1) = folders.rel_path || '/'),"
        " (julianday('now') - 2440587.5) * 86400.0) "
        "WHERE owner_id = ? AND created_at IS NULL",
        (owner_id,),
    )


def get_item(conn: sqlite3.Connection, item_id: int) -> sqlite3.Row | None:
    """Item with file, owner and effective type. Callers check access (``access.permission``)."""
    return conn.execute(
        "SELECT i.*, f.rel_path, f.source, f.sha256, f.format, f.status AS file_status, "
        "u.username AS owner_name, t.key AS type_key, t.name AS type_name, "
        "t.color AS type_color, t.icon AS type_icon, o.type_id AS type_override, "
        "COALESCE(ro.recorded, i.recorded) AS is_recorded, ro.recorded AS recorded_override "
        "FROM items i JOIN files f ON f.id = i.file_id JOIN users u ON u.id = i.owner_id "
        "LEFT JOIN type_overrides o ON o.item_id = i.id "
        "LEFT JOIN recorded_overrides ro ON ro.item_id = i.id "
        "LEFT JOIN activity_types t ON t.id = COALESCE(o.type_id, i.type_id) "
        "WHERE i.id = ?",
        (item_id,),
    ).fetchone()


def get_file(conn: sqlite3.Connection, file_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT f.*, u.username AS owner_name FROM files f JOIN users u ON u.id = f.owner_id "
        "WHERE f.id = ?",
        (file_id,),
    ).fetchone()
