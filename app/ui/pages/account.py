from nicegui import run, ui
from starlette.requests import Request
from starlette.responses import RedirectResponse

from app.auth import session
from app.auth import users as users_repo
from app.auth.users import User, UserError
from app.db import get_db
from app.i18n import late, tr
from app.integrations.immich_sync import get_immich_service
from app.routing.service import get_routing_service
from app.ui.appearance import appearance_card
from app.ui.garmin_settings import GarminCard
from app.ui.immich_geofix import GeofixCard
from app.ui.immich_settings import ImmichCard
from app.ui.layout import frame
from app.ui.map_settings import map_card
from app.ui.stops_settings import stops_card


def _password_card(user: User) -> None:
    db = get_db()

    async def change_password() -> None:
        if new.value != repeat.value:
            ui.notify(tr("Die neuen Passwörter stimmen nicht überein."), type="negative")
            return
        if not await run.io_bound(users_repo.verify_user_password, db, user.id, current.value):
            ui.notify(tr("Das aktuelle Passwort ist falsch."), type="negative")
            return
        try:
            updated = await run.io_bound(users_repo.set_password, db, user.id, new.value)
        except UserError as e:
            ui.notify(late(e), type="negative")
            return
        session.login(updated)  # keep this session, all others end
        for field in (current, new, repeat):
            field.value = ""
        ui.notify(tr("Passwort geändert. Andere Sitzungen wurden abgemeldet."), type="positive")

    with ui.card().classes("w-full p-5 gap-3").props("flat bordered"):
        ui.label(tr("Passwort ändern")).classes("text-lg font-medium")
        current = ui.input(tr("Aktuelles Passwort"), password=True)
        current.props("autocomplete=current-password").classes("w-full")
        new = ui.input(tr("Neues Passwort"), password=True, password_toggle_button=True)
        new.props("autocomplete=new-password").classes("w-full")
        repeat = ui.input(tr("Neues Passwort wiederholen"), password=True)
        repeat.props("autocomplete=new-password").classes("w-full")
        ui.button(tr("Passwort ändern"), on_click=change_password).classes("self-end")


def _recovery_card(user: User) -> None:
    """A recovery code for a forgotten password (shown once, single use)."""
    db = get_db()
    with ui.card().classes("w-full p-5 gap-3").props("flat bordered"):
        ui.label(tr("Wiederherstellungscode")).classes("text-lg font-medium")
        ui.label(
            tr(
                "Damit setzt du bei der Anmeldung („Passwort vergessen?“) selbst ein neues "
                "Passwort. "
                "Er wird nur einmal angezeigt und gilt einmal – notiere ihn sicher "
                "(Passwort-Manager, "
                "Papier)."
            )
        ).classes("text-sm pf-muted")
        status = ui.label().classes("text-sm").mark("recovery-status")
        shown = ui.column().classes("w-full gap-1")

        def render_status() -> None:
            has = users_repo.has_recovery_code(db, user.id)
            status.text = (
                tr("Ein Code ist eingerichtet.") if has else tr("Noch kein Code eingerichtet.")
            )

        async def create() -> None:
            if not await run.io_bound(users_repo.verify_user_password, db, user.id, pw.value):
                ui.notify(tr("Das aktuelle Passwort ist falsch."), type="negative")
                return
            code = await run.io_bound(users_repo.new_recovery_code, db, user.id)
            pw.value = ""
            shown.clear()
            with shown:
                ui.label(code).classes("text-xl font-mono tracking-wider select-all").mark(
                    "recovery-code"
                )
                ui.label(tr("Ein älterer Code gilt nicht mehr.")).classes("text-xs pf-muted")
            render_status()

        render_status()
        # a hijacked session must not be enough to take over the account
        pw = ui.input(tr("Aktuelles Passwort"), password=True)
        pw.props("autocomplete=current-password").classes("w-full").mark("recovery-password")
        ui.button(tr("Neuen Code erzeugen"), on_click=create).classes("self-end").mark(
            "recovery-create"
        )


def _sso_card() -> None:
    with ui.card().classes("w-full p-5 gap-2").props("flat bordered"):
        ui.label(tr("Anmeldung")).classes("text-lg font-medium")
        ui.label(
            tr(
                "Dieses Konto meldet sich über den zentralen Anmeldedienst an und hat kein eigenes "
                "Passwort."
            )
        ).classes("text-sm pf-muted").mark("sso-account")


@ui.page("/account", title="Konto · Pathifier")
def account_page(request: Request) -> RedirectResponse | None:
    user = session.current_user()
    if user is None:
        return session.login_redirect(request)

    with frame(user, title=tr("Konto")):
        with ui.column().classes("w-full max-w-xl mx-auto gap-4 p-2 sm:p-4"):
            ui.label(tr("Konto")).classes("text-2xl font-semibold")
            if users_repo.has_password(get_db(), user.id):
                _password_card(user)
                _recovery_card(user)
            else:
                _sso_card()
            appearance_card(user)
            map_card(user)
            if get_routing_service().enabled():
                stops_card(user)
            GarminCard(user)
            ImmichCard(user)
            if get_immich_service().status(user.id).connected:
                GeofixCard(user)
    return None
