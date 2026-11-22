from concurrent.futures import ThreadPoolExecutor

from nicegui import ElementFilter, ui
from nicegui.testing import User

from app.auth import users
from app.db import get_db
from app.library import organise
from app.library.service import get_library_service
from tests.test_copy import root
from tests.test_phase2 import PW, library
from tests.test_ui import login


def node_id(nodes: list[dict], label: str) -> str:
    stack = list(nodes)
    while stack:
        n = stack.pop()
        if n["label"] == label:
            return n["id"]
        stack.extend(n.get("children", []))
    raise AssertionError(label)


async def test_drag_and_drop(user: User) -> None:
    db = get_db()
    anna = users.create_user(db, "anna", PW)
    library("anna")
    library("admin")
    service = get_library_service()
    service._pool = ThreadPoolExecutor(1)  # type: ignore[assignment]
    await service.scan(anna.id)
    admin = users.list_users(db)[0]
    organise.set_share(db, anna, "folder", "Touren", "user", admin.id, "rw")
    await login(user)
    await user.should_see("Geteilt", retries=30)
    await service.scan(admin.id)

    def trees() -> tuple[ui.tree, ui.tree]:
        with user:
            [own] = list(ElementFilter(kind=ui.tree, marker="library-tree"))
            [shared] = list(ElementFilter(kind=ui.tree, marker="shared-tree"))
        return own, shared

    own, shared = trees()
    ride = node_id(own._props["nodes"], "ride.geojson")
    touren = node_id(own._props["nodes"], "Touren")

    # plain drop: move
    user.find(marker="library-tree").trigger("node_drop", {"source": ride, "target": touren,
                                                           "copy": False})  # fmt: skip
    await user.should_see("Verschoben.", retries=30)
    assert (root("admin") / "Touren" / "ride.geojson").exists()
    assert not (root("admin") / "Privat" / "ride.geojson").exists()

    # Ctrl/Alt + drop: copy (the original stays)
    own, shared = trees()
    ride = node_id(own._props["nodes"], "ride.geojson")
    privat = node_id(own._props["nodes"], "Privat")
    user.find(marker="library-tree").trigger("node_drop", {"source": ride, "target": privat,
                                                           "copy": True})  # fmt: skip
    await user.should_see("Kopiert nach „Privat“.", retries=30)
    assert (root("admin") / "Privat" / "ride.geojson").exists()
    assert (root("admin") / "Touren" / "ride.geojson").exists()

    # into anna's shared folder: always a copy, even without Ctrl
    own, shared = trees()
    ride = node_id(own._props["nodes"], "ride.geojson")
    annas = shared._props["nodes"][0]["id"]
    user.find(marker="library-tree").trigger("node_drop", {"source": ride, "target": annas,
                                                           "copy": False})  # fmt: skip
    await user.should_see("Kopiert nach „Touren“.", retries=30)
    assert (root("anna") / "Touren" / "ride.geojson").exists()
    assert (root("admin") / "Privat" / "ride.geojson").exists()

    # a folder cannot go into itself; dropping onto the heading moves to the top level
    own, _ = trees()
    touren = node_id(own._props["nodes"], "Touren")
    alpen = node_id(own._props["nodes"], "Alpen")
    user.find(marker="library-tree").trigger("node_drop", {"source": touren, "target": alpen,
                                                           "copy": False})  # fmt: skip
    await user.should_see("nicht in sich selbst", retries=10)
    with user:
        panel_row = next(e for e in ElementFilter(kind=ui.row) if "pf-drop-root" in e.classes)
    panel_row.props  # noqa: B018  (the heading row exists)
    user.find(kind=ui.row, marker=None).elements  # noqa: B018
    await _root_drop(user, panel_row, alpen)
    await user.should_see("Verschoben.", retries=30)
    assert (root("admin") / "Alpen").is_dir()


async def _root_drop(user: User, row: ui.row, source: str) -> None:
    with user:
        for listener in row._event_listeners.values():
            if listener.type == "drop":
                handler = listener.handler
    from nicegui import events

    with row:  # as NiceGUI does for a real event: inside the element's slot
        await handler(events.GenericEventArguments(sender=row, client=user.client,
                                                   args={"source": source, "copy": False}))  # fmt: skip
