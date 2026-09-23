from nicegui import run, ui
from starlette.responses import RedirectResponse

from app.auth import session
from app.auth.provider import LocalAuthProvider
from app.db import get_db
from app.ui.theme import apply_colors


@ui.page("/login", title="Anmelden · Pathifier")
def login_page(next: str | None = None) -> RedirectResponse | None:
    target = session.safe_next(next)
    if session.current_user() is not None:
        return RedirectResponse(target, status_code=303)
    apply_colors()
    provider = LocalAuthProvider(get_db())

    async def submit() -> None:
        if not username.value or not password.value:
            ui.notify("Bitte Benutzername und Passwort eingeben.", type="warning")
            return
        button.props("loading")
        user = await run.io_bound(provider.authenticate, username.value, password.value)
        button.props(remove="loading")
        if user is None:
            password.value = ""
            ui.notify("Benutzername oder Passwort ist falsch.", type="negative")
            return
        session.login(user)
        ui.navigate.to(target)

    with ui.column().classes("absolute-center items-center gap-6 w-full max-w-sm px-4"):
        with ui.row().classes("items-center gap-2"):
            ui.icon("route", size="lg", color="primary")
            ui.label("Pathifier").classes("text-3xl font-semibold")
        ui.label("All your tracks, one map").classes("pf-muted -mt-4")
        with ui.card().classes("w-full p-6 gap-4"):
            username = ui.input("Benutzername").props("autofocus autocomplete=username")
            username.classes("w-full").mark("username")
            password = ui.input("Passwort", password=True).props("autocomplete=current-password")
            password.classes("w-full").mark("password").on("keydown.enter", submit)
            button = ui.button("Anmelden", on_click=submit).classes("w-full")
    return None
