"""Browser sessions on top of NiceGUI's signed per-browser storage (``app.storage.user``).

With forward-auth (``PATHIFIER_AUTH_MODE=header``) every HTTP request from the proxy carries
the user; the session follows it (new user in the header -> new session). Websocket events
carry no headers and use the session that the last page load established.
"""

import logging
from contextvars import ContextVar
from urllib.parse import quote

from nicegui import app
from starlette.requests import Request
from starlette.responses import RedirectResponse

from app import i18n
from app.auth import sso
from app.auth.forward import forwarded
from app.auth.users import User, get_user
from app.config import get_settings
from app.db import get_db

log = logging.getLogger(__name__)

_SESSION_KEY = "auth"
_FLASH_KEY = "login_error"
# why the forward-auth identity was refused (shown on the login page of the same request)
sso_error: ContextVar[str | None] = ContextVar("pathifier_sso_error", default=None)


def login(user: User, via: str = "local") -> None:
    app.storage.user[_SESSION_KEY] = {
        "user_id": user.id, "session_version": user.session_version, "via": via,
    }  # fmt: skip


def logout() -> None:
    app.storage.user.pop(_SESSION_KEY, None)


def login_via() -> str | None:
    """How the current session logged in: local | header | oidc."""
    data = app.storage.user.get(_SESSION_KEY)
    return data.get("via", "local") if isinstance(data, dict) else None


def _session_user() -> User | None:
    data = app.storage.user.get(_SESSION_KEY)
    if not isinstance(data, dict):
        return None
    user = get_user(get_db(), data.get("user_id", -1))
    if user is None or not user.is_active or user.session_version != data.get("session_version"):
        logout()
        return None
    return user


def current_user() -> User | None:
    """The logged-in user, re-validated against the DB on every call. On a page this also
    settles its language (every page asks for the user before it writes anything)."""
    user = _resolve_user()
    client = i18n.page_client()
    if client is not None and not hasattr(client, "pf_lang"):
        if user is None:
            i18n.activate()
        else:
            from app import prefs  # prefs needs the library, which needs auth

            with get_db().connect() as conn:
                choice = prefs.language(conn, user.id)
            i18n.activate(choice)
            i18n.remember(choice)
    return user


def _resolve_user() -> User | None:
    ident = forwarded.get()
    user = _session_user()
    if ident is None:
        return user
    # forward-auth request: the header decides; the DB is only touched on a change of user
    if user is not None and login_via() == "header" and user.username == ident.username.lower():
        return user
    try:
        user = sso.resolve(get_db(), get_settings(), ident)
    except sso.SSOError as e:
        log.warning("Anmeldung per Header abgelehnt: %s", e)
        sso_error.set(str(e))
        logout()
        return None
    login(user, via="header")
    return user


def flash_login_error(message: str) -> None:
    app.storage.user[_FLASH_KEY] = message


def pop_login_error() -> str | None:
    return app.storage.user.pop(_FLASH_KEY, None) or sso_error.get()


def safe_next(target: str | None) -> str:
    """Only allow local absolute paths as post-login targets (no open redirect)."""
    if not target or not target.startswith("/") or target.startswith("//") or "\\" in target:
        return "/"
    return target


def login_redirect(request: Request) -> RedirectResponse:
    target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    return RedirectResponse(f"/login?next={quote(target, safe='')}", status_code=303)
