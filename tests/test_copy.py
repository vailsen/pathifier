from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from nicegui import ElementFilter, ui
from nicegui.testing import User

from app.auth import users
from app.config import get_settings
from app.db import Database, get_db
from app.library import ops, organise
from app.library.organise import Target
from app.library.paths import PathError
from app.library.scanner import scan_library
from app.library.styles import Style
from app.library.tree import build_tree
from tests.test_phase2 import PW, item_id, library, scan
from tests.test_ui import login


def root(username: str) -> Path:
    return get_settings().users_dir / username / "library"


def test_ops_copy(tmp_path: Path) -> None:
    src, dst = tmp_path / "a", tmp_path / "b"
    (src / "Touren" / "Alpen").mkdir(parents=True)
    (src / "Touren" / "Alpen" / "Runde.gpx").write_text("x")
    (src / "Touren" / ".stfolder").mkdir()
    (src / "Touren" / "Runde.sync-conflict-20240101-000000-ABCDEFG.gpx").write_text("c")
    dst.mkdir()
    pairs = ops.copy(src, ["Touren"], dst, "")
    assert ("Touren", "Touren") in pairs and (
        "Touren/Alpen/Runde.gpx",
        "Touren/Alpen/Runde.gpx",
    ) in pairs
    assert not (dst / "Touren" / ".stfolder").exists()  # Syncthing artefacts stay behind
    assert not list((dst / "Touren").glob("*sync-conflict*"))
    # name clash: numbered instead of refused; the original is untouched
    assert ops.copy(src, ["Touren/Alpen/Runde.gpx"], src, "Touren/Alpen") == [
        ("Touren/Alpen/Runde.gpx", "Touren/Alpen/Runde (2).gpx")
    ]
    assert (src / "Touren" / "Alpen" / "Runde.gpx").exists()
    with pytest.raises(ops.OpsError, match="in sich selbst"):
        ops.copy(src, ["Touren"], src, "Touren/Alpen")
    with pytest.raises((ops.OpsError, PathError)):
        ops.copy(src, ["../etc"], dst, "")


async def test_copy_from_share_with_metadata(db: Database) -> None:
    anna = users.create_user(db, "anna", PW)
    bob = users.create_user(db, "bob", PW)
    await scan(db, anna)
    organise.set_share(db, anna, "folder", "Touren", "user", bob.id, "r")  # read only
    runde = item_id(db, anna.id, "Rundweg & Gipfel")
    organise.update_note(db, anna, runde, "**Schöne** Runde")
    organise.update_type(db, anna, runde, "cycling")
    organise.update_style(db, anna, Target(anna.id, "item", str(runde), "Touren/Alpen/Runde.gpx"),
                          Style(color="#EB6834", pattern="dash"))  # fmt: skip

    root("bob").mkdir(parents=True)
    pairs = ops.copy(root("anna"), ["Touren"], root("bob"), "")
    with ThreadPoolExecutor(1) as pool:
        await scan_library(db, bob.id, root("bob"), pool, tolerance_m=10)
    assert organise.copy_metadata(db, bob, anna.id, bob.id, pairs) >= 1

    copy = item_id(db, bob.id, "Rundweg & Gipfel")
    assert copy != runde
    assert organise.get_note(db, copy) == "**Schöne** Runde"
    with db.connect() as conn:
        t = conn.execute(
            "SELECT t.key FROM type_overrides o JOIN activity_types t ON t.id = o.type_id "
            "WHERE o.item_id = ?",
            (copy,),
        ).fetchone()
        style = conn.execute(
            "SELECT color, pattern FROM styles WHERE owner_id = ? AND target_kind = 'item' "
            "AND target_ref = ?",
            (bob.id, str(copy)),
        ).fetchone()
    assert t[0] == "cycling" and tuple(style) == ("#EB6834", "dash")
    # the copy is bob's own and private; anna's original is unchanged
    with db.connect() as conn:
        tree = build_tree(conn, bob.id)
    assert any(n["label"] == "Touren" for n in tree.nodes)
    organise.update_note(db, bob, copy, "meine Notiz")
    assert organise.get_note(db, runde) == "**Schöne** Runde"


async def test_copy_in_the_ui(user: User) -> None:
    db = get_db()
    anna = users.create_user(db, "anna", PW)
    library("anna")
    library("admin")
    from app.library.service import get_library_service

    service = get_library_service()
    service._pool = ThreadPoolExecutor(1)  # type: ignore[assignment]
    await service.scan(anna.id)
    admin = users.list_users(db)[0]
    organise.set_share(db, anna, "folder", "Touren", "user", admin.id, "r")
    await login(user)
    await user.should_see("Geteilt", retries=30)
    await service.scan(admin.id)

    # select anna's shared folder and copy it into the own library
    with user:
        [shared] = list(ElementFilter(kind=ui.tree, marker="shared-tree"))
    root_id = shared._props["nodes"][0]["id"]
    shared._props["selected"] = root_id
    user.find(marker="shared-tree").trigger("update:selected", root_id)
    user.find("action-copy").click()
    await user.should_see("copy-target")
    user.find("copy-ok").click()
    await user.should_see("nach „Bibliothek“", retries=30)
    assert (root("admin") / "Touren (2)" / "Alpen" / "Runde.gpx").exists()  # own Touren existed
