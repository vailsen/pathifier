import asyncio
from concurrent.futures import ThreadPoolExecutor

from nicegui import ElementFilter, ui
from nicegui.testing import User

from app.auth import users
from app.db import get_db
from app.library import groups
from app.library.service import get_library_service
from app.ui.components.map import DetailView, GroupChart, GroupMap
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
    # fastest first (km/h descending)
    assert table.props["pagination"]["sortBy"] == "speed_kmh"
    assert table.props["pagination"]["descending"] is True
    assert len(gmap.props["ids"]) == 4 and gmap.props["focus"] == table.rows[0]["id"]

    # the others hidden with their eyes: gone from the map (per viewer)
    keep = table.rows[1]["id"]
    for other in [r["id"] for r in table.rows if r["id"] != keep]:
        user.find(marker="group-table").trigger("toggle", other)
    await user.should_see("4 ähnliche Touren")
    assert sorted(gmap.props["hiddenIds"]) == sorted(r["id"] for r in table.rows if r["id"] != keep)
    with user:
        [chart] = list(ElementFilter(kind=GroupChart))
    assert [p["id"] for p in chart.props["points"]] == [keep]  # hidden tours leave the chart
    user.find(marker="group-show-all").click()
    await user.should_see("4 ähnliche Touren")
    assert gmap.props["hiddenIds"] == [] and len(chart.props["points"]) == 4
    await user.should_not_see(marker="group-show-all")

    # race: tick two tours, the map gets ids, colours and names (streams come over HTTP)
    picked = table.rows[:2]
    user.find(marker="group-table").trigger(
        "selection", {"added": True, "rows": picked, "keys": [r["id"] for r in picked]}
    )
    await user.should_see("Rennen (2)")
    calls: list = []
    gmap.run_method = lambda name, *args: calls.append((name, args))  # type: ignore[method-assign]
    user.find(marker="group-race").click()
    assert calls[0][0] == "startRace"
    assert [e["id"] for e in calls[0][1][0]] == [r["id"] for r in picked]
    assert all(e["color"] and "Arbeit" in e["name"] for e in calls[0][1][0])

    # the time range narrows table, chart and map (rides on May 2, 9, 16, 23)
    days = sorted(int(r["start"] // 86400) for r in table.rows)
    user.find(marker="group-dates").trigger("change", {"min": days[2], "max": days[3]})
    await user.should_see("2 ähnliche Touren")
    assert [r["name"] for r in table.rows] == ["Arbeit 23", "Arbeit 16"]
    assert len(chart.props["points"]) == 2 and len(gmap.props["ids"]) == 2
    user.find(marker="group-dates").trigger("change", {"min": days[0], "max": days[3]})
    await user.should_see("4 ähnliche Touren")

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

    # a tour opened from the table: its detail on top, "back" returns to the segment's dialog
    first = _item(admin.id, "Arbeit 9")
    user.find(marker="group-table").trigger("open", first)
    await user.should_see("Zum Abschnitt", retries=30)
    await user.should_not_see(marker="detail-close")  # back is the only way out
    with user:
        before = _open_dialogs()
    user.find(marker="detail-back").click()
    with user:
        assert len(_open_dialogs()) == len(before) - 1  # only the detail closed
        assert "4 Touren in der Bibliothek" in user.find(marker="group-summary").elements.pop().text

    # its detail shows the saved segments it rides (A -> B) lightly; a click opens one
    user.find(marker="group-table").trigger("open", first)
    await user.should_see("Aufgezeichnet", retries=30)
    view = await _known(user, DetailView)
    [k] = view.props["known"]
    assert k["id"] == seg.id and k["name"] == "Kirchberg" and k["elapsed_s"] > 0
    user.find(kind=DetailView).trigger("segment", {"id": seg.id})
    await user.should_see("4 Touren in der Bibliothek", retries=50)

    # ... and so does the group's map: a click there evaluates it on the group's tours
    await user.open("/")
    user.find(marker=f"group-{gid}").click()
    await user.should_see("4 ähnliche Touren", retries=30)
    gmap = await _known(user, GroupMap)
    [k] = gmap.props["known"]
    assert k["id"] == seg.id and len(k["via"]) == 4 and k["a"] == list(seg.a)
    user.find(kind=GroupMap).trigger("segment", {"id": seg.id})
    await user.should_see("4 von 4 Touren in dieser Gruppe", retries=50)
    assert gmap.props["known"] == []  # the active one is not hinted at again
    # from the group: back to the group, and no link to open the same group again
    user.find(marker="group-table").trigger("open", first)
    await user.should_see("Zur Gruppe", retries=30)
    await user.should_not_see(marker="detail-group")


def _open_dialogs() -> list[ui.dialog]:
    return [d for d in ElementFilter(kind=ui.dialog) if d.value]


def _item(owner_id: int, name: str) -> int:
    with get_db().connect() as conn:
        return conn.execute(
            "SELECT id FROM items WHERE owner_id = ? AND name = ?", (owner_id, name)
        ).fetchone()[0]


async def _known(user: User, kind: type) -> ui.element:
    """The map element once its known segments have arrived (computed in the background)."""
    for _ in range(100):
        with user:
            found = [e for e in ElementFilter(kind=kind) if e.props.get("known")]
        if found:
            return found[-1]
        await asyncio.sleep(0.05)
    raise AssertionError("no known segments")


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


async def test_hide_and_merge_groups_in_sidebar(user: User) -> None:
    lib = root("admin") / "Pendeln"
    lib.mkdir(parents=True)
    for day in (2, 9, 16):
        (lib / f"Arbeit {day}.gpx").write_text(ride(f"Arbeit {day}", day, 50))
        (lib / f"Variante {day}.gpx").write_text(ride(f"Variante {day}", day + 1, 50, lon=11.505))
    service = get_library_service()
    service._pool = ThreadPoolExecutor(1)  # type: ignore[assignment]
    await login(user)
    await user.should_see("Bibliothek", retries=30)
    await service.scan(users.list_users(get_db())[0].id)
    await user.should_see("Gruppen & Abschnitte")
    with get_db().connect() as conn:
        a, b = (r[0] for r in conn.execute("SELECT id FROM series ORDER BY id"))
        conn.execute("UPDATE series SET name = 'Weg A' WHERE id = ?", (a,))
        conn.execute("UPDATE series SET name = 'Weg B' WHERE id = ?", (b,))
    user.find(marker=f"group-menu-{b}").click()
    user.find(marker=f"group-hide-{b}").click()
    # hidden groups leave the list; a button brings them back for un-hiding
    await user.should_not_see(marker=f"group-{b}", retries=30)
    user.find(marker="groups-hidden").click()
    await user.should_see(marker=f"group-{b}")
    user.find(marker=f"group-menu-{b}").click()
    user.find(marker=f"group-hide-{b}").click()
    await user.should_not_see(marker="groups-hidden", retries=30)

    # merge B into A: one group with both routes, marked as merged; split again
    user.find(marker=f"group-menu-{b}").click()
    user.find(marker=f"group-merge-{b}").click()
    await user.should_see(marker="group-merge-target")
    with user:
        [target] = list(ElementFilter(kind=ui.select, marker="group-merge-target"))
        target.set_value(a)
    user.find(marker="group-merge-ok").click()
    await user.should_see("Weg B · 6", retries=30)  # started from B: B's name stays
    await user.should_not_see(marker=f"group-{a}")
    user.find(marker=f"group-menu-{b}").click()
    user.find(marker=f"group-unmerge-{b}").click()
    await user.should_see("Weg B · 3", retries=30)
    await user.should_see("Weg A · 3")
