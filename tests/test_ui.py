import re

from nicegui.testing import User

from app.auth import users
from app.db import get_db
from tests.conftest import ADMIN_PASSWORD, ADMIN_USER


async def login(user: User, username: str = ADMIN_USER, password: str = ADMIN_PASSWORD) -> None:
    await user.open("/login")
    user.find("username").type(username)
    user.find("password").type(password)
    user.find("Anmelden").click()


async def test_anonymous_is_redirected_to_login(user: User) -> None:
    await user.open("/admin/users")
    await user.should_see("Anmelden")
    await user.should_not_see("Benutzerverwaltung")


async def test_login_shows_map(user: User) -> None:
    await login(user)
    await user.should_see("Bibliothek", retries=30)
    await user.should_see("Bibliothek", retries=30)


async def test_wrong_password(user: User) -> None:
    await login(user, password="definitely wrong")
    await user.should_see("Benutzername oder Passwort ist falsch.", retries=30)
    await user.open("/")
    await user.should_see("Anmelden")


async def test_login_returns_to_requested_page(user: User) -> None:
    await user.open("/account")
    await user.should_see("Anmelden")
    user.find("username").type(ADMIN_USER)
    user.find("password").type(ADMIN_PASSWORD)
    user.find("Anmelden").click()
    await user.should_see("Passwort ändern", retries=30)


async def test_admin_creates_user(user: User) -> None:
    await login(user)
    await user.should_see("Bibliothek", retries=30)
    await user.open("/admin/users")
    user.find("Neuer Benutzer").click()
    user.find("new-username").type("Bob")
    user.find("new-password").type("bob-password-1")
    user.find("Anlegen").click()
    await user.should_see("Benutzer angelegt.")
    await user.should_see("bob")
    assert users.authenticate(get_db(), "bob", "bob-password-1") is not None


async def test_non_admin_cannot_open_user_admin(user: User) -> None:
    await user.open("/login")  # triggers startup (DB + admin bootstrap)
    users.create_user(get_db(), "bob", "bob-password-1")
    await login(user, "bob", "bob-password-1")
    await user.should_see("Bibliothek", retries=30)
    await user.open("/admin/users")
    await user.should_not_see("Neuer Benutzer")
    await user.should_see("Bibliothek", retries=30)


async def test_password_change_elsewhere_ends_session(user: User) -> None:
    await login(user)
    await user.should_see("Bibliothek", retries=30)
    admin = users.list_users(get_db())[0]
    users.set_password(get_db(), admin.id, "brand-new-password")
    await user.open("/")
    await user.should_see("Anmelden")


async def test_logout(user: User) -> None:
    await login(user)
    await user.should_see("Bibliothek", retries=30)
    user.find("logout").click()
    await user.should_see("Anmelden")
    await user.open("/")
    await user.should_see("Anmelden")


async def test_healthz(user: User) -> None:
    response = await user.http_client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_font_is_served(user: User) -> None:
    response = await user.http_client.get("/static/fonts/inter-latin-wght-normal.woff2")
    assert response.status_code == 200


async def test_forgotten_password_with_recovery_code(user: User) -> None:
    await user.open("/login")  # triggers startup (DB + admin bootstrap)
    bob = users.create_user(get_db(), "bob", "bob-password-1")
    await login(user, "bob", "bob-password-1")
    await user.should_see("Bibliothek", retries=30)
    await user.open("/account")
    await user.should_see("Noch kein Code eingerichtet.")
    user.find("recovery-password").type("falsch-falsch")
    user.find("recovery-create").click()
    await user.should_see("Das aktuelle Passwort ist falsch.")
    user.find("recovery-password").clear().type("bob-password-1")
    user.find("recovery-create").click()
    await user.should_see(marker="recovery-code", retries=30)  # two password hashes
    await user.should_see("Ein Code ist eingerichtet.")
    with user:
        code = next(iter(user.find("recovery-code").elements)).text
    users.set_password(get_db(), bob.id, "forgotten-password")  # bob forgot it; sessions end

    await user.open("/login")
    await user.should_see(marker="forgot-password")
    await user.open("/reset")
    user.find("reset-username").type("bob")
    user.find("reset-code").type(code.lower())
    user.find("reset-new").type("fresh-password-1")
    user.find("reset-repeat").type("fresh-password-1")
    user.find("reset-submit").click()
    await user.should_see(marker="recovery-status", retries=30)  # logged in, account page
    assert users.authenticate(get_db(), "bob", "fresh-password-1") is not None
    assert not users.has_recovery_code(get_db(), bob.id)


async def test_admin_reset_link(user: User) -> None:
    await login(user)
    await user.should_see("Bibliothek", retries=30)
    bob = users.create_user(get_db(), "bob", "bob-password-1")
    token = users.create_reset_link(get_db(), bob.id)
    await user.open("/admin/users")
    await user.should_see("bob")
    user.javascript_rules[re.compile(r"location\.origin")] = lambda _: "https://tracks.example.org"
    user.find(marker="reset-link-bob").click()
    await user.should_see(marker="reset-link", retries=30)
    assert users.reset_link_user(get_db(), token) is None  # the dialog made a new one
    with user:
        link = next(iter(user.find("reset-link").elements)).value
    assert link.startswith("https://tracks.example.org/reset?token=")
    users.set_password(get_db(), users.list_users(get_db())[0].id, "admin-pw-elsewhere")  # log out
    await user.open("/reset?token=" + link.rsplit("=", 1)[1])
    await user.should_see("Neues Passwort für bob")
    user.find("reset-new").type("fresh-password-1")
    user.find("reset-repeat").type("fresh-password-1")
    user.find("reset-submit").click()
    await user.should_see("Bibliothek", retries=30)
    assert users.authenticate(get_db(), "bob", "fresh-password-1") is not None
    await user.open("/reset?token=" + link.rsplit("=", 1)[1])
    await user.should_see(marker="reset-invalid")


def test_duration_never_shows_sixty_minutes() -> None:
    from app.ui import format as fmt

    assert fmt.duration(3 * 3600 + 59 * 60 + 50) == "4 h 00 min"
    assert fmt.duration(59 * 60 + 40) == "1 h 00 min"
    assert fmt.duration(125) == "2 min"
