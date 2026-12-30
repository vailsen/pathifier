"""Account card "Darstellung": light, dark or the device's setting (the map has its own
choice, see ``map_settings``)."""

from nicegui import events, ui

from app import prefs
from app.auth.users import User
from app.db import get_db
from app.i18n import LANGUAGES, cookie_js, tr
from app.ui.theme import theme_mode

OPTIONS = {"light": "Hell", "dark": "Dunkel", "auto": "Wie das Gerät"}


def appearance_card(user: User) -> None:
    with get_db().connect() as conn:
        current = prefs.theme(conn, user.id)
        language = prefs.language(conn, user.id)

    with ui.card().classes("w-full p-5 gap-3").props("flat bordered"):
        with ui.row().classes("w-full items-center gap-2 no-wrap"):
            ui.icon("contrast", size="sm", color="primary")
            ui.label(tr("Darstellung")).classes("text-lg font-medium")

        def change(e: events.ValueChangeEventArguments) -> None:
            with get_db().transaction() as conn:
                prefs.set_theme(conn, user.id, e.value)
            # this page at once, the others when they are opened next
            dark = getattr(ui.context.client, "pf_dark_mode", None)
            if dark is not None:
                dark.value = theme_mode(e.value)

        def speak(e: events.ValueChangeEventArguments) -> None:
            with get_db().transaction() as conn:
                prefs.set_language(conn, user.id, e.value)
            # the page is written in one language: load it again
            ui.run_javascript(f"{cookie_js(e.value)}; window.location.reload()")

        ui.toggle({k: tr(v) for k, v in OPTIONS.items()}, value=current, on_change=change).props(
            "no-caps unelevated rounded toggle-color=primary"
        ).mark("theme")
        ui.label(
            tr("„Wie das Gerät“ wechselt mit dem Hell-/Dunkel-Modus von Handy oder Computer.")
        ).classes("text-sm pf-muted")
        with ui.row().classes("w-full items-center gap-3 mt-2"):
            ui.label(tr("Sprache")).classes("text-sm font-medium")
            ui.select(
                {"auto": tr("Wie der Browser"), **LANGUAGES}, value=language, on_change=speak
            ).props("dense outlined options-dense").classes("w-48").mark("language")
        ui.label(tr("Die Farben der Karte stellst du unten unter „Karte“ eigens ein.")).classes(
            "text-sm pf-muted"
        )
