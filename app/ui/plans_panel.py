"""Sidebar tab "Routen": the user's saved routes (docs/ROUTING.md §6.6). Click shows the route
on the overview map; edit opens the planner. Routes are not library items."""

from collections.abc import Callable

from nicegui import ui

from app.db import get_db
from app.routing import plans, profiles
from app.routing.plangeo_fmt import fmt_km
from app.ui.components.map import OverviewMap


class PlansPanel:
    def __init__(self, user, overview: OverviewMap, dialog_host: Callable[[], object]) -> None:
        self.user = user
        self.overview = overview
        self.dialog_host = dialog_host
        self.query = ""
        self.sort = "date"
        with ui.column().classes("w-full gap-1 p-2").mark("plans-panel"):
            with ui.row().classes("w-full items-center no-wrap gap-1"):
                ui.input(placeholder="Routen suchen", on_change=self._search).props(
                    "dense outlined clearable"
                ).classes("grow").mark("plans-search")
                ui.select({"date": "Neueste", "length": "Länge", "name": "Name"}, value="date",
                          on_change=self._sort).props("dense outlined").classes("w-28")  # fmt: skip
            ui.button("Neue Route", icon="add", on_click=lambda: ui.navigate.to("/plan")).props(
                "flat no-caps dense color=primary"
            ).mark("plans-new")
            self.list = ui.column().classes("w-full gap-0")
        self.refresh()

    def _search(self, e) -> None:
        self.query = (e.value or "").strip().lower()
        self.refresh()

    def _sort(self, e) -> None:
        self.sort = e.value
        self.refresh()

    def refresh(self) -> None:
        with get_db().connect() as conn:
            rows = plans.list_plans(conn, self.user.id)
        if self.query:
            rows = [r for r in rows if self.query in r["name"].lower()]
        if self.sort == "length":
            rows.sort(key=lambda r: -(r["length_m"] or 0))
        elif self.sort == "name":
            rows.sort(key=lambda r: r["name"].lower())
        rows.sort(key=lambda r: not r["favorite"])  # favourites first
        self.list.clear()
        with self.list:
            if not rows:
                ui.label(
                    "Noch keine gespeicherten Routen." if not self.query else "Keine Treffer."
                ).classes("text-sm pf-muted q-pa-sm")
            for r in rows:
                self._row(r)

    def _row(self, r: dict) -> None:
        prof = profiles.PROFILES.get(r["profile"])
        with (
            ui.row()
            .classes("w-full items-center no-wrap gap-1 pf-plan-row q-px-xs")
            .mark(f"plan-{r['id']}")
        ):
            ui.icon(prof.icon if prof else "route", size="xs").classes("pf-muted")
            with (
                ui.column()
                .classes("gap-0 grow min-w-0 cursor-pointer")
                .on("click", lambda _, i=r["id"]: self.overview.run_method("focusPlan", i))
            ):
                ui.label(r["name"]).classes("text-sm font-medium ellipsis")
                ui.label(f"{fmt_km(r['length_m'])} · ↑ {round(r['ascent_m'] or 0)} m"
                         + (" · Rundtour" if r["loop"] else "")).classes(
                    "text-xs pf-muted")  # fmt: skip
            ui.button(icon="star" if r["favorite"] else "star_outline",
                      on_click=lambda _, i=r["id"], f=r["favorite"]: self._star(i, not f)).props(
                "flat round dense size=sm" + (" color=amber" if r["favorite"] else "")
            ).tooltip("Favorit")  # fmt: skip
            with ui.button(icon="more_vert").props("flat round dense size=sm"), ui.menu():
                ui.menu_item("Bearbeiten", lambda i=r["id"]: ui.navigate.to(f"/plan/{i}"))
                ui.menu_item(
                    "FIT-Course (Garmin)",
                    lambda i=r["id"]: ui.navigate.to(f"/api/plans/{i}/course"),
                )
                ui.menu_item("GPX", lambda i=r["id"]: ui.navigate.to(f"/api/plans/{i}/gpx"))
                ui.menu_item("Löschen", lambda i=r["id"], n=r["name"]: self._confirm_delete(i, n))

    def _star(self, plan_id: int, on: bool) -> None:
        with get_db().transaction() as conn:
            plans.update_meta(conn, self.user.id, plan_id, {"favorite": on})
        self.refresh()

    def _confirm_delete(self, plan_id: int, name: str) -> None:
        from app.config import get_settings

        with self.dialog_host(), ui.dialog() as dialog, ui.card():
            ui.label(f"Route „{name}“ löschen?")
            with ui.row().classes("w-full justify-end"):
                ui.button("Abbrechen", on_click=dialog.close).props("flat")

                def ok() -> None:
                    dialog.close()
                    with get_db().transaction() as conn:
                        plans.delete_plan(conn, get_settings(), self.user.id, self.user.username,
                                          plan_id)  # fmt: skip
                    self.refresh()
                    self.overview.run_method("showPlans", True)
                    ui.notify("Route gelöscht.")

                ui.button("Löschen", on_click=ok).props("color=negative").mark("plan-delete-ok")
        dialog.on("hide", dialog.delete)
        dialog.open()
