from concurrent.futures import ThreadPoolExecutor

from nicegui import ElementFilter, ui
from nicegui.testing import User

from app.auth import users
from app.db import get_db
from app.library import groups
from app.library.service import get_library_service
from app.ui.components.map import GroupChart, GroupMap
from tests.test_copy import root
from tests.test_groups import ride
from tests.test_ui import login


async def test_group_dialog(user: User) -> None:
    lib = root("admin") / "Pendeln"
    lib.mkdir(parents=True)
    for day, climb in ((2, 60), (9, 50), (16, 45), (23, 40)):
        (lib / f"Arbeit {day}.gpx").write_text(ride(f"Arbeit {day}", day, climb))
    service = get_library_service()
    service._pool = ThreadPoolExecutor(1)  # type: ignore[assignment]
    await login(user)
    await user.should_see("Bibliothek", retries=30)
    admin = users.list_users(get_db())[0]
    await service.scan(admin.id)
    await user.should_see("Gruppen & Abschnitte")
    with get_db().connect() as conn:
        [(gid,)] = conn.execute("SELECT id FROM series").fetchall()

    user.find(marker=f"group-{gid}").click()
    await user.should_see("4 ähnliche Touren", retries=30)
    with user:
        [table] = list(ElementFilter(kind=ui.table, marker="group-table"))
        [gmap] = list(ElementFilter(kind=GroupMap))
    assert [r["name"] for r in table.rows] == ["Arbeit 23", "Arbeit 16", "Arbeit 9", "Arbeit 2"]
    assert len(gmap.props["ids"]) == 4 and gmap.props["focus"] == table.rows[0]["id"]

    # "only this one": the others are hidden on the map (per viewer)
    keep = table.rows[1]["id"]
    user.find(marker="group-table").trigger("only", keep)
    await user.should_see("4 ähnliche Touren")
    assert sorted(gmap.props["hiddenIds"]) == sorted(r["id"] for r in table.rows if r["id"] != keep)
    user.find(marker="group-show-all").click()
    await user.should_see("4 ähnliche Touren")
    assert gmap.props["hiddenIds"] == []

    # mark the climb: A at its foot, B at the top -> the table shows that stretch only
    user.find(marker="segment-pick").click()
    await user.should_see("Anfang (A)")
    gmap_el = user.find(kind=GroupMap)
    gmap_el.trigger("pick", {"which": "a", "lat": 48 + 30 * 0.0009, "lon": 11.5})
    await user.should_see("Ende (B)")
    gmap_el.trigger("pick", {"which": "b", "lat": 48 + 50 * 0.0009, "lon": 11.5})
    await user.should_see("4 von 4 Touren in dieser Gruppe fahren ihn von A nach B", retries=50)
    by_name = {r["name"]: r for r in table.rows}
    assert by_name["Arbeit 23"]["best"] and by_name["Arbeit 23"]["elapsed_s_txt"].count(":") == 1
    assert by_name["Arbeit 2"]["behind_s"] > 0
    # fastest first; the chart shows the stretch's times over the dates
    assert table.props["pagination"]["sortBy"] == "elapsed_s"
    assert not table.props["pagination"]["descending"]
    with user:
        [chart] = list(ElementFilter(kind=GroupChart))
    times = {p["name"]: p["time"] for p in chart.props["points"]}
    assert times["Arbeit 23"] < times["Arbeit 2"] and chart.props["timeLabel"] == "Zeit"
    # every tour has its own shade of the type colour
    assert len({r["color"] for r in table.rows}) > 1

    user.find(marker="segment-save").click()
    user.find(marker="segment-name").type("Kirchberg")
    user.find(marker="segment-save-ok").click()
    await user.should_see("Gespeichert")
    with get_db().connect() as conn:
        [seg] = groups.list_segments(conn, admin.id)
    assert seg.name == "Kirchberg" and seg.series_id == gid

    # the favourite in the sidebar: every tour of the library on that stretch
    user.find(marker="group-title").trigger("keydown.esc")
    await user.open("/")
    await user.should_see("Kirchberg", retries=30)
    user.find(marker=f"segment-{seg.id}").click()
    await user.should_see("4 Touren in der Bibliothek", retries=50)


async def test_rename_group_in_sidebar(user: User) -> None:
    lib = root("admin") / "Pendeln"
    lib.mkdir(parents=True)
    for day, climb in ((2, 60), (9, 50), (16, 45)):
        (lib / f"Arbeit {day}.gpx").write_text(ride(f"Arbeit {day}", day, climb))
    service = get_library_service()
    service._pool = ThreadPoolExecutor(1)  # type: ignore[assignment]
    await login(user)
    await user.should_see("Bibliothek", retries=30)
    await service.scan(users.list_users(get_db())[0].id)
    await user.should_see("Gruppen & Abschnitte")
    with get_db().connect() as conn:
        [(gid,)] = conn.execute("SELECT id FROM series").fetchall()
    user.find(marker=f"group-menu-{gid}").click()
    user.find(marker=f"group-rename-{gid}").click()
    user.find(marker="group-rename-name").clear().type("Arbeitsweg")
    user.find(marker="group-rename-ok").click()
    await user.should_see("Arbeitsweg · 3", retries=30)
