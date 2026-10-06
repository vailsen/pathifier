"""Small per-user preferences in ``users.settings_json`` (display choices, not data)."""

import json
import sqlite3

from app.config import Settings
from app.integrations.geocode import PROVIDERS
from app.library.tree import FILE_SORTS, FOLDER_SORTS, TreeSort


def _load(conn: sqlite3.Connection, user_id: int) -> dict:
    row = conn.execute("SELECT settings_json FROM users WHERE id = ?", (user_id,)).fetchone()
    try:
        data = json.loads(row[0]) if row else {}
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


def set_pref(conn: sqlite3.Connection, user_id: int, key: str, value: object) -> None:
    data = _load(conn, user_id)
    data[key] = value
    conn.execute("UPDATE users SET settings_json = ? WHERE id = ?", (json.dumps(data), user_id))


def geocoder(conn: sqlite3.Connection, user_id: int, settings: Settings) -> str:
    """photon | nominatim | off: the user's choice, else the server default."""
    if settings.geocoder == "off":
        return "off"  # switched off by the admin for everyone
    choice = _load(conn, user_id).get("geocoder")
    return choice if choice in PROVIDERS else settings.geocoder


def tree_sort(conn: sqlite3.Connection, user_id: int) -> TreeSort:
    """How the library trees are sorted (files and folders separately)."""
    data = _load(conn, user_id).get("tree_sort")
    data = data if isinstance(data, dict) else {}
    files, folders = data.get("files"), data.get("folders")
    return TreeSort(
        files if files in FILE_SORTS else "name", folders if folders in FOLDER_SORTS else "name"
    )


def set_tree_sort(conn: sqlite3.Connection, user_id: int, sort: TreeSort) -> None:
    set_pref(conn, user_id, "tree_sort", {"files": sort.files, "folders": sort.folders})
