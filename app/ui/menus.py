"""Menu entries with an icon in front: every dropdown menu looks the same."""

from collections.abc import Callable

from nicegui import ui


def icon_item(label: str, icon: str, on_click: Callable, *, negative: bool = False) -> ui.menu_item:
    """A ``ui.menu_item`` with a leading icon; ``negative`` for destructive actions (red)."""
    with ui.menu_item(on_click=on_click).classes("pf-menu-item") as item:
        with ui.row().classes("items-center no-wrap gap-3"):
            ui.icon(icon, size="18px").classes("text-negative" if negative else "pf-muted")
            ui.label(label).classes("text-negative" if negative else "")
    return item
