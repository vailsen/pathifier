import shutil
from datetime import UTC, datetime, timedelta

from app.auth import users
from app.db import Database
from app.library import organise
from app.library.duplicates import find_duplicates
from app.library.tree import build_tree
from tests.test_copy import root
from tests.test_phase2 import FIXTURES, PW, item_id, scan

TRK = """<?xml version="1.0"?>
<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1"><trk><name>{name}</name>
<trkseg>{points}</trkseg></trk></gpx>"""


def _gpx(name: str, start: datetime, shift: float = 0.0) -> str:
    pts = "".join(
        f'<trkpt lat="{47 + i * 0.001 + shift:.6f}" lon="11.0"><ele>{500 + i}</ele>'
        f"<time>{(start + timedelta(seconds=i * (30 + i % 7))).strftime('%Y-%m-%dT%H:%M:%SZ')}"
        "</time></trkpt>"
        for i in range(40)
    )
    return TRK.format(name=name, points=pts)


def nodes_by_label(nodes: list[dict]) -> dict[str, dict]:
    out, stack = {}, list(nodes)
    while stack:
        n = stack.pop()
        out.setdefault(n["label"], n)
        stack.extend(n.get("children", []))
    return out


async def test_duplicates_in_library(db: Database) -> None:
    anna = users.create_user(db, "anna", PW)
    bob = users.create_user(db, "bob", PW)
    await scan(db, anna)
    lib = root("anna")
    (lib / "Kopie").mkdir()
    shutil.copy(FIXTURES / "simple.gpx", lib / "Kopie" / "Runde.gpx")  # exact copy
    t0 = datetime(2024, 7, 1, 8, 0, tzinfo=UTC)
    # the same ride from watch and phone: 20 s apart, a few metres off
    (lib / "Kopie" / "Uhr.gpx").write_text(_gpx("Uhr", t0))
    (lib / "Kopie" / "Handy.gpx").write_text(_gpx("Handy", t0 + timedelta(seconds=20), 0.00002))
    # a different tour on the same day is no duplicate
    (lib / "Kopie" / "Abend.gpx").write_text(_gpx("Abend", t0 + timedelta(hours=9)))
    await scan(db, anna)

    with db.connect() as conn:
        dupes = find_duplicates(conn, anna.id)
    names = {i: n for i, n in ((item_id(db, anna.id, n), n) for n in
             ("Rundweg & Gipfel", "Uhr", "Handy", "Abend", "Gipfel"))}  # fmt: skip
    ids = {n: i for i, n in names.items()}
    assert {d.rel_path for d in dupes[ids["Rundweg & Gipfel"]]} == {"Kopie/Runde.gpx"}
    assert [d.item_id for d in dupes[ids["Uhr"]]] == [ids["Handy"]]
    assert ids["Abend"] not in dupes
    assert ids["Gipfel"] in dupes  # the POI is in both files, too

    with db.connect() as conn:
        tree = nodes_by_label(build_tree(conn, anna.id).nodes)
    assert tree["Uhr.gpx"]["dupe"] == "Duplikat – auch in: Kopie/Handy.gpx"
    assert tree["Abend.gpx"]["dupe"] is None
    # a whole multi-item file that exists twice is marked as a whole
    assert tree["Runde.gpx"]["dupe"].startswith("Duplikat – auch in: ")

    # people anna shares with do not see her duplicate notes (they name paths outside shares)
    organise.set_share(db, anna, "folder", "Kopie", "user", bob.id, "r")
    with db.connect() as conn:
        shared = nodes_by_label(build_tree(conn, bob.id).shared)
    assert shared["Uhr.gpx"]["dupe"] is None
