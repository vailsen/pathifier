"""Forward-auth (Authelia behind Nginx Proxy Manager): the proxy puts the logged-in user into
``Remote-User`` / ``Remote-Groups``. Those headers are only believed on requests that come
directly from a trusted proxy address (``PATHIFIER_TRUSTED_PROXIES``); anyone else could set
them. The identity is handed to ``session.current_user()`` through a context variable.
"""

from contextvars import ContextVar
from ipaddress import ip_address

from starlette.types import ASGIApp, Receive, Scope, Send

from app.auth.sso import Identity
from app.config import Settings, get_settings

forwarded: ContextVar[Identity | None] = ContextVar("pathifier_forwarded", default=None)


def identity_from_scope(scope: Scope, settings: Settings) -> Identity | None:
    client = scope.get("client")
    if not client or not settings.trusted_proxies:
        return None
    try:
        addr = ip_address(client[0])
    except ValueError:
        return None
    if not any(addr in net for net in settings.trusted_proxies):
        return None
    headers = {k.decode("latin-1").lower(): v.decode("utf-8", "replace")
               for k, v in scope.get("headers", [])}  # fmt: skip
    username = headers.get(settings.auth_header_user.lower(), "").strip()
    if not username:
        return None
    raw_groups = headers.get(settings.auth_header_groups.lower(), "")
    groups = tuple(g.strip() for g in raw_groups.split(",") if g.strip())
    return Identity(
        username=username, source="header", groups=groups,
        email=headers.get("remote-email") or None, name=headers.get("remote-name") or None,
    )  # fmt: skip


class ForwardAuthMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or get_settings().auth_mode != "header":
            await self.app(scope, receive, send)
            return
        token = forwarded.set(identity_from_scope(scope, get_settings()))
        try:
            await self.app(scope, receive, send)
        finally:
            forwarded.reset(token)
