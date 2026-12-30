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


def test_env_admin_promotes_an_existing_account(db: Database, monkeypatch) -> None:
    users.create_user(db, "root", PW, is_admin=True)
    anna = users.create_user(db, "anna", PW)
    monkeypatch.setenv("PATHIFIER_ADMIN_USER", "Anna")
    get_settings.cache_clear()
    assert not bootstrap_admin(db, get_settings())  # nobody created ...
    assert users.get_user(db, anna.id).is_admin  # ... but anna promoted
    assert users.authenticate(db, "anna", PW)  # password untouched
    assert users.get_user(db, users.authenticate(db, "root", PW).id).is_admin  # others stay
    assert users.count_users(db) == 2


def test_env_admin_without_account_changes_nothing(db: Database, monkeypatch) -> None:
    users.create_user(db, "root", PW, is_admin=True)
    monkeypatch.setenv("PATHIFIER_ADMIN_USER", "ghost")
    get_settings.cache_clear()
    assert not bootstrap_admin(db, get_settings())
    assert [u.username for u in users.list_users(db)] == ["root"]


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


def test_recovery_code_resets_once(db: Database) -> None:
    anna = users.create_user(db, "anna", PW)
    assert not users.has_recovery_code(db, anna.id)
    assert (
        users.reset_with_recovery_code(db, "anna", "ABCDE-FGHJK-LMNPQ-RSTUV", "new-pass-123")
        is None
    )
    code = users.new_recovery_code(db, anna.id)
    assert len(code) == 23 and users.has_recovery_code(db, anna.id)
    # wrong name or code: None, nothing changes
    assert users.reset_with_recovery_code(db, "bob", code, "new-pass-123") is None
    wrong = code[:-1] + ("3" if code[-1] == "2" else "2")  # never the code itself
    assert users.reset_with_recovery_code(db, "anna", wrong, "new-pass-123") is None
    with pytest.raises(UserError):  # too short: the code is not used up
        users.reset_with_recovery_code(db, "anna", code, "short")
    # typed loosely (lower case, without dashes) still counts
    loose = code.replace("-", " ").lower()
    updated = users.reset_with_recovery_code(db, " Anna ", loose, "new-pass-123")
    assert updated is not None and updated.session_version == anna.session_version + 1
    assert users.authenticate(db, "anna", "new-pass-123") is not None
    assert users.authenticate(db, "anna", PW) is None
    # single use
    assert not users.has_recovery_code(db, anna.id)
    assert users.reset_with_recovery_code(db, "anna", code, "other-pass-123") is None
    # a new code replaces the old one; deactivated accounts cannot reset
    old = users.new_recovery_code(db, anna.id)
    new = users.new_recovery_code(db, anna.id)
    assert users.reset_with_recovery_code(db, "anna", old, "other-pass-123") is None
    users.set_active(db, anna.id, False)
    assert users.reset_with_recovery_code(db, "anna", new, "other-pass-123") is None


def test_reset_link_is_one_time_and_expires(db: Database, monkeypatch) -> None:
    anna = users.create_user(db, "anna", PW)
    token = users.create_reset_link(db, anna.id)
    assert users.reset_link_user(db, token) == anna
    assert users.reset_link_user(db, "nope") is None
    with pytest.raises(UserError):
        users.reset_with_link(db, token, "short")
    assert users.reset_with_link(db, token, "new-pass-123") is not None
    assert users.authenticate(db, "anna", "new-pass-123") is not None
    assert users.reset_link_user(db, token) is None  # used
    assert users.reset_with_link(db, token, "other-pass-123") is None
    # a newer link replaces the older one; setting a password drops open links
    first = users.create_reset_link(db, anna.id)
    second = users.create_reset_link(db, anna.id)
    assert users.reset_link_user(db, first) is None and users.reset_link_user(db, second)
    users.set_password(db, anna.id, "admin-set-pass-1")
    assert users.reset_link_user(db, second) is None
    # expired
    late = users.create_reset_link(db, anna.id)
    real = users.time.time
    monkeypatch.setattr(users.time, "time", lambda: real() + users.RESET_LINK_TTL_S + 1)
    assert users.reset_link_user(db, late) is None
    assert users.reset_with_link(db, late, "other-pass-123") is None


def test_no_reset_link_for_sso_accounts(db: Database) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO users (username, pw_hash, auth_source) VALUES ('sso', ?, 'oidc')",
            (users.NO_PASSWORD,),
        )
    sso = next(u for u in users.list_users(db) if u.username == "sso")
    with pytest.raises(UserError):
        users.create_reset_link(db, sso.id)


def test_first_start_mistakes_are_one_readable_line(tmp_path, monkeypatch):
    from dataclasses import replace

    from app.auth.bootstrap import check_first_start
    from app.config import ConfigError
    from app.db import Database
    from app.i18n import in_language

    db = Database(tmp_path / "index.sqlite")
    ok = replace(
        get_settings(), data_dir=tmp_path, admin_user="admin", admin_password="long-enough-1"
    )
    check_first_start(db, ok)
    short = replace(ok, admin_password="short")
    with pytest.raises(ConfigError, match=r"PATHIFIER_ADMIN_PASSWORD.*at least 10"):
        in_language("en", check_first_start, db, short)
    db.init()
    with pytest.raises(ConfigError):  # tables there, still nobody in them
        check_first_start(db, short)
    bootstrap_admin(db, ok)
    check_first_start(db, short)  # an account exists: the variable no longer matters
    monkeypatch.setattr("os.access", lambda *_: False)
    with pytest.raises(ConfigError, match="No write access"):
        in_language("en", check_first_start, db, ok)
