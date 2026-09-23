"""Browser sessions on top of NiceGUI's signed per-browser storage (``app.storage.user``)."""

from urllib.parse import quote

from nicegui import app
from starlette.requests import Request
from starlette.responses import RedirectResponse

from app.auth.users import User, get_user
from app.db import get_db

_SESSION_KEY = "auth"


def login(user: User) -> None:
    app.storage.user[_SESSION_KEY] = {"user_id": user.id, "session_version": user.session_version}


def logout() -> None:
    app.storage.user.pop(_SESSION_KEY, None)


def current_user() -> User | None:
    """The logged-in user, re-validated against the DB on every call."""
    data = app.storage.user.get(_SESSION_KEY)
    if not isinstance(data, dict):
        return None
    user = get_user(get_db(), data.get("user_id", -1))
    if user is None or not user.is_active or user.session_version != data.get("session_version"):
        logout()
        return None
    return user


def safe_next(target: str | None) -> str:
    """Only allow local absolute paths as post-login targets (no open redirect)."""
    if not target or not target.startswith("/") or target.startswith("//") or "\\" in target:
        return "/"
    return target


def login_redirect(request: Request) -> RedirectResponse:
    target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    return RedirectResponse(f"/login?next={quote(target, safe='')}", status_code=303)
