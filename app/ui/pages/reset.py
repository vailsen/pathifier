"""Forgotten password: with the recovery code (self-service) or a link from an admin."""

from nicegui import run, ui
from starlette.responses import RedirectResponse

from app.auth import session
from app.auth import users as users_repo
from app.auth.users import UserError
from app.config import get_settings
from app.db import get_db
from app.i18n import late, tr
from app.ui.theme import apply_colors


@ui.page("/reset", title="Passwort zurücksetzen · Pathifier")
def reset_page(token: str | None = None) -> RedirectResponse | None:
    if not get_settings().auth_local_login:
        return RedirectResponse("/login", status_code=303)
    apply_colors()
    db = get_db()
    link_user = users_repo.reset_link_user(db, token) if token else None

    async def submit() -> None:
        if new.value != repeat.value:
            ui.notify(tr("Die Passwörter stimmen nicht überein."), type="negative")
            return
        button.props("loading")
        try:
            if token:
                user = await run.io_bound(users_repo.reset_with_link, db, token, new.value)
            else:
                user = await run.io_bound(
                    users_repo.reset_with_recovery_code, db, username.value or "",
                    code.value or "", new.value,
                )  # fmt: skip
        except UserError as e:
            ui.notify(late(e), type="negative")
            return
        finally:
            button.props(remove="loading")
        if user is None:
            ui.notify(
                tr("Der Link ist nicht mehr gültig.") if token
                else tr("Benutzername oder Wiederherstellungscode stimmt nicht."),
                type="negative",
            )  # fmt: skip
            return
        session.login(user)
        note = "" if token else tr(" Lege unter „Konto“ einen neuen Wiederherstellungscode an.")
        ui.notify(tr("Passwort geändert.") + note, type="positive", timeout=8000)
        ui.navigate.to("/account" if not token else "/")

    with ui.column().classes("absolute-center items-center gap-6 w-full max-w-sm px-4"):
        with ui.row().classes("items-center gap-2"):
            ui.icon("route", size="lg", color="primary")
            ui.label("Pathifier").classes("text-3xl font-semibold")
        with ui.card().classes("w-full p-6 gap-4"):
            ui.label(tr("Passwort zurücksetzen")).classes("text-lg font-medium")
            if token and link_user is None:
                ui.label(
                    tr(
                        "Dieser Link ist abgelaufen oder wurde schon benutzt. Bitte den Admin um "
                        "einen neuen."
                    )
                ).classes("text-sm text-negative").mark("reset-invalid")
                ui.link(tr("Zur Anmeldung"), "/login").classes("text-sm")
                return None
            if link_user is not None:
                ui.label(tr("Neues Passwort für {0}", link_user.username)).classes(
                    "text-sm pf-muted"
                )
            else:
                ui.label(
                    tr(
                        "Mit dem Wiederherstellungscode, den du unter „Konto“ angelegt hast. Kein "
                        "Code? Der Admin kann dir einen Link zum Zurücksetzen geben."
                    )
                ).classes("text-sm pf-muted")
                username = ui.input(tr("Benutzername")).props("autocomplete=username")
                username.classes("w-full").mark("reset-username")
                code = ui.input(tr("Wiederherstellungscode"), placeholder="XXXXX-XXXXX-XXXXX-XXXXX")
                code.props("autocomplete=off autocapitalize=characters").classes("w-full")
                code.mark("reset-code")
            new = ui.input(tr("Neues Passwort"), password=True, password_toggle_button=True)
            new.props("autocomplete=new-password").classes("w-full").mark("reset-new")
            repeat = ui.input(tr("Neues Passwort wiederholen"), password=True)
            repeat.props("autocomplete=new-password").classes("w-full").mark("reset-repeat")
            repeat.on("keydown.enter", submit)
            button = ui.button(tr("Passwort setzen"), on_click=submit).classes("w-full")
            button.mark("reset-submit")
            ui.link(tr("Zurück zur Anmeldung"), "/login").classes("text-sm self-center")
    return None
