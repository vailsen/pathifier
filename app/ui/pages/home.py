from nicegui import ui
from starlette.requests import Request
from starlette.responses import RedirectResponse

from app.auth import session
from app.ui.layout import frame

_FILTERS = [
    ("date_range", "Zeitraum"),
    ("category", "Typ"),
    ("straighten", "Länge"),
    ("schedule", "Dauer"),
    ("search", "Titel"),
]


def _filter_chips() -> None:
    for icon, label in _FILTERS:
        ui.chip(label, icon=icon).props("outline disable").classes("bg-white")


@ui.page("/", title="Pathifier")
def home_page(request: Request) -> RedirectResponse | None:
    user = session.current_user()
    if user is None:
        return session.login_redirect(request)

    ui.query(".q-page").classes("flex")
    ui.query(".nicegui-content").classes("p-0 flex-1 relative")
    with frame(user, nav=True):
        # map area; MapLibre replaces the placeholder in Phase 1
        with ui.element("div").classes("pf-map-placeholder absolute inset-0 flex-center"):
            with ui.column().classes("items-center gap-1 absolute-center text-center"):
                ui.icon("map", size="xl").classes("pf-muted")
                ui.label("Die Karte folgt in Phase 1.").classes("pf-muted")

        # desktop: floating filter bar over the map
        with ui.row().classes("gt-sm absolute top-3 left-3 right-3 gap-2"):
            _filter_chips()

        # mobile: filters in a bottom sheet
        with ui.dialog().props("position=bottom") as sheet, ui.card().classes("w-full p-4 gap-3"):
            ui.label("Filter").classes("pf-section-title")
            with ui.row().classes("gap-2"):
                _filter_chips()
            ui.label("Live-Filter folgen in Phase 1.").classes("text-sm pf-muted")
        ui.button("Filter", icon="tune", on_click=sheet.open).classes(
            "lt-md absolute bottom-5 right-4 shadow-2"
        ).props("rounded")
    return None
