"""Tempo as km/h or min/km, and a plain list of tours (a bar of the statistics chart)."""

from concurrent.futures import ThreadPoolExecutor

from nicegui import ElementFilter, ui
from nicegui.testing import User

from app import prefs
from app.auth import users
from app.db import get_db
from app.library import groups
from app.library.service import get_library_service
from app.ui import format as fmt
from app.ui.components.map import GroupChart, GroupMap, OverviewMap
from app.ui.components.stats import StatsView
from tests.test_copy import root
from tests.test_groups import ride
from tests.test_ui import login


def test_pace_format_and_prefs(db) -> None:
    assert fmt.pace(12.0) == "5:00 /km" and fmt.pace(10.0) == "6:00 /km"
    assert fmt.pace(None) == "–" and fmt.pace(0.5) == "–"
    assert fmt.tempo(25.0, False) == "25,0 km/h" and fmt.tempo(15.0, True) == "4:00 /km"
    admin = users.create_user(db, "pacer", "password-1234")
    with db.transaction() as conn:
        on_foot = {"hiking", "walking", "running", "trail_running"}
        assert prefs.pace_types(conn, admin.id) == on_foot  # default: min/km on foot
        prefs.set_pace(conn, admin.id, "cycling", True)
        prefs.set_pace(conn, admin.id, "running", False)
        assert prefs.pace_types(conn, admin.id) == on_foot - {"running"} | {"cycling"}
        # a choice saved before per-type choices (the whole list) still counts
        prefs.set_pref(conn, admin.id, "pace", {})
        prefs.set_pref(conn, admin.id, "pace_types", ["water"])
        assert prefs.pace_types(conn, admin.id) == on_foot | {"water"}


async def _rides(user: User) -> int:
    lib = root("admin") / "Pendeln"
    lib.mkdir(parents=True)
    for day, climb in ((2, 60), (9, 50), (16, 45)):
        (lib / f"Arbeit {day}.gpx").write_text(ride(f"Arbeit {day}", day, climb))
    service = get_library_service()
    service._pool = ThreadPoolExecutor(1)  # type: ignore[assignment]
    await login(user)
    await user.should_see("Bibliothek", retries=30)
    admin = users.list_users(get_db())[0]
    await service.scan(admin.id)
    return admin.id


async def test_bar_list_and_pace_toggle(user: User) -> None:
    admin_id = await _rides(user)
    with get_db().connect() as conn:
        ids = [r[0] for r in conn.execute("SELECT id FROM items ORDER BY start_time")]
        # only what the viewer may see; unknown ids are dropped
        assert [r["id"] for r in groups.collection(conn, admin_id, [*ids, 999999])] == ids[::-1]
    await user.open("/stats")
    await user.should_see(marker="stats", retries=30)
    user.find(kind=StatsView).trigger("bar", {"ids": ids, "title": "Rad · 2024"})
    await user.should_see("3 Touren", retries=30)
    await user.should_not_see("Abschnitt")  # a list of tours: no segments
    with user:
        [table] = list(ElementFilter(kind=ui.table, marker="group-table"))
        [gmap] = list(ElementFilter(kind=GroupMap))
        [chart] = list(ElementFilter(kind=GroupChart))
        [toggle] = list(ElementFilter(kind=ui.toggle, marker="pace-toggle"))
    assert len(table.rows) == 3 and sorted(gmap.props["ids"]) == sorted(ids)
    assert table.rows[0]["speed_kmh_txt"].endswith("km/h") and not chart.props["pace"]

    # min/km: table and chart follow, and it is remembered for this type (cycling)
    with user:
        toggle.set_value(True)
    assert table.rows[0]["speed_kmh_txt"].endswith("/km") and chart.props["pace"]
    # the chart still gets km/h (it converts itself); the table sorts by seconds per km
    with get_db().connect() as conn:
        kmh = {r["id"]: r["speed_kmh"] for r in groups.collection(conn, admin_id, ids)}
    assert all(abs(p["speed"] - kmh[p["id"]]) < 0.01 for p in chart.props["points"])
    assert all(row["speed_kmh"] > 60 for row in table.rows)  # s/km, e.g. 2:36 = 156
    with get_db().connect() as conn:
        assert "cycling" in prefs.pace_types(conn, admin_id)


async def test_folder_click_fits_map(user: User) -> None:
    await _rides(user)
    await user.open("/")
    await user.should_see("Pendeln", retries=30)
    with user:
        [overview] = list(ElementFilter(kind=OverviewMap))
    calls: list[tuple] = []
    overview.run_method = lambda name, *args: calls.append((name, *args))  # type: ignore[method-assign]
    with user:
        [tree] = list(ElementFilter(kind=ui.tree, marker="library-tree"))
        folder = next(n["id"] for n in tree._props["nodes"] if n["label"] == "Pendeln")
    user.find(marker="library-tree").trigger("update:selected", folder)
    assert calls and calls[-1][0] == "fitItems" and len(calls[-1][1]) == 3


async def test_pwa_routes(user: User) -> None:
    manifest = await user.http_client.get("/manifest.json")
    assert manifest.status_code == 200
    assert manifest.headers["content-type"].startswith("application/manifest+json")
    data = manifest.json()
    assert data["display"] == "standalone" and any(i.get("purpose") == "maskable"
                                                   for i in data["icons"])  # fmt: skip
    for icon in data["icons"]:
        assert (await user.http_client.get(icon["src"])).status_code == 200
    sw = await user.http_client.get("/sw.js")
    assert sw.status_code == 200 and sw.headers["service-worker-allowed"] == "/"
    login_page = await user.http_client.get("/login")
    assert 'rel="manifest"' in login_page.text and "serviceWorker" in login_page.text
