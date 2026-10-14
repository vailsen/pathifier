"""Immich card on the account page: address + API key, connection test, index status."""

from nicegui import ui

from app.auth.users import User
from app.config import get_settings
from app.integrations.immich import ImmichError
from app.integrations.immich_sync import get_immich_service
from app.ui import format as fmt

PERMISSIONS = "user.read, asset.read, asset.view, asset.download"


def _count(n: int) -> str:
    return f"{n:,}".replace(",", ".")


class ImmichCard:
    def __init__(self, user: User) -> None:
        self.user = user
        self.service = get_immich_service()
        self.editing = False
        with ui.card().classes("w-full p-5 gap-3").props("flat bordered"):
            with ui.row().classes("w-full items-center gap-2 no-wrap"):
                ui.icon("photo_library", size="sm", color="primary")
                ui.label("Immich").classes("text-lg font-medium")
            ui.label(
                "Fotos aus deiner Immich-Bibliothek erscheinen in der Galerie jeder Tour und "
                "auf Wunsch als Kartenlayer. Der API-Schlüssel wird verschlüsselt gespeichert "
                "und verlässt den Server nie."
            ).classes("text-sm pf-muted")
            self.body = ui.column().classes("w-full gap-3")
            self.dialog_host = ui.element("div")
        self.service.changed.subscribe(self._on_change)
        self.render()

    def _on_change(self, user_id: int) -> None:
        if user_id == self.user.id and not self.editing:
            self.render()

    def render(self) -> None:
        s = self.service.status(self.user.id)
        self.body.clear()
        with self.body:
            if s.connected and not self.editing:
                self._connected(s)
            else:
                self._form(s.url)

    def _connected(self, s) -> None:
        with ui.column().classes("gap-0"):
            ui.label(f"Verbunden als {s.account}").classes("text-sm font-medium")
            ui.label(s.url).classes("text-xs pf-muted")
            if s.link_url and s.link_url != s.url:
                ui.label(f"Links öffnen {s.link_url}").classes("text-xs pf-muted").mark(
                    "immich-link-url"
                )
        if s.state == "running":
            with ui.row().classes("items-center gap-2"):
                ui.spinner(size="sm")
                ui.label(s.message or "Abgleich läuft …").classes("text-sm")
        elif s.state in ("error", "auth_error"):
            ui.label(f"⚠ {s.message}").classes("text-sm text-negative").mark("immich-status")
        else:
            last = fmt.stamp(s.last_sync_at, "–")
            ui.label(
                f"{_count(s.photos)} Fotos und Videos, davon {_count(s.located)} mit Ort · "
                f"zuletzt abgeglichen {last}"
            ).classes("text-sm").mark("immich-status")
            # videos without a location (most cameras) appear only in the tours' galleries
            ui.label(
                f"Davon {_count(s.videos)} Videos, {_count(s.videos_located)} mit Ort (nur "
                "Fotos und Videos mit Ort erscheinen auf der Karte, in den Tour-Galerien alle)."
            ).classes("text-xs pf-muted").mark("immich-videos")
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Link-Adresse", on_click=lambda: self._edit_link(s)).props(
                "flat no-caps"
            ).mark("immich-link-edit")
            ui.button("Schlüssel ändern", on_click=self._edit).props("flat no-caps")
            ui.button("Trennen", on_click=self._confirm_disconnect).props(
                "flat no-caps color=negative"
            ).mark("immich-disconnect")
            ui.button("Jetzt abgleichen", icon="sync", on_click=self._sync).props(
                "flat no-caps"
            ).mark("immich-sync")

    def _form(self, url: str | None) -> None:
        address = (
            ui.input(
                "Adresse des Immich-Servers",
                value=url or get_settings().immich_url or "",
                placeholder="https://fotos.example.org",
            )
            .classes("w-full")
            .mark("immich-url")
        )
        address.props("autocomplete=url")
        key = ui.input("API-Schlüssel", password=True, password_toggle_button=True)
        key.classes("w-full").props("autocomplete=off").mark("immich-key")
        ui.markdown(
            "In Immich unter *Kontoeinstellungen → API-Schlüssel* anlegen. "
            f"Benötigte Rechte: `{PERMISSIONS}` – zum Korrigieren von Fotoorten zusätzlich "
            "`asset.update`."
        ).classes("text-xs pf-muted")
        result = ui.label().classes("text-sm").mark("immich-result")

        async def test() -> None:
            try:
                _, account = await self.service.test(address.value, key.value)
            except ImmichError as e:
                result.text = f"⚠ {e}"
                result.classes(replace="text-sm text-negative")
                return
            result.text = f"✓ Verbindung klappt: {account}"
            result.classes(replace="text-sm text-positive")

        async def connect() -> None:
            was_editing, self.editing = self.editing, True  # no re-render under this handler
            try:
                account = await self.service.connect(self.user.id, address.value, key.value)
            except ImmichError as e:
                self.editing = was_editing
                result.text = f"⚠ {e}"
                result.classes(replace="text-sm text-negative")
                return
            self.editing = False
            ui.notify(f"Mit Immich verbunden ({account}) – Fotos werden abgeglichen.",
                      type="positive")  # fmt: skip
            self.render()

        with ui.row().classes("w-full justify-end gap-2"):
            if self.editing:
                ui.button("Abbrechen", on_click=self._cancel).props("flat no-caps")
            ui.button("Verbindung testen", on_click=test).props("flat no-caps").mark("immich-test")
            ui.button("Verbinden", icon="link", on_click=connect).mark("immich-connect")

    def _edit(self) -> None:
        self.editing = True
        self.render()

    def _cancel(self) -> None:
        self.editing = False
        self.render()

    async def _sync(self) -> None:
        self.service.request_sync(self.user.id, full=True)  # also drops photos deleted in Immich
        ui.notify("Abgleich gestartet.")

    def _edit_link(self, s) -> None:
        """Address the browser opens for "In Immich öffnen" - e.g. the public reverse-proxy
        address, while the server keeps using the (LAN) address above."""
        with self.dialog_host, ui.dialog() as dialog, ui.card().classes("w-[28rem] max-w-full"):
            ui.label("Adresse für Links").classes("text-lg font-medium")
            ui.label(
                "Unter dieser Adresse öffnet „In Immich öffnen“ ein Foto im Browser, z. B. die "
                "öffentliche Adresse hinter dem Reverse-Proxy. Pathifier selbst spricht weiter "
                "mit der Server-Adresse. Leer = Standard."
            ).classes("text-sm pf-muted")
            field = (
                ui.input(
                    "Adresse für Links",
                    value=s.public_url or "",
                    placeholder=s.link_url or "https://fotos.example.org",
                )
                .classes("w-full")
                .props("autocomplete=url")
                .mark("immich-link-url-input")
            )
            error = ui.label().classes("text-sm text-negative")
            with ui.row().classes("w-full justify-end"):
                ui.button("Abbrechen", on_click=dialog.close).props("flat no-caps")

                def save() -> None:
                    try:
                        self.service.set_public_url(self.user.id, field.value or "")
                    except ImmichError as e:
                        error.text = f"⚠ {e}"
                        return
                    dialog.close()

                ui.button("Speichern", on_click=save).props("no-caps").mark("immich-link-save")
        dialog.on("hide", dialog.delete)
        dialog.open()

    def _confirm_disconnect(self) -> None:
        with self.dialog_host, ui.dialog() as dialog, ui.card():
            ui.label("Verbindung zu Immich trennen? Der lokale Foto-Index wird gelöscht, "
                     "in Immich bleibt alles unverändert.")  # fmt: skip
            with ui.row().classes("w-full justify-end"):
                ui.button("Abbrechen", on_click=dialog.close).props("flat")

                def ok() -> None:
                    dialog.close()
                    self.service.disconnect(self.user.id)
                    ui.notify("Immich getrennt.")

                ui.button("Trennen", on_click=ok).props("color=negative").mark(
                    "immich-disconnect-ok"
                )
        dialog.on("hide", dialog.delete)
        dialog.open()
