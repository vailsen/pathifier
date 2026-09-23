from nicegui import run, ui
from starlette.requests import Request
from starlette.responses import RedirectResponse

from app.auth import session
from app.auth import users as users_repo
from app.auth.users import UserError
from app.db import get_db
from app.ui.immich_settings import ImmichCard
from app.ui.layout import frame
from app.ui.map_settings import map_card


@ui.page("/account", title="Konto · Pathifier")
def account_page(request: Request) -> RedirectResponse | None:
    user = session.current_user()
    if user is None:
        return session.login_redirect(request)
    db = get_db()

    async def change_password() -> None:
        if new.value != repeat.value:
            ui.notify("Die neuen Passwörter stimmen nicht überein.", type="negative")
            return
        if not await run.io_bound(users_repo.verify_user_password, db, user.id, current.value):
            ui.notify("Das aktuelle Passwort ist falsch.", type="negative")
            return
        try:
            updated = await run.io_bound(users_repo.set_password, db, user.id, new.value)
        except UserError as e:
            ui.notify(str(e), type="negative")
            return
        session.login(updated)  # keep this session, all others end
        for field in (current, new, repeat):
            field.value = ""
        ui.notify("Passwort geändert. Andere Sitzungen wurden abgemeldet.", type="positive")

    with frame(user, title="Konto"):
        with ui.column().classes("w-full max-w-xl mx-auto gap-4 p-2 sm:p-4"):
            ui.label("Konto").classes("text-2xl font-semibold")
            with ui.card().classes("w-full p-5 gap-3").props("flat bordered"):
                ui.label("Passwort ändern").classes("text-lg font-medium")
                current = ui.input("Aktuelles Passwort", password=True)
                current.props("autocomplete=current-password").classes("w-full")
                new = ui.input("Neues Passwort", password=True, password_toggle_button=True)
                new.props("autocomplete=new-password").classes("w-full")
                repeat = ui.input("Neues Passwort wiederholen", password=True)
                repeat.props("autocomplete=new-password").classes("w-full")
                ui.button("Passwort ändern", on_click=change_password).classes("self-end")
            map_card(user)
            ImmichCard(user)
    return None
