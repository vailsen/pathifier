"""HTTP routes of the OpenID Connect login (redirect to the provider and back)."""

import logging
from urllib.parse import quote

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from nicegui import run

from app.auth import oidc, session, sso
from app.config import get_settings
from app.db import get_db
from app.i18n import tr

log = logging.getLogger(__name__)


def register(app: FastAPI) -> None:
    @app.get("/auth/oidc/login", include_in_schema=False)
    async def oidc_login(next: str | None = None) -> RedirectResponse:
        settings = get_settings()
        target = session.safe_next(next)
        if settings.auth_mode != "oidc":
            return RedirectResponse("/login", status_code=303)
        try:
            url = await oidc.start(settings, target)
        except sso.SSOError as e:
            session.flash_login_error(str(e))
            return RedirectResponse(f"/login?next={quote(target, safe='')}&sso=0", status_code=303)
        return RedirectResponse(url, status_code=303)

    @app.get("/auth/oidc/callback", include_in_schema=False)
    async def oidc_callback(
        code: str | None = None, state: str | None = None, error: str | None = None
    ) -> RedirectResponse:
        settings = get_settings()
        if settings.auth_mode != "oidc":
            return RedirectResponse("/login", status_code=303)
        try:
            if error:
                raise sso.SSOError(tr("Der Anmeldedienst hat die Anmeldung abgebrochen."))
            ident, target = await oidc.finish(settings, code, state)
            user = await run.io_bound(sso.resolve, get_db(), settings, ident)
        except sso.SSOError as e:
            log.warning("OIDC-Anmeldung abgelehnt: %s", e)
            session.flash_login_error(str(e))
            return RedirectResponse("/login?sso=0", status_code=303)
        session.login(user, via="oidc")
        return RedirectResponse(session.safe_next(target), status_code=303)
