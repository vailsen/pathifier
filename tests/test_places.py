from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from nicegui.testing import User

from app.auth import users
from app.db import get_db
from app.ingest.gpx import parse_gpx
from app.ingest.models import ParsedPoi
from app.library import ops
from app.library.service import get_library_service
from app.ui.components.map import OverviewMap
from tests.test_copy import root
from tests.test_phase2 import FIXTURES, library
from tests.test_ui import login


def test_add_waypoint(tmp_path: Path) -> None:
    (tmp_path / "Orte").mkdir()
    rel = ops.add_waypoint(tmp_path, "Orte", None, "Nebelhorn", 47.4, 10.3, "Summit", "Gipfel")
    assert rel == "Orte/Nebelhorn.gpx"
    [poi] = parse_gpx(tmp_path / rel)
    assert isinstance(poi, ParsedPoi) and (poi.name, poi.raw_icon) == ("Nebelhorn", "Summit")
    # a second point goes into the same file, before its tracks (GPX order)
    (tmp_path / "Orte" / "Runde.gpx").write_bytes((FIXTURES / "simple.gpx").read_bytes())
    ops.add_waypoint(tmp_path, "Orte", "Orte/Runde.gpx", "Hütte", 47.5, 11.0, "Lodging")
    names = [i.name for i in parse_gpx(tmp_path / "Orte" / "Runde.gpx")]
    assert names[:3] == ["Parkplatz Talstation", "Gipfel", "Hütte"]
    assert ops.add_waypoint(tmp_path, "Orte", None, "Nebelhorn", 1, 2) == "Orte/Nebelhorn (2).gpx"
    with pytest.raises((ops.OpsError, ValueError)):
        ops.add_waypoint(tmp_path, "Orte", "Orte/../../x.gpx", "x", 1, 2)


async def test_save_place_from_search(user: User) -> None:
    library("admin")
    service = get_library_service()
    service._pool = ThreadPoolExecutor(1)  # type: ignore[assignment]
    await login(user)
    await user.should_see("Bibliothek", retries=30)
    admin = users.list_users(get_db())[0]
    await service.scan(admin.id)
    user.find(kind=OverviewMap).trigger(
        "savePlace",  # NiceGUI's name for the component's "save-place" event
        {"name": "Nebelhorn", "detail": "Oberstdorf, Bayern", "lat": 47.39, "lon": 10.31,
         "kind": "peak"},
    )  # fmt: skip
    await user.should_see("Als POI speichern")
    user.find(marker="place-save").click()
    await user.should_see("Gespeichert in „Nebelhorn.gpx“", retries=30)
    [poi] = parse_gpx(root("admin") / "Nebelhorn.gpx")
    assert isinstance(poi, ParsedPoi) and poi.raw_icon == "Summit" and poi.description
    with get_db().connect() as conn:
        assert conn.execute("SELECT 1 FROM items WHERE name = 'Nebelhorn'").fetchone()


async def test_save_point_from_map(user: User) -> None:
    library("admin")
    await login(user)
    await user.should_see("Bibliothek", retries=30)
    # what the right-click / long-press popup sends: only coordinates
    user.find(kind=OverviewMap).trigger(
        "savePlace", {"name": "", "detail": "", "lat": 47.5, "lon": 11.2, "kind": ""}
    )
    await user.should_see("Als POI speichern")
    user.find(marker="place-name").clear().type("Brotzeitplatz")
    user.find(marker="place-save").click()
    await user.should_see("Gespeichert in „Brotzeitplatz.gpx“", retries=30)
    [poi] = parse_gpx(root("admin") / "Brotzeitplatz.gpx")
    assert isinstance(poi, ParsedPoi) and (poi.lat, poi.lon) == (47.5, 11.2)


async def test_renaming_a_poi_renames_its_file(user: User) -> None:
    library("admin")
    ops.add_waypoint(root("admin"), "", None, "Malsch", 49.0, 8.3, "Summit")
    service = get_library_service()
    service._pool = ThreadPoolExecutor(1)  # type: ignore[assignment]
    await login(user)
    await user.should_see("Bibliothek", retries=30)
    admin = users.list_users(get_db())[0]
    await service.scan(admin.id)
    with get_db().connect() as conn:
        poi = conn.execute("SELECT id FROM items WHERE name = 'Malsch'").fetchone()[0]
        conn.execute("INSERT INTO notes (item_id, markdown, updated_by) VALUES (?, 'Notiz', ?)",
                     (poi, admin.id))  # fmt: skip
    user.find(kind=OverviewMap).trigger("open", {"id": poi})
    await user.should_see("detail-title", retries=30)
    user.find(marker="detail-title").clear().type("Malsch Kirche")
    user.find(marker="detail-save").click()
    await user.should_see("jetzt „Malsch Kirche“", retries=30)
    assert (root("admin") / "Malsch Kirche.gpx").exists()
    assert not (root("admin") / "Malsch.gpx").exists()
    with get_db().connect() as conn:  # same item: the note stays with it
        assert conn.execute("SELECT name FROM items WHERE id = ?", (poi,)).fetchone()[0] == (
            "Malsch Kirche"
        )
        assert conn.execute("SELECT markdown FROM notes WHERE item_id = ?", (poi,)).fetchone()


async def test_folder_symbol_shows_on_folder_and_is_inherited(user: User) -> None:
    from app.ingest.symbols import glyph
    from app.library import organise
    from app.library.organise import Target
    from app.library.styles import Style
    from app.library.tree import build_tree

    lib = library("admin")
    (lib / "Gipfel").mkdir()
    service = get_library_service()
    service._pool = ThreadPoolExecutor(1)  # type: ignore[assignment]
    await login(user)
    await user.should_see("Bibliothek", retries=30)
    admin = users.list_users(get_db())[0]
    await service.scan(admin.id)
    organise.update_style(get_db(), admin, Target(admin.id, "folder", "Gipfel", "Gipfel"),
                          Style(icon="Summit"))  # fmt: skip
    with get_db().connect() as conn:
        [node] = [n for n in build_tree(conn, admin.id).nodes if n["label"] == "Gipfel"]
    assert node["icon"] == glyph("Summit") and node["folder"]

    # a point saved into it inherits the folder's symbol: no own <sym> in the file
    user.find(kind=OverviewMap).trigger(
        "savePlace", {"name": "Hochkopf", "detail": "", "lat": 47.6, "lon": 11.3, "kind": ""}
    )
    await user.should_see("Als POI speichern")
    with user:
        from nicegui import ElementFilter, ui

        [folder_select] = list(ElementFilter(kind=ui.select, marker="place-folder"))
        folder_select.value = f"{admin.id}:Gipfel"
    user.find(marker="place-save").click()
    await user.should_see("Gespeichert in „Gipfel/Hochkopf.gpx“", retries=30)
    [poi] = parse_gpx(lib / "Gipfel" / "Hochkopf.gpx")
    assert isinstance(poi, ParsedPoi) and poi.raw_icon is None
