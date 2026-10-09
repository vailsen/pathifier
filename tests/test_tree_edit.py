"""Tree editing: folder rename keeps its style, POI delete/duplicate, multi-select actions."""

from concurrent.futures import ThreadPoolExecutor

from nicegui import ElementFilter, ui
from nicegui.testing import User

from app.auth import users
from app.db import get_db
from app.library import organise
from app.library.organise import Target
from app.library.service import get_library_service
from app.library.styles import Style, get_style
from tests.test_phase2 import library
from tests.test_quick import _node, _tree
from tests.test_ui import login


async def _setup(user: User):
    lib = library("admin")
    service = get_library_service()
    service._pool = ThreadPoolExecutor(1)  # type: ignore[assignment]
    await login(user)
    await user.should_see("Bibliothek", retries=30)
    admin = users.list_users(get_db())[0]
    await service.scan(admin.id)
    return lib, admin, service


async def test_rename_folder_keeps_style(user: User) -> None:
    lib, admin, _ = await _setup(user)
    organise.update_style(get_db(), admin, Target(admin.id, "folder", "Privat", "Privat"),
                          Style(icon="Summit"))  # fmt: skip
    await user.should_see("Privat", retries=30)
    privat = _node(_tree(user)._props["nodes"], "Privat")["id"]
    user.find(marker="library-tree").trigger("node_action", {"id": privat, "action": "r"})
    await user.should_see(marker="name-input")
    with user:
        [name] = list(ElementFilter(kind=ui.input, marker="name-input"))
        name.value = "Geheim"
    user.find(marker="name-ok").click()
    await user.should_see("Umbenannt.", retries=30)
    assert (lib / "Geheim").is_dir()
    with get_db().connect() as conn:
        assert get_style(conn, admin.id, "folder", "Geheim").icon == "Summit"
    await user.should_see("Geheim", retries=30)
    node = _node(_tree(user)._props["nodes"], "Geheim")
    from app.ingest.symbols import glyph

    assert node["icon"] == glyph("Summit")


MULTI = """<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1">
  <wpt lat="47.1" lon="11.1"><name>Eins</name></wpt>
  <wpt lat="47.2" lon="11.2"><name>Zwei</name><sym>Summit</sym></wpt>
  <wpt lat="47.3" lon="11.3"><name>Drei</name></wpt>
</gpx>
"""


def _items(admin_id: int) -> dict[str, int]:
    with get_db().connect() as conn:
        return {
            r["name"]: r["id"]
            for r in conn.execute(
                "SELECT i.id, i.name FROM items i JOIN files f ON f.id = i.file_id "
                "WHERE i.owner_id = ? AND f.rel_path = 'Privat/Orte.gpx' ORDER BY idx_in_file",
                (admin_id,),
            )
        }


async def test_delete_and_duplicate_pois(user: User) -> None:
    lib = library("admin")
    (lib / "Privat" / "Orte.gpx").write_text(MULTI, encoding="utf-8")
    _, admin, _ = await _setup(user)
    before = _items(admin.id)
    assert list(before) == ["Eins", "Zwei", "Drei"]
    organise.update_note(get_db(), admin, before["Drei"], "Notiz bleibt")

    await user.should_see("Privat", retries=30)
    nodes = _tree(user)._props["nodes"]
    zwei = _node(nodes, "Zwei")
    assert zwei["acts"] == "hscd"  # POI inside a multi-point GPX: duplicate + delete
    tree = user.find(marker="library-tree")
    tree.trigger("node_action", {"id": zwei["id"], "action": "d"})
    await user.should_see("„Zwei“ löschen?")
    user.find(marker="item-delete-ok").click()
    await user.should_see("Gelöscht.", retries=30)
    text = (lib / "Privat" / "Orte.gpx").read_text(encoding="utf-8")
    assert "Zwei" not in text and "Eins" in text and "Drei" in text
    after = _items(admin.id)
    # the other points keep their ids (and with them notes, styles, types)
    assert after == {"Eins": before["Eins"], "Drei": before["Drei"]}
    assert organise.get_note(get_db(), before["Drei"]) == "Notiz bleibt"

    # duplicate "Eins" to another spot in the same file
    eins = _node(_tree(user)._props["nodes"], "Eins")
    tree.trigger("node_action", {"id": eins["id"], "action": "c"})
    await user.should_see("POI duplizieren")
    with user:
        [coords] = list(ElementFilter(kind=ui.input, marker="place-coords"))
        coords.value = "47.4, 11.4"
        [target] = list(ElementFilter(kind=ui.select, marker="place-file"))
        target.value = "Privat/Orte.gpx"
    user.find(marker="place-save").click()
    await user.should_see("Gespeichert in „Privat/Orte.gpx“", retries=30)
    text = (lib / "Privat" / "Orte.gpx").read_text(encoding="utf-8")
    assert text.count("<name>Eins</name>") == 2 and 'lat="47.4000000"' in text


async def test_multi_select_pois(user: User) -> None:
    lib = library("admin")
    (lib / "Privat" / "Orte.gpx").write_text(MULTI, encoding="utf-8")
    _, admin, _ = await _setup(user)
    await user.should_see("Privat", retries=30)
    nodes = _tree(user)._props["nodes"]
    with user:
        tree = _tree(user)
        tree._props["ticked"] = [_node(nodes, "Eins")["id"], _node(nodes, "Drei")["id"]]
    user.find(marker="library-tree").trigger("update:ticked", tree._props["ticked"])
    await user.should_see("2 ausgewählt", retries=10)
    user.find(marker="action-delete-item").click()
    await user.should_see("2 Elemente löschen?")
    user.find(marker="item-delete-ok").click()
    await user.should_see("Gelöscht.", retries=30)
    assert list(_items(admin.id)) == ["Zwei"]


PLANNED = """<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1"
     xmlns:x="urn:example">
  <wpt lat="47.1" lon="11.1"><name>Rechts abbiegen</name></wpt>
  <trk><name>Baunei</name><extensions><x:color>red</x:color></extensions><trkseg>
    <trkpt lat="47.10" lon="11.10"/><trkpt lat="47.11" lon="11.11"/><trkpt lat="47.12" lon="11.12"/>
  </trkseg></trk>
  <wpt lat="47.2" lon="11.2"><name>Halte dich links</name></wpt>
</gpx>
"""


async def test_drag_an_element_out_of_a_gpx_file(user: User) -> None:
    """A planned route with turn-by-turn POIs: the track moves into a file of its own (notes
    and style come along), the POIs stay behind."""
    lib = library("admin")
    (lib / "Privat" / "Planung.gpx").write_text(PLANNED, encoding="utf-8")
    _, admin, _ = await _setup(user)
    await user.should_see("Privat", retries=30)
    with get_db().connect() as conn:
        track = conn.execute("SELECT id FROM items WHERE name = 'Baunei'").fetchone()[0]
    organise.update_note(get_db(), admin, track, "Notiz zur Route")
    target = Target(admin.id, "item", str(track), "Privat/Planung.gpx")
    organise.update_style(get_db(), admin, target, Style(color="#2A78D6"))

    nodes = _tree(user)._props["nodes"]
    node = _node(nodes, "Baunei")
    assert node["drag"]  # elements of GPX files with several elements can be dragged out
    user.find(marker="library-tree").trigger(
        "node_drop", {"source": node["id"], "target": f"d:{admin.id}:Touren", "copy": False}
    )
    await user.should_see("1 Element als eigene Datei abgelegt.", retries=30)
    new = lib / "Touren" / "Baunei.gpx"
    text = new.read_text(encoding="utf-8")
    assert "<trkpt" in text and "x:color" in text and "Rechts abbiegen" not in text
    rest = (lib / "Privat" / "Planung.gpx").read_text(encoding="utf-8")
    assert "Baunei" not in rest and "Rechts abbiegen" in rest and "Halte dich links" in rest
    with get_db().connect() as conn:
        moved = conn.execute(
            "SELECT i.id FROM items i JOIN files f ON f.id = i.file_id "
            "WHERE f.rel_path = 'Touren/Baunei.gpx'"
        ).fetchone()[0]
        style = get_style(conn, admin.id, "item", str(moved))
    assert organise.get_note(get_db(), moved) == "Notiz zur Route"
    assert style.color == "#2A78D6"
