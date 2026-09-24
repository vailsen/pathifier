import pytest

from app.auth import users
from app.auth.bootstrap import bootstrap_admin
from app.auth.users import UserError
from app.config import get_settings
from app.db import Database
from tests.conftest import ADMIN_PASSWORD, ADMIN_USER

PW = "correct horse battery"


def test_bootstrap_creates_admin_once(db: Database) -> None:
    assert bootstrap_admin(db, get_settings())
    assert not bootstrap_admin(db, get_settings())
    [admin] = users.list_users(db)
    assert admin.username == ADMIN_USER and admin.is_admin and admin.is_active
    assert users.authenticate(db, ADMIN_USER, ADMIN_PASSWORD) == admin


def test_bootstrap_without_env_creates_nobody(db: Database, monkeypatch) -> None:
    monkeypatch.delenv("PATHIFIER_ADMIN_PASSWORD")
    get_settings.cache_clear()
    assert not bootstrap_admin(db, get_settings())
    assert users.count_users(db) == 0


def test_create_normalizes_and_rejects_duplicates(db: Database) -> None:
    user = users.create_user(db, "  Anna.M ", PW)
    assert user.username == "anna.m" and not user.is_admin
    with pytest.raises(UserError, match="vergeben"):
        users.create_user(db, "ANNA.M", PW)


@pytest.mark.parametrize("name", ["a", "../x", ".hidden", "with space", "ümlaut", "x" * 33, ""])
def test_invalid_usernames(db: Database, name: str) -> None:
    with pytest.raises(UserError, match="Benutzername"):
        users.create_user(db, name, PW)


def test_short_password_rejected(db: Database) -> None:
    with pytest.raises(UserError, match="mindestens"):
        users.create_user(db, "bob", "short")


def test_password_is_hashed(db: Database) -> None:
    users.create_user(db, "bob", PW)
    with db.connect() as conn:
        pw_hash = conn.execute("SELECT pw_hash FROM users").fetchone()[0]
    assert PW not in pw_hash and pw_hash.startswith("$argon2")


def test_authenticate(db: Database) -> None:
    bob = users.create_user(db, "bob", PW)
    assert users.authenticate(db, "BOB", PW) == bob
    assert users.authenticate(db, "bob", "wrong password") is None
    assert users.authenticate(db, "nobody", PW) is None


def test_deactivated_user_cannot_log_in(db: Database) -> None:
    users.create_user(db, "admin", PW, is_admin=True)
    bob = users.create_user(db, "bob", PW)
    updated = users.set_active(db, bob.id, False)
    assert updated.session_version == bob.session_version + 1
    assert users.authenticate(db, "bob", PW) is None
    users.set_active(db, bob.id, True)
    assert users.authenticate(db, "bob", PW) is not None


def test_set_password_bumps_session_version(db: Database) -> None:
    bob = users.create_user(db, "bob", PW)
    updated = users.set_password(db, bob.id, "another password")
    assert updated.session_version == bob.session_version + 1
    assert users.authenticate(db, "bob", PW) is None
    assert users.authenticate(db, "bob", "another password") is not None


def test_last_active_admin_is_protected(db: Database) -> None:
    admin = users.create_user(db, "admin", PW, is_admin=True)
    for action in (
        lambda: users.set_admin(db, admin.id, False),
        lambda: users.set_active(db, admin.id, False),
        lambda: users.delete_user(db, admin.id),
    ):
        with pytest.raises(UserError, match="mindestens ein aktiver Admin"):
            action()

    second = users.create_user(db, "second", PW, is_admin=True)
    users.set_admin(db, admin.id, False)
    # an inactive admin does not count
    users.set_admin(db, admin.id, True)
    users.set_active(db, second.id, False)
    with pytest.raises(UserError):
        users.delete_user(db, admin.id)


def test_non_admins_are_not_blocked_by_admin_guard(db: Database) -> None:
    users.create_user(db, "admin", PW, is_admin=True)
    bob = users.create_user(db, "bob", PW)
    users.set_active(db, bob.id, False)
    users.delete_user(db, bob.id)
    assert users.get_user(db, bob.id) is None


def test_unknown_user(db: Database) -> None:
    with pytest.raises(UserError, match="nicht gefunden"):
        users.delete_user(db, 999)
    with pytest.raises(UserError, match="nicht gefunden"):
        users.set_password(db, 999, PW)


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        (None, "/"),
        ("", "/"),
        ("/admin/users", "/admin/users"),
        ("/?a=1", "/?a=1"),
        ("//evil.example", "/"),
        ("https://evil.example", "/"),
        ("/\\evil.example", "/"),
    ],
)
def test_safe_next(target: str | None, expected: str) -> None:
    from app.auth.session import safe_next

    assert safe_next(target) == expected
