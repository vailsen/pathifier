"""Garmin card on the account page: connect (e-mail, password, MFA code) or disconnect.

The Garmin panel in the sidebar only shows the activities; the connection is a setting."""

from nicegui import ui

from app.auth.users import User
from app.i18n import late, tr
from app.integrations.garmin import GarminError
from app.integrations.garmin_sync import get_garmin_service
from app.ui import format as fmt


class GarminCard:
    def __init__(self, user: User) -> None:
        self.user = user
        self.garmin = get_garmin_service()
        self.busy = False  # a login in progress: status changes must not wipe the form
        with ui.card().classes("w-full p-5 gap-3").props("flat bordered").mark("garmin-card"):
            with ui.row().classes("w-full items-center gap-2 no-wrap"):
                ui.icon("watch", size="sm", color="primary")
                ui.label("Garmin Connect").classes("text-lg font-medium")
            ui.label(
                tr(
                    "Deine Aktivitäten werden regelmäßig geladen und erscheinen in der "
                    "Seitenleiste "
                    "unter „Garmin“. Gespeichert sind nur die Zugangs-Tokens (verschlüsselt), nie "
                    "das Passwort."
                )
            ).classes("text-sm pf-muted")
            self.body = ui.column().classes("w-full gap-3")
        self.garmin.changed.subscribe(self._on_change)
        self.render()

    def _on_change(self, user_id: int) -> None:
        if user_id == self.user.id and not self.busy:
            self.render()

    def render(self) -> None:
        self.body.clear()
        if self.garmin.status(self.user.id).connected:
            self._connected_view()
        else:
            self._login_view()

    def _connected_view(self) -> None:
        s = self.garmin.status(self.user.id)
        with self.body:
            ui.label(tr("Verbunden als {0}.", s.account or tr("unbekannt"))).classes("text-sm")
            if s.last_sync_at:
                ui.label(tr("Zuletzt synchronisiert: {0}", fmt.stamp(s.last_sync_at))
                         + (f" · {late(s.message)}" if s.message else "")).classes(
                    "text-xs pf-muted")  # fmt: skip
            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(tr("Trennen"), on_click=self._disconnect).props(
                    "flat color=negative"
                ).mark("garmin-disconnect")
                ui.button(tr("Jetzt synchronisieren"), icon="sync",
                          on_click=self._sync).props("flat")  # fmt: skip

    def _sync(self) -> None:
        self.garmin.request_sync(self.user.id)  # in the background; the status line follows
        ui.notify(tr("Synchronisation läuft …"))

    def _disconnect(self) -> None:
        self.garmin.disconnect(self.user.id)
        ui.notify(tr("Garmin-Verbindung getrennt. Bereits geladene Aktivitäten bleiben."))
        self.render()

    def _connected(self) -> None:
        self.busy = False
        ui.notify(tr("Mit Garmin verbunden – Synchronisation läuft."), type="positive")
        self.render()

    def _login_view(self) -> None:
        with self.body:
            ui.label(tr("Nicht verbunden.")).classes("text-sm")
            email = ui.input(tr("E-Mail")).props("autocomplete=username").classes("w-full")
            email.mark("garmin-email")
            password = ui.input(tr("Passwort"), password=True).props(
                "autocomplete=current-password"
            )
            password.classes("w-full").mark("garmin-password")
            error = ui.label().classes("text-sm text-negative")

            async def submit() -> None:
                error.text = ""
                self.busy = True
                button.props("loading")
                try:
                    needs_mfa = await self.garmin.start_login(
                        self.user.id, email.value or "", password.value or ""
                    )
                except GarminError as e:
                    self.busy = False
                    error.text = str(e)
                    return
                finally:
                    button.props(remove="loading")
                    password.value = ""
                if needs_mfa:
                    self.body.clear()
                    self._mfa_view()
                else:
                    self._connected()

            password.on("keydown.enter", submit)
            with ui.row().classes("w-full justify-end"):
                button = ui.button(tr("Verbinden"), icon="link", on_click=submit).mark(
                    "garmin-login"
                )

    def _mfa_view(self) -> None:
        with self.body:
            ui.label(tr("Garmin hat einen Bestätigungscode geschickt (E-Mail oder App).")).classes(
                "text-sm"
            )
            code = ui.input("Code").props("autofocus inputmode=numeric autocomplete=one-time-code")
            code.classes("w-full").mark("garmin-mfa")
            error = ui.label().classes("text-sm text-negative")

            async def submit() -> None:
                error.text = ""
                button.props("loading")
                try:
                    await self.garmin.finish_mfa(self.user.id, code.value or "")
                except GarminError as e:
                    error.text = str(e)
                    return
                finally:
                    button.props(remove="loading")
                self._connected()

            def cancel() -> None:
                self.busy = False
                self.render()

            code.on("keydown.enter", submit)
            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(tr("Abbrechen"), on_click=cancel).props("flat")
                button = ui.button(tr("Bestätigen"), on_click=submit).mark("garmin-mfa-ok")
