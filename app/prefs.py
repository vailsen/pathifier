"""Small per-user preferences in ``users.settings_json`` (display choices, not data)."""

import json
import sqlite3

from app.config import Settings
from app.i18n import CHOICES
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


SOURCES = ("library", "garmin", "plans")  # plans: planned routes (any source)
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
    """Sections switched off as a whole ("library", "garmin", "plans" = planned routes). The
    visibility of the items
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


# on foot: tempo as min/km, on wheels and everything else km/h - unless the user switched
PACE_DEFAULT = ("hiking", "walking", "running", "trail_running")


def pace_types(conn: sqlite3.Connection, user_id: int) -> set[str]:
    """Activity types whose tempo the user reads as pace (min/km) instead of km/h: the defaults,
    changed by the user's own choices per type (``pace``: {type: bool})."""
    data = _load(conn, user_id)
    out = set(PACE_DEFAULT)
    old = data.get("pace_types")  # before per-type choices: the types switched to pace
    if isinstance(old, list):
        out |= {t for t in old if isinstance(t, str)}
    choices = data.get("pace")
    if isinstance(choices, dict):
        for key, pace in choices.items():
            if isinstance(key, str) and isinstance(pace, bool):
                (out.add if pace else out.discard)(key)
    return out


def set_pace(conn: sqlite3.Connection, user_id: int, type_key: str | None, pace: bool) -> None:
    choices = _load(conn, user_id).get("pace")
    choices = dict(choices) if isinstance(choices, dict) else {}
    choices[type_key or "other"] = pace
    set_pref(conn, user_id, "pace", choices)


# the health widgets of the dashboard (Garmin): all shown unless the user hid them
WELLNESS_WIDGETS = ("hr", "hrv", "weight", "vo2max", "sleep", "bp", "steps", "recovery")


def hidden_widgets(conn: sqlite3.Connection, user_id: int) -> list[str]:
    data = _load(conn, user_id).get("hidden_widgets")
    return [w for w in WELLNESS_WIDGETS if isinstance(data, list) and w in data]


def set_hidden_widgets(conn: sqlite3.Connection, user_id: int, hidden: object) -> list[str]:
    keys = set(hidden) if isinstance(hidden, list) else set()
    result = [w for w in WELLNESS_WIDGETS if w in keys]
    set_pref(conn, user_id, "hidden_widgets", result)
    return result


STATS_TABS = ("tours", "health")


SIDEBAR_TABS = ("library", "garmin")


def sidebar_tab(conn: sqlite3.Connection, user_id: int) -> str:
    """The map's sidebar tab (Bibliothek / Garmin) the user had open last."""
    tab = _load(conn, user_id).get("sidebar_tab")
    return tab if tab in SIDEBAR_TABS else SIDEBAR_TABS[0]


def set_sidebar_tab(conn: sqlite3.Connection, user_id: int, tab: object) -> None:
    if tab in SIDEBAR_TABS and tab != sidebar_tab(conn, user_id):
        set_pref(conn, user_id, "sidebar_tab", tab)


def stats_tab(conn: sqlite3.Connection, user_id: int) -> str:
    """The tab of the statistics page the user looked at last."""
    tab = _load(conn, user_id).get("stats_tab")
    return tab if tab in STATS_TABS else STATS_TABS[0]


def set_stats_tab(conn: sqlite3.Connection, user_id: int, tab: object) -> None:
    if tab in STATS_TABS:
        set_pref(conn, user_id, "stats_tab", tab)


# health charts: a moving average over this many months on top of the single values
SMOOTH_MONTHS = (1, 2, 3, 6, 12)
SMOOTH_DEFAULT = {"on": False, "months": 3}


def wellness_smooth(conn: sqlite3.Connection, user_id: int) -> dict:
    data = _load(conn, user_id).get("wellness_smooth")
    data = data if isinstance(data, dict) else {}
    months = data.get("months")
    return {
        "on": data.get("on") is True,
        "months": months if months in SMOOTH_MONTHS else SMOOTH_DEFAULT["months"],
    }


def set_wellness_smooth(conn: sqlite3.Connection, user_id: int, value: object) -> dict:
    value = value if isinstance(value, dict) else {}
    months = value.get("months")
    clean = {
        "on": value.get("on") is True,
        "months": months if months in SMOOTH_MONTHS else SMOOTH_DEFAULT["months"],
    }
    set_pref(conn, user_id, "wellness_smooth", clean)
    return clean


def language(conn: sqlite3.Connection, user_id: int) -> str:
    """auto (the browser's language, default) | de | en."""
    value = _load(conn, user_id).get("language")
    return value if value in CHOICES else "auto"


def set_language(conn: sqlite3.Connection, user_id: int, value: object) -> None:
    if value in CHOICES:
        set_pref(conn, user_id, "language", value)


THEMES = ("light", "dark", "auto")


def theme(conn: sqlite3.Connection, user_id: int) -> str:
    """light (default) | dark | auto (follows the device)."""
    value = _load(conn, user_id).get("theme")
    return value if value in THEMES else "light"


def set_theme(conn: sqlite3.Connection, user_id: int, value: object) -> None:
    if value in THEMES:
        set_pref(conn, user_id, "theme", value)


MAP_THEMES = ("app", "light", "dark")


def map_theme(conn: sqlite3.Connection, user_id: int) -> str:
    """The basemap's look on its own: app (follows light/dark of the app, default), light or
    dark. (The old switch "dark_map: false" meant a light map in dark mode: light.)"""
    data = _load(conn, user_id)
    value = data.get("map_theme")
    if value in MAP_THEMES:
        return value
    return "light" if data.get("dark_map") is False else "app"


def set_map_theme(conn: sqlite3.Connection, user_id: int, value: object) -> None:
    if value in MAP_THEMES:
        set_pref(conn, user_id, "map_theme", value)


def plan(conn: sqlite3.Connection, user_id: int) -> dict:
    """Route planner: last profile and the parameters per profile ({profile, options: {p: {}}})."""
    raw = _load(conn, user_id).get("plan")
    if not isinstance(raw, dict):
        return {"profile": None, "options": {}}
    options = raw.get("options") if isinstance(raw.get("options"), dict) else {}
    return {"profile": raw.get("profile") if isinstance(raw.get("profile"), str) else None,
            "options": {k: v for k, v in options.items() if isinstance(v, dict)}}  # fmt: skip


def set_plan(conn: sqlite3.Connection, user_id: int, profile: str, options: dict) -> None:
    current = plan(conn, user_id)
    current["profile"] = profile
    current["options"][profile] = options
    set_pref(conn, user_id, "plan", current)


# Einkehr: words a good place to stop has in its name (or kind) - preferred in the planner
STOP_WORDS_DEFAULT = ["Biergarten", "Besen", "Strauß", "Gasthof", "Gasthaus", "Wirtshaus", "Hütte"]


def stop_words(conn: sqlite3.Connection, user_id: int) -> list[str]:
    raw = _load(conn, user_id).get("stop_words")
    if not isinstance(raw, list):
        return list(STOP_WORDS_DEFAULT)
    return [w for w in raw if isinstance(w, str) and w]


def set_stop_words(conn: sqlite3.Connection, user_id: int, words: object) -> list[str]:
    out: list[str] = []
    for w in words if isinstance(words, list) else []:
        w = str(w).strip()[:40]
        if w and w.lower() not in {o.lower() for o in out}:
            out.append(w)
    out = out[:30]
    set_pref(conn, user_id, "stop_words", out)
    return out


def default_loop(conn: sqlite3.Connection, user_id: int) -> int | None:
    """The home loop (group) the statistics' fitness card opens with."""
    value = _load(conn, user_id).get("default_loop")
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def set_default_loop(conn: sqlite3.Connection, user_id: int, group_id: object) -> None:
    ok = isinstance(group_id, int) and not isinstance(group_id, bool) and group_id > 0
    set_pref(conn, user_id, "default_loop", group_id if ok else None)
