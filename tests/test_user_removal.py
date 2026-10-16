"""Deleting a user removes their files and caches, not only the database rows."""

import pytest
from nicegui.testing import User

from app import user_removal
from app.auth import users
from app.auth.users import UserError
from app.config import get_settings
from app.db import Database, get_db
from app.library import organise
from tests.test_phase2 import PW, library, scan
from tests.test_ui import login


def _sha_keys(db: Database, owner: int) -> list[str]:
    with db.connect() as conn:
        return [f"{r[0]}-{r[1]}" for r in conn.execute(
            "SELECT f.sha256, i.idx_in_file FROM items i JOIN files f ON f.id = i.file_id "
            "WHERE i.owner_id = ?", (owner,))]  # fmt: skip


async def test_remove_user_and_data(db: Database) -> None:
    settings = get_settings()
    anna = users.create_user(db, "anna", PW)
    bob = users.create_user(db, "bob", PW)
    await scan(db, anna)
    await scan(db, bob)  # the same fixture files: shared cache keys
    home = settings.users_dir / "anna"
    (home / "garmin").mkdir(parents=True)
    (home / "garmin" / "123.fit").write_bytes(b"fit")
    with db.connect() as conn:
        anna_items = [r[0] for r in conn.execute(
            "SELECT id FROM items WHERE owner_id = ?", (anna.id,))]  # fmt: skip
        bob_item = conn.execute("SELECT id FROM items WHERE owner_id = ?", (bob.id,)).fetchone()[0]
    cache = settings.cache_dir
    (cache / "thumbs").mkdir(parents=True)
    for i in [*anna_items, bob_item]:
        (cache / "thumbs" / f"{i}-k.img").write_bytes(b"x")
    (cache / "immich-mini" / str(anna.id)).mkdir(parents=True)
    (cache / "immich-mini" / str(anna.id) / "1.webp").write_bytes(b"x")
    (cache / "timed").mkdir()
    shared_key = _sha_keys(db, anna.id)[0]
    (cache / "timed" / f"{shared_key}.npy").write_bytes(b"x")  # bob has the same file
    (cache / "timed" / "only-anna-0.npy").write_bytes(b"x")
    organise.set_share(db, anna, "folder", "Touren", "user", bob.id, "r")

    inv = user_removal.inventory(db, settings, anna)
    assert inv.library_files == 2 and inv.shares == 1 and inv.disk_bytes > 0 and not inv.immich

    result = await user_removal.remove_user(db, settings, anna.id)
    assert result.problems == []
    assert users.get_user(db, anna.id) is None
    assert not home.exists()  # library, Garmin, everything below users/anna
    assert (settings.users_dir / "bob" / "library").is_dir()  # others untouched
    assert not any((cache / "thumbs" / f"{i}-k.img").exists() for i in anna_items)
    assert (cache / "thumbs" / f"{bob_item}-k.img").exists()
    assert not (cache / "immich-mini" / str(anna.id)).exists()
    assert (cache / "timed" / f"{shared_key}.npy").exists()  # still bob's
    with db.connect() as conn:
        assert (
            conn.execute("SELECT count(*) FROM files WHERE owner_id = ?", (anna.id,)).fetchone()[0]
            == 0
        )
        assert conn.execute("SELECT count(*) FROM shares").fetchone()[0] == 0

    # a new account with the old name starts empty
    users.create_user(db, "anna", PW)
    assert not (settings.users_dir / "anna" / "library").exists()


async def test_last_admin_is_kept_with_its_data(db: Database) -> None:
    admin = users.create_user(db, "boss", PW, is_admin=True)
    library("boss")
    with pytest.raises(UserError):
        await user_removal.remove_user(db, get_settings(), admin.id)
    assert (get_settings().users_dir / "boss" / "library").is_dir()
    assert users.get_user(db, admin.id) is not None


async def test_admin_deletes_user_with_data(user: User) -> None:
    await login(user)
    await user.should_see("Bibliothek", retries=30)
    bob = users.create_user(get_db(), "bob", PW)
    root = library("bob")
    await user.open("/admin/users")
    await user.should_see("bob")
    user.find(marker="delete-bob").click()
    await user.should_see("„bob“ und alle Daten löschen?", retries=30)
    await user.should_see("• Bibliothek: 0 Dateien")  # not scanned yet; the files still go
    user.find("delete-confirm").type("falsch")
    user.find("delete-ok").click()
    await user.should_see("Der Name stimmt nicht.")
    assert root.is_dir()
    user.find("delete-confirm").clear().type("bob")
    user.find("delete-ok").click()
    await user.should_see("Benutzer und Daten gelöscht.", retries=50)
    assert users.get_user(get_db(), bob.id) is None and not root.parent.exists()
