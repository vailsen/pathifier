"""The navigation drawer of the statistics page: switch between the tabs, the Garmin sync
(status, "sync now") and how far the health history has been fetched."""

from datetime import date, datetime

from nicegui import ui

from app.auth.users import User
from app.config import local_tz
from app.db import get_db
from app.i18n import tr
from app.integrations import garmin_wellness as gw
from app.integrations.garmin_sync import get_garmin_service
from app.ui.garmin_panel import status_text

# the health history per widget, in the order of the widgets
_HISTORY = (
    ("Ruhepuls", "rhr"), ("Gewicht", "weight"), ("VO2max", "vo2max"),
    ("Schlaf-Score", "sleep"), ("Blutdruck", "bp_sys"), ("Schritte", "steps"),
)  # fmt: skip


def history_text(pending: dict[str, str]) -> str:
    """Which health values are still being fetched (older ones follow sync by sync)."""
    waiting = [
        tr("{0} ab {1}", tr(name), date.fromisoformat(pending[m]).strftime(tr("%d.%m.%Y")))
        for name, m in _HISTORY
        if m in pending
    ]
    if not waiting:
        return tr("Gesundheitsverlauf vollständig geladen.")
    return tr("Noch im Aufbau (jeder Sync lädt ältere Werte nach): ") + ", ".join(waiting) + "."


class StatsSidebar:
    def __init__(self, user: User, tabs: ui.tabs | None, slot: ui.element) -> None:
        self.user = user
        self.tabs = tabs
        self.drawer = slot.parent_slot.parent if slot.parent_slot else None
        self.garmin = get_garmin_service()

        ui.label(tr("Statistik")).classes("pf-section-title")
        with ui.list().props("dense").classes("w-full"):
            self._item("map", tr("Karte"), lambda: ui.navigate.to("/"), "side-map")
            self._item("route", tr("Touren"), lambda: self._tab("tours"), "side-tours")
            if tabs is not None:
                self._item("favorite", tr("Gesundheit"), lambda: self._tab("health"), "side-health")

        self.box = ui.column().classes("w-full gap-1")
        self.garmin.changed.subscribe(self._on_status)
        self._render()

    def _item(self, icon: str, label: str, action, mark: str) -> None:
        with ui.item(on_click=action).props("clickable").classes("rounded-borders").mark(mark):
            with ui.item_section().props("avatar"):
                ui.icon(icon, size="sm").classes("text-grey-8")
            with ui.item_section():
                ui.label(label)

    def _tab(self, value: str) -> None:
        if self.tabs is not None:
            self.tabs.set_value(value)
        else:
            ui.navigate.to("/stats")
        if self.drawer is not None:  # phones/tablets: the drawer covers the page - close it
            ui.run_javascript(
                f"if (window.innerWidth < 1024) runMethod({self.drawer.id}, 'hide', [])"
            )

    def _on_status(self, user_id: int) -> None:
        if user_id == self.user.id:
            self._render()

    def _render(self) -> None:
        s = self.garmin.status(self.user.id)
        with get_db().connect() as conn:
            health = gw.available(conn, self.user.id)
            pending = gw.pending(conn, self.user.id, datetime.now(local_tz()).date())
        self.box.clear()
        if not s.connected and not health:
            return
        with self.box:
            with ui.row().classes("w-full items-center no-wrap gap-0 q-mt-md"):
                ui.icon("watch", size="xs").classes("pf-muted")
                ui.label("Garmin").classes("pf-section-title ml-2")
                ui.space()
                if s.connected:
                    ui.button(icon="sync", on_click=self._sync).props(
                        "flat round dense size=sm"
                    ).classes("text-grey-8").tooltip(tr("Jetzt synchronisieren")).mark("side-sync")
            error = s.state in ("error", "auth_error")
            ui.label(status_text(s)).classes(
                "text-xs " + ("text-negative" if error else "pf-muted")
            ).mark("side-status")
            if s.state == "running" and s.total:
                ui.linear_progress(value=s.done / s.total, show_value=False, size="4px")
            if health:
                ui.label(history_text(pending)).classes("text-xs pf-muted").mark("side-history")

    def _sync(self) -> None:
        self.garmin.request_sync(self.user.id)
        ui.notify(tr("Synchronisation gestartet."))
