"""Quick actions in the tree, top-level drop zone, section switches, synced map settings."""

from concurrent.futures import ThreadPoolExecutor

from nicegui import ElementFilter, ui
from nicegui.testing import User

from app import maps, prefs
from app.auth import users
from app.config import get_settings
from app.db import get_db
from app.library.service import get_library_service
from app.ui.components.map import OverviewMap
from tests.test_copy import root
from tests.test_dnd import _root_drop, node_id
from tests.test_phase2 import library
from tests.test_ui import login


def _tree(user: User) -> ui.tree:
    with user:
        [own] = list(ElementFilter(kind=ui.tree, marker="library-tree"))
    return own


def _node(nodes: list[dict], label: str) -> dict:
    stack = list(nodes)
    while stack:
        n = stack.pop()
        if n["label"] == label:
            return n
        stack.extend(n.get("children", []))
    raise AssertionError(label)


def _map(user: User) -> OverviewMap:
    with user:
        [overview] = list(ElementFilter(kind=OverviewMap))
    return overview


async def test_quick_actions_and_top_level_drop(user: User) -> None:
    library("admin")
    service = get_library_service()
    service._pool = ThreadPoolExecutor(1)  # type: ignore[assignment]
    await login(user)
    admin = users.list_users(get_db())[0]
    await service.scan(admin.id)
    await user.should_see("Touren", retries=30)

    nodes = _tree(user)._props["nodes"]
    assert _node(nodes, "Touren")["acts"] == "hsrd"
    # hide via the button next to the node
    tree = user.find(marker="library-tree")
    tree.trigger("node_action", {"id": _node(nodes, "Privat")["id"], "action": "h"})
    await user.should_see("Ausgeblendet.", retries=10)
    # rename via the button next to the node opens the dialog with the name
    tree.trigger("node_action", {"id": _node(nodes, "Privat")["id"], "action": "r"})
    await user.should_see("Umbenennen", retries=10)

    # a subfolder onto the top-level drop zone: out of its parent
    alpen = node_id(_tree(user)._props["nodes"], "Alpen")
    with user:
        [zone] = list(ElementFilter(marker="root-dropzone"))
    await _root_drop(user, zone, alpen)  # type: ignore[arg-type]
    await user.should_see("Verschoben.", retries=30)
    assert (root("admin") / "Alpen").is_dir()


async def test_sections_and_view_prefs(user: User) -> None:
    await login(user)
    await user.should_see("Bibliothek", retries=30)
    admin = users.list_users(get_db())[0]
    overview = _map(user)
    assert overview._props["hiddenSources"] == []

    # the visibility card in the map's filter (three buttons) emits "sources"
    card = user.find(kind=OverviewMap)
    card.trigger("sources", {"source": "library", "hidden": True})
    assert overview._props["hiddenSources"] == ["library"]
    card.trigger("sources", {"source": "garmin", "hidden": True})
    card.trigger("sources", {"source": "plans", "hidden": True})
    card.trigger("sources", {"source": "library", "hidden": False})
    card.trigger("sources", {"source": "bogus", "hidden": True})  # ignored
    with get_db().connect() as conn:
        assert prefs.hidden_sources(conn, admin.id) == ["garmin", "plans"]

    # display settings from the browser are kept for the user (all devices)
    view = {"map": {"base": "satellite", "relief": True}, "chips": {"hiddenTypes": ["run"]}}
    user.find(kind=OverviewMap).trigger("viewPrefs", view)  # hyphen -> camelCase
    with get_db().connect() as conn:
        assert prefs.map_view(conn, admin.id) == view
        prefs.set_map_view(conn, admin.id, {"map": {"x": "y" * 5000}})  # too big: ignored
        assert prefs.map_view(conn, admin.id) == view

    # a new page (another device) gets them as props
    await user.open("/")
    await user.should_see("Bibliothek", retries=30)
    overview = _map(user)
    assert overview._props["viewPrefs"] == view
    assert overview._props["hiddenSources"] == ["garmin", "plans"]


def test_route_overlays_config() -> None:
    cfg = maps.map_config(get_settings(), "online")
    assert cfg["routes"]["kinds"] == ["hiking", "cycling", "mtb"]
    assert "{kind}" in cfg["routes"]["tiles"] and "Waymarked" in cfg["routes"]["attribution"]
    from dataclasses import replace

    assert maps.map_config(replace(get_settings(), routes_url=None), "online")["routes"] is None


async def test_groups_collapse_again(user: User) -> None:
    from app.ui.library_panel import LibraryPanel

    await login(user)
    await user.should_see("Bibliothek", retries=30)
    LibraryPanel.GROUPS_SHOWN  # noqa: B018 (with no groups there is no toggle)
    await user.should_not_see(marker="groups-more")


async def test_drawer_width_is_kept_per_user(user: User) -> None:
    await login(user)
    await user.should_see("Bibliothek", retries=30)
    admin = users.list_users(get_db())[0]
    with user:
        [drawer] = list(ElementFilter(kind=ui.left_drawer))
    assert drawer._props["width"] == 320
    # the browser reports the dragged width once at the end (pf-drawer-width); out of range
    # is clamped, anything else ignored
    with get_db().transaction() as conn:
        assert prefs.set_drawer_width(conn, admin.id, 9999) == 640
        assert prefs.set_drawer_width(conn, admin.id, "x") is None
        prefs.set_drawer_width(conn, admin.id, 455.6)
    await user.open("/")
    await user.should_see("Bibliothek", retries=30)
    with user:
        [drawer] = list(ElementFilter(kind=ui.left_drawer))
    assert drawer._props["width"] == 455


def test_sidebar_shortlist() -> None:
    """Favourites only - without any the first five; everything once expanded."""
    from types import SimpleNamespace as NS

    from app.ui.library_panel import _shortlist

    entries = [NS(id=i, favorite=i in (3, 7)) for i in range(8)]
    assert [e.id for e in _shortlist(entries, False)] == [3, 7]
    assert len(_shortlist(entries, True)) == 8
    plain = [NS(id=i, favorite=False) for i in range(8)]
    assert [e.id for e in _shortlist(plain, False)] == [0, 1, 2, 3, 4]


async def test_smart_folder_favourites(user: User) -> None:
    from app.library import organise

    await login(user)
    await user.should_see("Bibliothek", retries=30)
    admin = users.list_users(get_db())[0]
    ids = [organise.save_smart_folder(get_db(), admin.id, f"Filter {i}", {}) for i in range(7)]
    await user.open("/")
    await user.should_see("Filter 4", retries=30)
    await user.should_not_see("Filter 5")  # without favourites: the first five
    await user.should_see("Alle 7 Smart Folders")
    user.find(marker="smart-more").click()
    await user.should_see("Filter 6")
    user.find(marker=f"smart-fav-{ids[6]}").click()
    user.find(marker="smart-more").click()  # "Weniger anzeigen"
    await user.should_see("Filter 6")  # the favourite is the list now
    await user.should_not_see("Filter 0")
    assert [f.favorite for f in organise.list_smart_folders(get_db(), admin.id)].count(True) == 1


def test_cadence_per_activity_type() -> None:
    """On foot the watch's strides per minute are shown as steps (x2), on a bike as U/min."""
    from app.ui import format as fmt

    assert fmt.cadence(52, "hiking") == ("Ø Schrittfrequenz", "104 Schritte/min")
    assert fmt.cadence(85, "running")[1] == "170 Schritte/min"
    assert fmt.cadence(80, "cycling") == ("Ø Trittfrequenz", "80 U/min")
    assert fmt.cadence(None, "running")[1] == "–"


async def test_sidebar_tab_is_remembered(user: User) -> None:
    await login(user)
    await user.should_see(marker="tab-garmin", retries=30)
    admin = users.list_users(get_db())[0]
    user.find(marker="tab-garmin").click()
    with get_db().connect() as conn:
        assert prefs.sidebar_tab(conn, admin.id) == "garmin"
        prefs.set_sidebar_tab(conn, admin.id, "bogus")  # ignored
        assert prefs.sidebar_tab(conn, admin.id) == "garmin"


def test_tree_marks_what_the_visibility_card_switches() -> None:
    from app.library.tree import _mark_sources

    plan, lib = {"id": "i:1", "plan": True}, {"id": "i:2", "plan": False}
    routes = {"id": "d:routes", "folder": True, "children": [plan]}
    mixed = {"id": "d:mixed", "folder": True, "children": [{**plan, "id": "i:3"}, lib]}
    empty = {"id": "d:empty", "folder": True, "children": []}
    _mark_sources([routes, mixed, empty])
    assert (plan["src"], lib["src"]) == ("plan", "lib")
    assert (routes["src"], mixed["src"], empty["src"]) == ("plan", "mix", "lib")
