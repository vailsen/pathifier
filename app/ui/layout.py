"""Page frame: header with user menu, optional collapsible navigation drawer.

On narrow viewports Quasar turns the drawer into an overlay automatically.
"""

from collections.abc import Iterator
from contextlib import contextmanager

from nicegui import ui

from app.auth import session
from app.auth.users import User
from app.ui.theme import apply_colors

_LATER_SECTIONS = [
    ("watch", "Garmin", "Garmin-Sync folgt in Phase 3."),
    ("filter_alt", "Smart Folders", "Gespeicherte Filter folgen in Phase 2."),
]


def _logout() -> None:
    session.logout()
    ui.navigate.to("/login")


def _user_menu(user: User) -> None:
    with ui.button(icon="account_circle").props("flat round").classes("text-grey-8"):
        with ui.menu().props("anchor='bottom right' self='top right'"):
            ui.item(user.username).props("dense").classes("text-weight-medium pf-muted")
            ui.separator()
            ui.menu_item("Konto", lambda: ui.navigate.to("/account"))
            if user.is_admin:
                ui.menu_item("Benutzerverwaltung", lambda: ui.navigate.to("/admin/users"))
            ui.separator()
            ui.menu_item("Abmelden", _logout).mark("logout")


def _nav_drawer() -> tuple[ui.left_drawer, ui.column]:
    """Drawer with a slot for the library panel on top and the later sections below."""
    with ui.left_drawer(value=None).props("bordered width=320").classes("p-3 gap-5") as drawer:
        slot = ui.column().classes("w-full gap-2")
        for icon, title, hint in _LATER_SECTIONS:
            with ui.column().classes("gap-1 w-full"):
                with ui.row().classes("items-center gap-2"):
                    ui.icon(icon, size="xs").classes("pf-muted")
                    ui.label(title).classes("pf-section-title")
                ui.label(hint).classes("text-sm pf-muted")
    return drawer, slot


@contextmanager
def frame(user: User, *, title: str | None = None, nav: bool = False) -> Iterator[ui.column | None]:
    """Standard page chrome. ``nav=True`` adds the collapsible navigation drawer and yields
    the slot at its top (for the library tree)."""
    apply_colors()
    drawer, slot = _nav_drawer() if nav else (None, None)
    with ui.header().classes("pf-header items-center gap-1 px-2 py-1"):
        if drawer is not None:
            ui.button(icon="menu", on_click=drawer.toggle).props("flat round").classes(
                "text-grey-8"
            ).tooltip("Navigation")
        with ui.link(target="/").classes("no-underline flex items-center gap-2 px-2"):
            ui.icon("route", size="sm", color="primary")
            ui.label("Pathifier").classes("text-lg font-semibold").style("color: var(--pf-text)")
        if title:
            ui.label("·").classes("pf-muted")
            ui.label(title).classes("text-base pf-muted truncate")
        ui.space()
        _user_menu(user)
    yield slot
