"""Account card "Darstellung": light, dark or the device's setting; dark basemap or not."""

from nicegui import events, ui

from app import prefs
from app.auth.users import User
from app.db import get_db
from app.ui.theme import theme_mode

OPTIONS = {"light": "Hell", "dark": "Dunkel", "auto": "Wie das Gerät"}


def appearance_card(user: User) -> None:
    with get_db().connect() as conn:
        current = prefs.theme(conn, user.id)
        dark_map = prefs.dark_map(conn, user.id)

    with ui.card().classes("w-full p-5 gap-3").props("flat bordered"):
        with ui.row().classes("w-full items-center gap-2 no-wrap"):
            ui.icon("contrast", size="sm", color="primary")
            ui.label("Darstellung").classes("text-lg font-medium")

        def change(e: events.ValueChangeEventArguments) -> None:
            with get_db().transaction() as conn:
                prefs.set_theme(conn, user.id, e.value)
            # this page at once, the others when they are opened next
            dark = getattr(ui.context.client, "pf_dark_mode", None)
            if dark is not None:
                dark.value = theme_mode(e.value)

        ui.toggle(OPTIONS, value=current, on_change=change).props(
            "no-caps unelevated rounded toggle-color=primary"
        ).mark("theme")
        ui.label(
            "„Wie das Gerät“ wechselt mit dem Hell-/Dunkel-Modus von Handy oder Computer."
        ).classes("text-sm pf-muted")

        def change_map(e: events.ValueChangeEventArguments) -> None:
            with get_db().transaction() as conn:
                prefs.set_dark_map(conn, user.id, e.value)
            ui.notify("Gespeichert – gilt beim nächsten Öffnen der Karte.", type="positive")

        ui.checkbox("Im dunklen Modus auch eine dunkle Karte", value=dark_map,
                    on_change=change_map).mark("dark-map")  # fmt: skip
