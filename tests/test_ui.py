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
