from urllib.parse import quote

from nicegui import run, ui
from starlette.responses import RedirectResponse

from app.auth import session
from app.auth.provider import LocalAuthProvider
from app.config import get_settings
from app.db import get_db
from app.i18n import tr
from app.ui.theme import apply_colors


@ui.page("/login", title="Anmelden · Pathifier")
def login_page(next: str | None = None, sso: str | None = None) -> RedirectResponse | None:
    target = session.safe_next(next)
    if session.current_user() is not None:
        return RedirectResponse(target, status_code=303)
    settings = get_settings()
    error = session.pop_login_error()
    oidc_url = f"/auth/oidc/login?next={quote(target, safe='')}"
    # SSO only: straight to the provider (unless we just came back from it with an error)
    if settings.auth_mode == "oidc" and not settings.auth_local_login and sso != "0" and not error:
        return RedirectResponse(oidc_url, status_code=303)
    apply_colors()
    provider = LocalAuthProvider(get_db())

    async def submit() -> None:
        if not username.value or not password.value:
            ui.notify(tr("Bitte Benutzername und Passwort eingeben."), type="warning")
            return
        button.props("loading")
        user = await run.io_bound(provider.authenticate, username.value, password.value)
        button.props(remove="loading")
        if user is None:
            password.value = ""
            ui.notify(tr("Benutzername oder Passwort ist falsch."), type="negative")
            return
        session.login(user)
        ui.navigate.to(target)

    with ui.column().classes("absolute-center items-center gap-6 w-full max-w-sm px-4"):
        with ui.row().classes("items-center gap-2"):
            ui.icon("route", size="lg", color="primary")
            ui.label("Pathifier").classes("text-3xl font-semibold")
        ui.label("All your tracks, one map").classes("pf-muted -mt-4")
        with ui.card().classes("w-full p-6 gap-4"):
            if error:
                ui.label(error).classes("text-sm text-negative").mark("login-error")
            if settings.auth_mode == "oidc":
                ui.button(
                    tr("Mit {0} anmelden", settings.oidc_name), icon="login",
                    on_click=lambda: ui.navigate.to(oidc_url),
                ).classes("w-full").mark("oidc-login")  # fmt: skip
            elif settings.auth_mode == "header" and not error:
                ui.label(
                    tr(
                        "Die Anmeldung läuft über {0}. Diese Seite wurde direkt aufgerufen, "
                        "nicht über den Proxy.",
                        settings.oidc_name,
                    )
                ).classes("text-sm pf-muted").mark("header-hint")
            if settings.auth_local_login:
                if settings.auth_mode != "local":
                    ui.separator()
                    ui.label(tr("Lokales Konto")).classes("text-sm pf-muted")
                username = ui.input(tr("Benutzername")).props("autofocus autocomplete=username")
                username.classes("w-full").mark("username")
                password = ui.input(tr("Passwort"), password=True).props(
                    "autocomplete=current-password"
                )
                password.classes("w-full").mark("password").on("keydown.enter", submit)
                button = ui.button(tr("Anmelden"), on_click=submit).classes("w-full")
                if settings.auth_mode != "local":
                    button.props("outline")
                ui.link(tr("Passwort vergessen?"), "/reset").classes(
                    "text-sm self-center pf-muted"
                ).mark("forgot-password")
    return None
