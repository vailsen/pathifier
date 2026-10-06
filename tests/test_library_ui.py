import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from nicegui import ui
from nicegui.testing import User

from app.auth import users
from app.config import get_settings
from app.db import get_db
from app.library.service import get_library_service
from tests.conftest import ADMIN_USER
from tests.test_ui import login

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def library() -> Path:
    root = get_settings().users_dir / ADMIN_USER / "library"
    (root / "Touren").mkdir(parents=True)
    shutil.copy(FIXTURES / "simple.gpx", root / "Touren" / "Runde.gpx")
    shutil.copy(FIXTURES / "ride.geojson", root / "Touren" / "ride.geojson")
    shutil.copy(
        FIXTURES / "simple.gpx", root / "Touren" / "Runde.sync-conflict-20240101-120000-ABCDEF1.gpx"
    )
    return root


async def open_home(user: User) -> None:
    service = get_library_service()
    service._pool = ThreadPoolExecutor(1)
    await user.open("/login")
    await service.scan(users.list_users(get_db())[0].id)
    await login(user)
    await user.should_see("library-tree", retries=30)


def tree(user: User) -> ui.tree:
    return user.find("library-tree").elements.pop()


def labels(nodes: list[dict]) -> set[str]:
    out = set()
    for n in nodes:
        out.add(n["label"])
        out |= labels(n.get("children", []))
    return out


async def test_tree_shows_files_items_and_conflicts(user: User, library: Path) -> None:
    await open_home(user)
    nodes = tree(user)._props["nodes"]
    assert labels(nodes) >= {"Touren", "Runde.gpx", "Rundweg & Gipfel", "ride.geojson"}
    await user.should_see("1 Sync-Konflikt(e)")


async def test_create_rename_delete_folder(user: User, library: Path) -> None:
    await open_home(user)
    user.find("new-folder").click()
    user.find("name-input").type("Neu")
    user.find("name-ok").click()
    await user.should_see("Ordner angelegt.")
    assert (library / "Neu").is_dir()
    assert "Neu" in labels(tree(user)._props["nodes"])
    await user.should_not_see("name-input", retries=20)  # dialog removed after closing

    t = tree(user)
    owner = users.list_users(get_db())[0].id
    t.props("selected=d:Neu")
    t.run_method("setSelected", "d:Neu")  # no-op in simulation
    for handler in t._select_handlers:
        handler(type("E", (), {"value": f"d:{owner}:Neu", "sender": t})())
    user.find("action-rename").click()
    user.find("name-input").clear().type("Umbenannt")
    user.find("name-ok").click()
    await user.should_see("Umbenannt.")
    await user.should_not_see("name-input", retries=20)
    assert (library / "Umbenannt").is_dir() and not (library / "Neu").exists()

    for handler in t._select_handlers:
        handler(type("E", (), {"value": f"d:{owner}:Umbenannt", "sender": t})())
    user.find("action-delete").click()
    user.find("delete-ok").click()
    await user.should_see("Gelöscht.")
    assert not (library / "Umbenannt").exists()
