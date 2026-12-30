"""The tours of the 3D/VR view (/vr): which ones the user may see, with name, colour, date."""

from app import prefs
from app.db import get_db
from app.i18n import tr
from app.library.access import item_permission
from app.library.styles import Resolver, load_styles
from app.ui import format as fmt

MAX_TOURS = 60  # a table model, not the whole history: tubes and streams cost memory


def parse_ids(raw: str) -> list[int]:
    out: list[int] = []
    for part in raw.split(","):
        part = part.strip()
        if part.isdigit() and int(part) not in out:
            out.append(int(part))
    return out[:MAX_TOURS]


def vr_items(user_id: int, ids: list[int]) -> list[dict]:
    """The tours the user may see, in the given order: id, name, colour, date."""
    with get_db().connect() as conn:
        rows = [
            r
            for r in (
                conn.execute(
                    "SELECT i.id, i.name, i.kind, i.start_time, i.owner_id, i.file_id, f.rel_path, "
                    "COALESCE(ro.recorded, i.recorded) AS recorded, t.color AS type_color, "
                    "t.key AS type_key "
                    "FROM items i JOIN files f ON f.id = i.file_id "
                    "LEFT JOIN type_overrides o ON o.item_id = i.id "
                    "LEFT JOIN recorded_overrides ro ON ro.item_id = i.id "
                    "LEFT JOIN activity_types t ON t.id = COALESCE(o.type_id, i.type_id) "
                    "WHERE i.id = ?",
                    (item_id,),
                ).fetchone()
                for item_id in ids
                if item_permission(conn, user_id, item_id)
            )
            if r is not None and r["kind"] == "track"
        ]
        resolver = Resolver(load_styles(conn, {r["owner_id"] for r in rows}), {})
        pace = prefs.pace_types(conn, user_id)
    return [
        {
            "id": r["id"],
            "name": r["name"] or tr("Ohne Titel"),
            "color": resolver.style(r["owner_id"], r["rel_path"], r["file_id"], r["id"]).color
            or r["type_color"]
            or "#2F6B4F",
            "date": tr("Geplant") if not r["recorded"] else fmt.date(r["start_time"]),
            "pace": (r["type_key"] or "other") in pace,  # tempo as min/km
        }
        for r in rows
    ]
