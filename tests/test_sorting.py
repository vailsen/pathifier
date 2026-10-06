import os
import time
from concurrent.futures import ThreadPoolExecutor

from nicegui import ElementFilter, ui
from nicegui.testing import User

from app import prefs
from app.auth import users
from app.db import Database, get_db
from app.library import organise
from app.library.scanner import scan_library
from app.library.tree import TreeSort, build_tree
from tests.test_copy import root
from tests.test_phase2 import PW

GPX = """<?xml version="1.0"?>
<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1"><trk><name>{name}</name>
<trkseg>{points}</trkseg></trk></gpx>"""


def _gpx(name: str, day: int, km: int, climb: int) -> str:
    # km kilometres northwards, climbing ``climb`` metres, on 2024-05-<day>
    pts = "".join(
        f'<trkpt lat="{47 + i * 0.009:.4f}" lon="11.0"><ele>{500 + climb * i / km:.0f}</ele>'
        f"<time>2024-05-{day:02d}T08:{i:02d}:00Z</time></trkpt>"
        for i in range(km + 1)
    )
    return GPX.format(name=name, points=pts)


async def scan(db: Database, anna: users.User) -> None:
    with ThreadPoolExecutor(1) as pool:
        await scan_library(db, anna.id, root("anna"), pool, tolerance_m=10)


def labels(nodes: list[dict]) -> list[str]:
    return [n["label"] for n in nodes]


async def test_sort_files_and_folders(db: Database) -> None:
    anna = users.create_user(db, "anna", PW)
    lib = root("anna")
    for name, day, km, climb in (("b-kurz.gpx", 3, 2, 50), ("a-lang.gpx", 1, 9, 10),
                                 ("c-steil.gpx", 2, 4, 900)):  # fmt: skip
        (lib / "Touren").mkdir(parents=True, exist_ok=True)
        (lib / "Touren" / name).write_text(_gpx(name, day, km, climb))
    for folder, age_days in (("Zebra", 300), ("Alt", 10), ("Mitte", 100)):
        (lib / folder).mkdir()
        f = lib / folder / "x.gpx"
        f.write_text(_gpx(folder, 5, 1, 0))
        t = time.time() - age_days * 86400
        os.utime(f, (t, t))
    await scan(db, anna)

    def tree(files: str = "name", folders: str = "name") -> tuple[list[str], list[str]]:
        with db.connect() as conn:
            nodes = build_tree(conn, anna.id, TreeSort(files, folders)).nodes
        touren = next(n for n in nodes if n["label"] == "Touren")
        return labels(nodes), labels(touren["children"])

    top, files = tree()
    assert top == ["Alt", "Mitte", "Touren", "Zebra"]
    assert files == ["a-lang.gpx", "b-kurz.gpx", "c-steil.gpx"]
    assert tree("date_desc")[1] == ["b-kurz.gpx", "c-steil.gpx", "a-lang.gpx"]
    assert tree("date_asc")[1] == ["a-lang.gpx", "c-steil.gpx", "b-kurz.gpx"]
    assert tree("distance")[1] == ["a-lang.gpx", "c-steil.gpx", "b-kurz.gpx"]
    assert tree("ascent")[1] == ["c-steil.gpx", "b-kurz.gpx", "a-lang.gpx"]
    # folders: created = oldest file inside when first seen (Touren's files are brand-new)
    assert tree(folders="created_asc")[0] == ["Zebra", "Mitte", "Alt", "Touren"]
    assert tree(folders="created_desc")[0] == ["Touren", "Alt", "Mitte", "Zebra"]

    # a WebUI move keeps the creation date (the index row moves along)
    organise.folder_renamed(db, anna.id, "Zebra", "Alt/Zebra")
    (lib / "Zebra").rename(lib / "Alt" / "Zebra")
    await scan(db, anna)
    with db.connect() as conn:
        created = dict(conn.execute("SELECT rel_path, created_at FROM folders").fetchall())
    assert created["Alt/Zebra"] < created["Mitte"] < created["Alt"]


def test_pref_roundtrip(db: Database) -> None:
    anna = users.create_user(db, "anna", PW)
    with db.transaction() as conn:
        assert prefs.tree_sort(conn, anna.id) == TreeSort()
        prefs.set_tree_sort(conn, anna.id, TreeSort("ascent", "created_desc"))
        assert prefs.tree_sort(conn, anna.id) == TreeSort("ascent", "created_desc")
        prefs.set_pref(conn, anna.id, "tree_sort", {"files": "evil", "folders": 3})
        assert prefs.tree_sort(conn, anna.id) == TreeSort()


async def test_sort_menu(user: User) -> None:
    from tests.test_api import logged_in

    await logged_in(user)
    user.find("tree-sort").click()
    await user.should_see("sort-files")
    user.find("Anstieg, meiste zuerst").click()
    user.find("Erstellt, neueste zuerst").click()
    admin = users.list_users(get_db())[0]
    with get_db().connect() as conn:
        assert prefs.tree_sort(conn, admin.id) == TreeSort("ascent", "created_desc")
    # remembered on the next visit
    await user.open("/")
    await user.should_see("Bibliothek", retries=30)
    with user:
        radios = {r.value for r in ElementFilter(kind=ui.radio)}
    assert {"ascent", "created_desc"} <= radios
