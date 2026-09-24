"""Small per-user preferences in ``users.settings_json`` (display choices, not data)."""

import json
import sqlite3

from app.config import Settings
from app.integrations.geocode import PROVIDERS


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
