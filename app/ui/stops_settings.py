"""Account card "Einkehr": the words a good place to stop has in its name (planner, OSM)."""

from nicegui import events, ui

from app import prefs
from app.auth.users import User
from app.db import get_db
from app.i18n import tr


def stops_card(user: User) -> None:
    with get_db().connect() as conn:
        words = prefs.stop_words(conn, user.id)
    with ui.card().classes("w-full p-5 gap-3").props("flat bordered"):
        with ui.row().classes("w-full items-center gap-2 no-wrap"):
            ui.icon("restaurant", size="sm", color="primary")
            ui.label(tr("Einkehr")).classes("text-lg font-medium")
        ui.label(
            tr(
                "Orte, deren Name (oder Art) eines dieser Wörter enthält, plant der Routenplaner "
                "bevorzugt als Einkehr ein – Groß-/Kleinschreibung egal, auch Wortteile. Erst wenn "
                "es keine solchen gibt, kommen die übrigen dran (Schalter unter „Route“)."
            )
        ).classes("text-sm pf-muted")

        def change(e: events.ValueChangeEventArguments) -> None:
            with get_db().connect() as conn:
                saved = prefs.set_stop_words(conn, user.id, e.value)
            if saved != e.value:
                chips.value = saved
            ui.notify(tr("Gespeichert – gilt beim nächsten Öffnen des Planers."), type="positive")

        chips = (
            ui.input_chips(tr("Bevorzugte Wörter"), value=words, on_change=change)
            .props("dense outlined clearable")
            .classes("w-full")
            .mark("stop-words")
        )

        def reset() -> None:
            chips.value = list(prefs.STOP_WORDS_DEFAULT)

        ui.button(tr("Vorschlag wiederherstellen"), icon="restart_alt", on_click=reset).props(
            "flat dense no-caps"
        ).mark("stop-words-reset")
