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


SOURCES = ("library", "garmin")
_VIEW_LIMIT = 4000  # bytes: display choices only, never data


def map_view(conn: sqlite3.Connection, user_id: int) -> dict | None:
    """The overview map's display settings (layers, filter chips), the same on every device."""
    data = _load(conn, user_id).get("map_view")
    return data if isinstance(data, dict) else None


def set_map_view(conn: sqlite3.Connection, user_id: int, view: object) -> None:
    if not isinstance(view, dict) or len(json.dumps(view)) > _VIEW_LIMIT:
        return
    clean = {k: view[k] for k in ("map", "chips") if isinstance(view.get(k), dict)}
    set_pref(conn, user_id, "map_view", clean)


def hidden_sources(conn: sqlite3.Connection, user_id: int) -> list[str]:
    """Sections switched off as a whole ("library", "garmin"). The visibility of the items
    inside stays as it is and comes back when the section is switched on again."""
    data = _load(conn, user_id).get("hidden_sources")
    return [s for s in SOURCES if isinstance(data, list) and s in data]


def set_source_hidden(conn: sqlite3.Connection, user_id: int, source: str, hidden: bool) -> list:
    if source not in SOURCES:
        raise ValueError(source)
    current = set(hidden_sources(conn, user_id))
    current = current | {source} if hidden else current - {source}
    result = [s for s in SOURCES if s in current]
    set_pref(conn, user_id, "hidden_sources", result)
    return result


DRAWER_WIDTH = (320, 260, 640)  # default, min, max in px


def drawer_width(conn: sqlite3.Connection, user_id: int) -> int:
    """Width of the navigation drawer (dragged by the user, the same on every device)."""
    value = _load(conn, user_id).get("drawer_width")
    default, low, high = DRAWER_WIDTH
    return min(high, max(low, int(value))) if isinstance(value, int | float) else default


def set_drawer_width(conn: sqlite3.Connection, user_id: int, width: object) -> int | None:
    if not isinstance(width, int | float):
        return None
    _, low, high = DRAWER_WIDTH
    clamped = min(high, max(low, int(width)))
    set_pref(conn, user_id, "drawer_width", clamped)
    return clamped


PACE_DEFAULT = ("running", "trail_running")  # these show tempo as min/km unless changed


def pace_types(conn: sqlite3.Connection, user_id: int) -> set[str]:
    """Activity types whose tempo the user reads as pace (min/km) instead of km/h."""
    data = _load(conn, user_id).get("pace_types")
    return {t for t in data if isinstance(t, str)} if isinstance(data, list) else set(PACE_DEFAULT)


def set_pace(conn: sqlite3.Connection, user_id: int, type_key: str | None, pace: bool) -> None:
    current = pace_types(conn, user_id)
    key = type_key or "other"
    current = current | {key} if pace else current - {key}
    set_pref(conn, user_id, "pace_types", sorted(current))
