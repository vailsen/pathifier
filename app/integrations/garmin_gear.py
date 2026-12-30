"""Equipment from Garmin Connect: the user's bikes, shoes, ... and which activity used which.

Read once a day at the end of the sync (``GarminService._sync_gear``): the gear list (one
request) and, per piece, the activities it was used for (one request each; retired gear only
once). Garmin's fields are unofficial: everything is parsed defensively, unknown shapes give
nothing. Bikes get a style (road, MTB, gravel, everyday) from the activities they were used
for - Garmin has no such field. Private like all Garmin data: only the owner sees it.
"""

from __future__ import annotations

import sqlite3
import time
from collections import Counter
from dataclasses import dataclass
from typing import Any

from app.i18n import tr

DAY_S = 24 * 3600

KIND_LABELS = {"shoes": "Schuhe", "bike": "Rad", "other": "Ausrüstung"}
STYLE_LABELS = {"road": "Rennrad", "mtb": "Mountainbike", "gravel": "Gravelbike", "bike": "Fahrrad"}


@dataclass(frozen=True)
class Gear:
    uuid: str
    name: str
    kind: str  # shoes | bike | other
    make: str | None = None
    model: str | None = None
    retired: bool = False
    nickname: str | None = None  # Garmin's display name, when it differs from the model


# Garmin's placeholders for "no make/model given" ("Unknown Bike", "Other Shoe", ...)
_PLACEHOLDER = ("unknown", "other", "andere", "unbekannt", "sonstige")


def _real(value: str | None) -> str | None:
    return None if value is None or any(w in value.lower() for w in _PLACEHOLDER) else value


def _text(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()[:120]
    return None


def parse_gear(raw: Any) -> list[Gear]:
    """Garmin's gear list -> Gear; entries without an id are skipped."""
    out = []
    for g in raw if isinstance(raw, list) else []:
        if not isinstance(g, dict) or not (uuid := _text(g.get("uuid"))):
            continue
        type_name = (_text(g.get("gearTypeName")) or "").lower()
        kind = "shoes" if "shoe" in type_name else "bike" if "bike" in type_name else "other"
        make, model = _real(_text(g.get("gearMakeName"))), _real(_text(g.get("gearModelName")))
        # the real thing ("Canyon Grail 7 AW") is the name; the user's display name ("Gravel")
        # is a nickname next to it
        custom = _real(_text(g.get("customMakeModel")))
        real = custom or " ".join(x for x in (make, model) if x) or None
        nick = _text(g.get("displayName"))
        name = real or nick or KIND_LABELS[kind]
        nickname = nick if nick and nick.lower() not in name.lower() else None
        retired = (_text(g.get("gearStatusName")) or "").lower() == "retired"
        out.append(Gear(uuid, name, kind, make, model, retired, nickname))
    return out


def parse_activities(raw: Any) -> list[tuple[int, str | None]]:
    """Garmin's activities of one piece of gear -> [(activity id, type key)]."""
    out = []
    for a in raw if isinstance(raw, list) else []:
        if not isinstance(a, dict):
            continue
        try:
            aid = int(a.get("activityId"))
        except (TypeError, ValueError):
            continue
        t = a.get("activityType")
        out.append((aid, _text(t.get("typeKey")) if isinstance(t, dict) else None))
    return out


# what a bike's names say it is (a nickname "Gravel", a model "Grail", "Scalpel" ...)
_NAME_STYLES = (
    (
        "gravel",
        ("gravel", "grail", "grizl", "cyclocross", "crux", "topstone", "diverge", "checkpoint"),
    ),
    (
        "mtb",
        (
            "mtb",
            "mountain",
            "trail",
            "enduro",
            "fully",
            "hardtail",
            "spectral",
            "scalpel",
            "stumpjumper",
        ),
    ),
    ("road", ("road", "rennrad", "aero", "endurace", "ultimate", "tarmac", "roubaix")),
)


def name_style(*names: str | None) -> str | None:
    text = " ".join(n for n in names if n).lower()
    for style, words in _NAME_STYLES:
        if any(w in text for w in words):
            return style
    return None


def bike_style(type_keys: list[str | None], *names: str | None) -> str:
    """What a bike is: from its names when they say it, else from what it was used for (most
    activities win)."""
    if style := name_style(*names):
        return style
    styles = Counter()
    for key in type_keys:
        k = (key or "").lower()
        if "mountain" in k or k.startswith("mtb") or "enduro" in k or "downhill" in k:
            styles["mtb"] += 1
        elif "gravel" in k or "cyclocross" in k:
            styles["gravel"] += 1
        elif "road" in k:
            styles["road"] += 1
        elif k:
            styles["bike"] += 1
    return styles.most_common(1)[0][0] if styles else "bike"


def due(conn: sqlite3.Connection, user_id: int, now: float | None = None) -> bool:
    row = conn.execute("SELECT gear_at FROM garmin_state WHERE user_id = ?", (user_id,)).fetchone()
    return row is None or row[0] is None or (now or time.time()) - row[0] > DAY_S


def store_gear(conn: sqlite3.Connection, user_id: int, gear: list[Gear], now: float) -> list[Gear]:
    """The current list (gone ones and their links removed); returns the pieces whose
    activities should be read now (active ones, retired ones never read)."""
    known = {
        r[0]: r[1]
        for r in conn.execute(
            "SELECT uuid, activities_at FROM garmin_gear WHERE user_id = ?", (user_id,)
        )
    }
    keep = {g.uuid for g in gear}
    for uuid in set(known) - keep:
        conn.execute("DELETE FROM garmin_gear WHERE user_id = ? AND uuid = ?", (user_id, uuid))
        conn.execute(
            "DELETE FROM garmin_activity_gear WHERE user_id = ? AND uuid = ?", (user_id, uuid)
        )
    for g in gear:
        conn.execute(
            "INSERT INTO garmin_gear (user_id, uuid, name, kind, make, model, retired, nickname) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (user_id, uuid) DO UPDATE SET "
            "name = excluded.name, kind = excluded.kind, make = excluded.make, "
            "model = excluded.model, retired = excluded.retired, nickname = excluded.nickname",
            (user_id, g.uuid, g.name, g.kind, g.make, g.model, int(g.retired), g.nickname),
        )
    conn.execute("UPDATE garmin_state SET gear_at = ? WHERE user_id = ?", (now, user_id))
    return [g for g in gear if not g.retired or known.get(g.uuid) is None]


def store_activities(conn: sqlite3.Connection, user_id: int, gear: Gear,
                     activities: list[tuple[int, str | None]], now: float) -> bool:  # fmt: skip
    """The activities of one piece (replacing what was there); True if anything changed."""
    before = {
        r[0]
        for r in conn.execute(
            "SELECT activity_id FROM garmin_activity_gear WHERE user_id = ? AND uuid = ?",
            (user_id, gear.uuid),
        )
    }
    now_ids = {aid for aid, _ in activities}
    conn.execute(
        "DELETE FROM garmin_activity_gear WHERE user_id = ? AND uuid = ?", (user_id, gear.uuid)
    )
    conn.executemany(
        "INSERT OR IGNORE INTO garmin_activity_gear (user_id, activity_id, uuid) VALUES (?, ?, ?)",
        [(user_id, aid, gear.uuid) for aid in sorted(now_ids)],
    )
    style = (
        bike_style([t for _, t in activities], gear.nickname, gear.name)
        if gear.kind == "bike"
        else None
    )
    conn.execute(
        "UPDATE garmin_gear SET activities_at = ?, style = ? WHERE user_id = ? AND uuid = ?",
        (now, style, user_id, gear.uuid),
    )
    return before != now_ids


def icon_key(kind: str, style: str | None) -> str:
    """The equipment icon (app/static/icons/gear-<key>.svg)."""
    if kind == "shoes":
        return "shoe"
    if kind == "bike":
        return {"road": "road", "mtb": "mtb", "gravel": "gravel"}.get(style or "", "bike")
    return "other"


def label(kind: str, style: str | None) -> str:
    return tr(STYLE_LABELS.get(style or "bike", "Fahrrad") if kind == "bike" else KIND_LABELS[kind])


# the item's Garmin activity: its own file, or for a library copy the Garmin twin's file
ITEM_ACTIVITY_SQL = (
    "COALESCE(f.garmin_activity_id, (SELECT f2.garmin_activity_id FROM items d "
    "JOIN files f2 ON f2.id = d.file_id WHERE d.id = i.duplicate_of))"
)


def for_item(conn: sqlite3.Connection, user_id: int, item_id: int) -> list[dict]:
    """The equipment of one of the user's own items (see ``for_activity``)."""
    row = conn.execute(
        f"SELECT {ITEM_ACTIVITY_SQL} FROM items i JOIN files f ON f.id = i.file_id "
        "WHERE i.id = ? AND i.owner_id = ?",
        (item_id, user_id),
    ).fetchone()
    return for_activity(conn, user_id, row[0]) if row and row[0] is not None else []


def for_activity(conn: sqlite3.Connection, user_id: int, activity_id: int) -> list[dict]:
    """The equipment of one of the user's Garmin activities: [{uuid, name, kind, style, icon,
    label, nickname, retired, km}] - km: all the user's activities with it."""
    rows = conn.execute(
        "SELECT g.uuid, g.name, g.kind, g.style, g.nickname, g.retired "
        "FROM garmin_activity_gear ag JOIN garmin_gear g ON g.user_id = ag.user_id "
        "AND g.uuid = ag.uuid WHERE ag.user_id = ? AND ag.activity_id = ? ORDER BY g.kind, g.name",
        (user_id, activity_id),
    ).fetchall()
    out = []
    for r in rows:
        km = conn.execute(
            "SELECT COALESCE(SUM(a.distance_m), 0) / 1000.0 FROM garmin_activity_gear ag "
            "JOIN garmin_activities a ON a.user_id = ag.user_id AND a.activity_id = ag.activity_id "
            "WHERE ag.user_id = ? AND ag.uuid = ?",
            (user_id, r["uuid"]),
        ).fetchone()[0]
        out.append({
            "uuid": r["uuid"], "name": r["name"], "kind": r["kind"], "style": r["style"],
            "icon": icon_key(r["kind"], r["style"]), "label": label(r["kind"], r["style"]),
            "nickname": r["nickname"],
            "retired": bool(r["retired"]), "km": round(km or 0),
        })  # fmt: skip
    return out


def catalogue(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    """The user's equipment for the map's filter: [{id, name, kind, nickname, icon, label,
    retired}]."""
    return [
        {
            "id": r["uuid"],
            "name": r["name"],
            "kind": r["kind"],
            "nickname": r["nickname"],
            "icon": icon_key(r["kind"], r["style"]),
            "label": label(r["kind"], r["style"]),
            "retired": bool(r["retired"]),
        }
        for r in conn.execute(
            "SELECT uuid, name, kind, style, nickname, retired FROM garmin_gear WHERE user_id = ? "
            "ORDER BY retired, kind, name",
            (user_id,),
        )
    ]
