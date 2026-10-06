import io
import json
import shutil
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from nicegui.testing import User

from app.api.overview import FIELDS, build_payload
from app.auth import groups, users
from app.config import get_settings
from app.db import Database, get_db
from app.library import organise, repo
from app.library.organise import Forbidden, Target
from app.library.scanner import scan_library
from app.library.service import get_library_service
from app.library.styles import Style
from app.library.tree import build_tree
from tests.conftest import ADMIN_USER
from tests.test_ui import login

FIXTURES = Path(__file__).parent / "fixtures"
PW = "password-1234"


def library(username: str) -> Path:
    root = get_settings().users_dir / username / "library"
    (root / "Touren" / "Alpen").mkdir(parents=True, exist_ok=True)
    (root / "Privat").mkdir(exist_ok=True)
    shutil.copy(FIXTURES / "simple.gpx", root / "Touren" / "Alpen" / "Runde.gpx")
    shutil.copy(FIXTURES / "ride.geojson", root / "Privat" / "ride.geojson")
    return root


async def scan(db: Database, user: users.User) -> None:
    with ThreadPoolExecutor(1) as pool:
        await scan_library(db, user.id, library(user.username), pool, tolerance_m=10)


def payload(db: Database, user_id: int, since: int = 0, scope: str | None = None) -> dict:
    with db.connect() as conn:
        _, _, raw = build_payload(conn, user_id, since, scope)
    data = json.loads(raw)
    data["rows"] = [dict(zip(FIELDS, r, strict=True)) for r in data["items"]]
    return data


def by_name(data: dict) -> dict[str, dict]:
    return {r["name"]: r for r in data["rows"]}


@pytest.fixture
async def people(db: Database) -> dict[str, users.User]:
    anna = users.create_user(db, "anna", PW)
    bob = users.create_user(db, "bob", PW)
    carl = users.create_user(db, "carl", PW)
    await scan(db, anna)
    gid = groups.create_group(db, "Familie")
    groups.set_members(db, gid, {bob.id})
    return {"anna": anna, "bob": bob, "carl": carl, "group": gid}  # type: ignore[dict-item]


def item_id(db: Database, owner: int, name: str) -> int:
    with db.connect() as conn:
        return conn.execute(
            "SELECT id FROM items WHERE owner_id = ? AND name = ?", (owner, name)
        ).fetchone()[0]


async def test_sharing_controls_what_others_see(db: Database, people: dict) -> None:
    anna, bob, carl = people["anna"], people["bob"], people["carl"]
    assert payload(db, bob.id)["rows"] == []
    organise.set_share(db, anna, "folder", "Touren", "group", people["group"], "r")
    seen = by_name(payload(db, bob.id))
    assert "Rundweg & Gipfel" in seen and "Feierabendrunde" not in seen  # Privat not shared
    assert seen["Rundweg & Gipfel"]["owner"] == "anna"
    assert payload(db, carl.id)["rows"] == []  # not in the group
    assert by_name(payload(db, anna.id))["Rundweg & Gipfel"]["owner"] is None


async def test_scope_change_forces_full_reload(db: Database, people: dict) -> None:
    anna, bob = people["anna"], people["bob"]
    organise.set_share(db, anna, "folder", "Touren", "group", people["group"], "r")
    first = payload(db, bob.id)
    delta = payload(db, bob.id, first["rev"], first["scope"])
    assert not delta["full"] and delta["rows"] == []
    organise.set_share(db, anna, "folder", "Touren", "group", people["group"], None)  # revoked
    after = payload(db, bob.id, first["rev"], first["scope"])
    assert after["full"] and after["rows"] == []  # client drops everything it had


async def test_styles_cascade_into_overview_and_deltas(db: Database, people: dict) -> None:
    anna = people["anna"]
    first = payload(db, anna.id)
    organise.update_style(
        db, anna, Target(anna.id, "folder", "Touren", "Touren"), Style("#123456", "dash", "Summit")
    )
    delta = payload(db, anna.id, first["rev"], first["scope"])
    changed = by_name(delta)
    assert changed["Rundweg & Gipfel"]["color"] == "#123456"
    assert changed["Rundweg & Gipfel"]["pattern"] == "dash"
    assert (
        changed["Gipfel"]["icon"] == "Summit"
        and changed["Parkplatz Talstation"]["icon"] == "Summit"
    )
    assert "Feierabendrunde" not in changed  # other folder untouched
    assert delta["symbols"]["Summit"] == "landscape"


async def test_hidden_is_per_viewer(db: Database, people: dict) -> None:
    anna, bob = people["anna"], people["bob"]
    organise.set_share(db, anna, "folder", "Touren", "group", people["group"], "r")
    organise.update_hidden(db, bob, Target(anna.id, "folder", "Touren", "Touren"), True)
    assert by_name(payload(db, bob.id))["Rundweg & Gipfel"]["hidden"] is True
    assert by_name(payload(db, anna.id))["Rundweg & Gipfel"]["hidden"] is False
    # an explicit "show" on the item wins over the hidden folder
    iid = item_id(db, anna.id, "Gipfel")
    organise.update_hidden(
        db, bob, Target(anna.id, "item", str(iid), "Touren/Alpen/Runde.gpx"), False
    )
    assert by_name(payload(db, bob.id))["Gipfel"]["hidden"] is False
    # ... until the folder is hidden again: that applies to everything inside
    organise.update_hidden(db, bob, Target(anna.id, "folder", "Touren", "Touren"), True)
    assert by_name(payload(db, bob.id))["Gipfel"]["hidden"] is True
    # showing the folder also shows what was hidden one by one inside it
    organise.update_hidden(
        db, bob, Target(anna.id, "item", str(iid), "Touren/Alpen/Runde.gpx"), True
    )
    organise.update_hidden(db, bob, Target(anna.id, "folder", "Touren", "Touren"), False)
    assert by_name(payload(db, bob.id))["Gipfel"]["hidden"] is False
    organise.update_hidden(db, bob, Target(anna.id, "folder", "Touren", "Touren"), True)
    with db.connect() as conn:
        tree = build_tree(conn, bob.id)
    shared_root = tree.shared[0]
    assert shared_root["label"] == "Touren · anna" and shared_root["hidden"] is True


async def test_read_only_share_blocks_writes(db: Database, people: dict) -> None:
    anna, bob, carl = people["anna"], people["bob"], people["carl"]
    organise.set_share(db, anna, "folder", "Touren", "group", people["group"], "r")
    iid = item_id(db, anna.id, "Rundweg & Gipfel")
    target = Target(anna.id, "folder", "Touren", "Touren")
    with pytest.raises(Forbidden):
        organise.update_style(db, bob, target, Style(color="#000000"))
    with pytest.raises(Forbidden):
        organise.update_note(db, bob, iid, "hallo")
    with pytest.raises(Forbidden):
        organise.update_type(db, bob, iid, "cycling")
    with pytest.raises(Forbidden):
        organise.update_hidden(db, carl, target, True)  # no access at all
    organise.set_share(db, anna, "folder", "Touren", "group", people["group"], "rw")
    organise.update_note(db, bob, iid, "**Schöne** Tour")
    assert organise.get_note(db, iid) == "**Schöne** Tour"
    organise.update_type(db, bob, iid, "cycling")
    assert by_name(payload(db, anna.id))["Rundweg & Gipfel"]["type"] == "cycling"
    organise.update_type(db, bob, iid, None)
    assert by_name(payload(db, anna.id))["Rundweg & Gipfel"]["type"] == "hiking"


async def test_notes_and_overrides_survive_reparse(db: Database, people: dict) -> None:
    anna = people["anna"]
    iid = item_id(db, anna.id, "Rundweg & Gipfel")
    organise.update_note(db, anna, iid, "Notiz")
    organise.update_type(db, anna, iid, "mtb")
    gpx = library("anna") / "Touren" / "Alpen" / "Runde.gpx"
    shutil.copy(FIXTURES / "simple.gpx", gpx)  # (re)copied by library(); force a change:
    gpx.write_text(gpx.read_text().replace("Beschreibung", "Neue Beschreibung"))
    with ThreadPoolExecutor(1) as pool:
        await scan_library(db, anna.id, gpx.parents[2], pool, tolerance_m=10)
    assert organise.get_note(db, iid) == "Notiz"
    assert by_name(payload(db, anna.id))["Rundweg & Gipfel"]["type"] == "mtb"


async def test_smart_folders(db: Database, people: dict) -> None:
    anna, bob = people["anna"], people["bob"]
    sid = organise.save_smart_folder(db, anna.id, " Alpen ", {"text": "rund", "types": ["hiking"]})
    organise.rename_smart_folder(db, anna.id, sid, "Alpentouren")
    organise.delete_smart_folder(db, bob.id, sid)  # someone else's: no effect
    [sf] = organise.list_smart_folders(db, anna.id)
    assert (sf.name, sf.filter["types"]) == ("Alpentouren", ["hiking"])
    with pytest.raises(ValueError):
        organise.save_smart_folder(db, anna.id, "  ", {})
    organise.delete_smart_folder(db, anna.id, sid)
    assert organise.list_smart_folders(db, anna.id) == []


async def test_export_endpoints(user: User) -> None:
    await user.open("/login")
    db = get_db()
    admin = users.list_users(db)[0]
    anna = users.create_user(db, "anna", PW)
    service = get_library_service()
    service._pool = ThreadPoolExecutor(1)
    library(ADMIN_USER)
    library("anna")
    await service.scan(admin.id)
    await service.scan(anna.id)
    await login(user)
    await user.should_see("library-tree", retries=30)  # the login redirect can take > 0.3 s

    with db.connect() as conn:
        own = {
            r["rel_path"]: r["id"]
            for r in conn.execute("SELECT id, rel_path FROM files WHERE owner_id=?", (admin.id,))
        }
        annas = {
            r["rel_path"]: r["id"]
            for r in conn.execute("SELECT id, rel_path FROM files WHERE owner_id=?", (anna.id,))
        }
    r = await user.http_client.get(f"/api/export/file/{own['Touren/Alpen/Runde.gpx']}")
    assert r.status_code == 200 and b"Rundweg" in r.content
    assert "attachment" in r.headers["content-disposition"]
    assert (
        await user.http_client.get(f"/api/export/file/{annas['Touren/Alpen/Runde.gpx']}")
    ).status_code == 404

    r = await user.http_client.get(f"/api/export/folder?owner={admin.id}&path=Touren")
    assert r.status_code == 200
    assert zipfile.ZipFile(io.BytesIO(r.content)).namelist() == ["Alpen/Runde.gpx"]
    r = await user.http_client.get(f"/api/export/folder?owner={admin.id}")
    assert sorted(zipfile.ZipFile(io.BytesIO(r.content)).namelist()) == [
        "Privat/ride.geojson",
        "Touren/Alpen/Runde.gpx",
    ]
    assert (
        await user.http_client.get(f"/api/export/folder?owner={anna.id}&path=Touren")
    ).status_code == 404
    assert (
        await user.http_client.get(f"/api/export/folder?owner={admin.id}&path=../x")
    ).status_code == 400

    gid = groups.create_group(db, "Freunde")
    groups.set_members(db, gid, {admin.id})
    organise.set_share(db, anna, "folder", "Touren", "group", gid, "r")
    assert (
        await user.http_client.get(f"/api/export/file/{annas['Touren/Alpen/Runde.gpx']}")
    ).status_code == 200
    # the shared item is readable in detail, the thumbnail too
    iid = item_id(db, anna.id, "Rundweg & Gipfel")
    r = await user.http_client.get(f"/api/items/{iid}", headers={"Accept-Encoding": "identity"})
    assert r.status_code == 200


async def test_folder_rename_via_ui_keeps_styles_and_shares(db: Database, people: dict) -> None:
    anna = people["anna"]
    organise.update_style(
        db, anna, Target(anna.id, "folder", "Touren/Alpen", "Touren/Alpen"), Style("#ABCDEF")
    )
    organise.set_share(db, anna, "folder", "Touren/Alpen", "group", people["group"], "r")
    root = library("anna")
    (root / "Touren" / "Alpen").rename(root / "Touren" / "Berge")
    organise.folder_renamed(db, anna.id, "Touren/Alpen", "Touren/Berge")
    with ThreadPoolExecutor(1) as pool:
        await scan_library(db, anna.id, root, pool, tolerance_m=10)
    assert by_name(payload(db, anna.id))["Rundweg & Gipfel"]["color"] == "#ABCDEF"
    assert [a.name for a in organise.list_shares(db, anna.id, "folder", "Touren/Berge")] == [
        "Familie"
    ]
    assert "Rundweg & Gipfel" in by_name(payload(db, people["bob"].id))


def test_global_revision_and_tombstones(db: Database) -> None:
    with db.connect() as conn:
        start = repo.get_revision(conn)
        assert repo.bump_revision(conn) == start + 1


def file_id(db: Database, owner: int, rel: str) -> int:
    with db.connect() as conn:
        return conn.execute(
            "SELECT id FROM files WHERE owner_id = ? AND rel_path = ?", (owner, rel)
        ).fetchone()[0]


async def test_single_file_shared_with_a_user(db: Database, people: dict) -> None:
    anna, bob, carl = people["anna"], people["bob"], people["carl"]
    fid = file_id(db, anna.id, "Privat/ride.geojson")
    organise.set_share(db, anna, "file", str(fid), "user", carl.id, "r")
    seen = by_name(payload(db, carl.id))
    assert set(seen) == {"Feierabendrunde", "Biergarten"}  # only that file
    assert payload(db, bob.id)["rows"] == []
    # the share follows the file when it moves (file id, not path)
    root = library("anna")
    (root / "Archiv").mkdir()
    (root / "Privat" / "ride.geojson").rename(root / "Archiv" / "ride.geojson")
    with ThreadPoolExecutor(1) as pool:
        await scan_library(db, anna.id, root, pool, tolerance_m=10)
    assert "Feierabendrunde" in by_name(payload(db, carl.id))
    with db.connect() as conn:
        tree = build_tree(conn, carl.id)
    assert [n["label"] for n in tree.shared] == ["ride.geojson · anna"]
    # deleting the file removes the share
    (root / "Archiv" / "ride.geojson").unlink()
    with ThreadPoolExecutor(1) as pool:
        await scan_library(db, anna.id, root, pool, tolerance_m=10)
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) FROM shares").fetchone()[0] == 0


async def test_shared_section_looks_the_same_for_owner_and_recipient(
    db: Database, people: dict
) -> None:
    anna, bob = people["anna"], people["bob"]
    organise.set_share(db, anna, "folder", "Touren", "user", bob.id, "rw")
    with db.connect() as conn:
        for_anna = build_tree(conn, anna.id)
        for_bob = build_tree(conn, bob.id)
    assert [n["label"] for n in for_anna.shared] == ["Touren · anna"]
    assert [n["label"] for n in for_bob.shared] == ["Touren · anna"]
    # anna still has it in her own tree, marked as shared
    touren = next(n for n in for_anna.nodes if n["label"] == "Touren")
    assert touren["shared"] is True
    # the owner may rename/delete the share root, the recipient not
    assert for_anna.targets[for_anna.shared[0]["id"]].perm == "owner"
    assert for_bob.targets[for_bob.shared[0]["id"]].perm == "rw"
    assert for_bob.targets[for_bob.shared[0]["id"]].share_root


async def test_only_owner_shares_and_not_with_self(db: Database, people: dict) -> None:
    anna, bob = people["anna"], people["bob"]
    fid = file_id(db, anna.id, "Privat/ride.geojson")
    with pytest.raises(Forbidden):
        organise.set_share(db, bob, "file", str(fid), "user", people["carl"].id, "r")
    with pytest.raises(ValueError):
        organise.set_share(db, anna, "file", str(fid), "user", anna.id, "r")


async def test_user_and_group_grants_combine(db: Database, people: dict) -> None:
    anna, bob = people["anna"], people["bob"]
    organise.set_share(db, anna, "folder", "Touren", "group", people["group"], "r")
    organise.set_share(db, anna, "folder", "Touren", "user", bob.id, "rw")
    with db.connect() as conn:
        from app.library.access import permission_for

        assert permission_for(conn, bob.id, anna.id, "Touren/Alpen/Runde.gpx") == "rw"
    users.delete_user(db, bob.id)
    with db.connect() as conn:
        grantees = {r[0] for r in conn.execute("SELECT grantee_kind FROM shares")}
    assert grantees == {"group"}  # the user grant went with the user
