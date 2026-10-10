import shutil
import subprocess
from pathlib import Path

import pytest
from nicegui.testing import User

from app.auth import users
from app.db import get_db
from app.library import organise
from app.ui.vr import MAX_TOURS, parse_ids, vr_items
from tests.test_api import library, logged_in, scan  # noqa: F401  (fixture)

ROOT = Path(__file__).parent
PW = "password-1234"


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_vr_geometry() -> None:
    """Terrain tiles, elevation and local coordinates of the 3D/VR view (pathifier_vrgeo.js)."""
    result = subprocess.run(
        ["node", str(ROOT / "js" / "vr_test.mjs")], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"


def test_parse_ids() -> None:
    assert parse_ids("3, 1,x,3,,2") == [3, 1, 2]  # order kept, junk and repeats dropped
    assert len(parse_ids(",".join(str(i) for i in range(500)))) == MAX_TOURS


async def test_vr_page_only_shows_own_or_shared_tracks(user: User, library: Path) -> None:  # noqa: F811
    await logged_in(user)
    await scan()
    db = get_db()
    admin = users.list_users(db)[0]
    with db.connect() as conn:
        ids = [r[0] for r in conn.execute(
            "SELECT id FROM items WHERE owner_id = ? AND kind = 'track' ORDER BY id",
            (admin.id,))]  # fmt: skip
    assert ids
    items = vr_items(admin.id, ids)
    assert [i["id"] for i in items] == ids and all(i["color"].startswith("#") for i in items)

    # someone else: nothing - until the folder is shared with them
    bob = users.create_user(db, "bob", PW)
    assert vr_items(bob.id, ids) == []
    organise.set_share(db, admin, "folder", "", "user", bob.id, "r")
    assert [i["id"] for i in vr_items(bob.id, ids)] == ids

    await user.open(f"/vr?ids={','.join(map(str, ids))}")
    await user.should_see(marker="vr")
    await user.open("/vr?ids=999999")
    await user.should_see("Keine Tour mit Strecke ausgewählt.")


async def test_focus_from_the_sidebar(user: User, library: Path, monkeypatch) -> None:  # noqa: F811
    """ "Nur das zeigen" in the tree action bar sends the ids of everything in the folder."""
    from nicegui import ElementFilter, ui

    from app.ui.components.map import OverviewMap

    sent: list[tuple] = []
    monkeypatch.setattr(OverviewMap, "focus", lambda self, ids, label: sent.append((ids, label)))
    await logged_in(user)
    await scan()
    with user:
        [tree] = list(ElementFilter(kind=ui.tree, marker="library-tree"))
    folder = next(n for n in tree._props["nodes"] if n.get("folder"))
    tree._props["selected"] = folder["id"]
    user.find(marker="library-tree").trigger("update:selected", folder["id"])
    user.find("action-focus").click()
    with get_db().connect() as conn:
        expected = {r[0] for r in conn.execute(
            "SELECT i.id FROM items i JOIN files f ON f.id = i.file_id "
            "WHERE f.rel_path LIKE ?", (folder["label"] + "/%",))}  # fmt: skip
    assert sent and set(sent[-1][0]) == expected and sent[-1][1] == folder["label"]
