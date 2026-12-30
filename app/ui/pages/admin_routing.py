"""Admin: route planner setup (docs/ROUTING.md §3.2) - BRouter address and connection test,
map regions (rd5 tiles: presets, map, download with progress, weekly update), unlock."""

from datetime import datetime

from nicegui import ui
from starlette.requests import Request
from starlette.responses import RedirectResponse

from app.auth import session
from app.config import get_settings, local_tz
from app.i18n import dec, late, tr
from app.routing.segments import PRESETS, SegmentError
from app.routing.service import RoutingConfigError, TileState, get_routing_service
from app.ui.components.map import RegionMap, user_map_config
from app.ui.layout import frame

DEFAULT_BROUTER_URL = "http://brouter:17777"  # the compose service (profile "routing")

REFRESH_S = 2


def _size(n: int | None) -> str:
    if n is None:
        return "–"
    if n >= 1e9:
        return dec(f"{n / 1e9:.1f} GB")
    return f"{round(n / 1e6)} MB"


def _date(ts: int | None) -> str:
    return datetime.fromtimestamp(ts, local_tz()).strftime(tr("%d.%m.%Y")) if ts else "–"


def _map_state(t: TileState) -> str:
    if t.progress is not None or t.queued:
        return "loading"
    if t.loaded:
        return "loaded"
    if t.error and t.selected:
        return "error"
    return "selected" if t.selected else "none"


def _status_text(t: TileState) -> tuple[str, str]:
    """(text, css class) for the tile list."""
    if t.progress is not None:
        return tr("wird geladen {0} %", round(t.progress * 100)), "text-warning"
    if t.queued:
        return tr("wartet"), "pf-muted"
    if t.loaded:
        return tr("geladen (Stand {0})", _date(t.loaded_at)), "text-positive"
    if t.error:
        return tr("Fehler: {0}", late(t.error)), "text-negative"
    return tr("noch nicht geladen"), "pf-muted"


def _still_admin() -> bool:
    user = session.current_user()
    if user is None or not user.is_admin:
        ui.navigate.to("/login")
        return False
    return True


@ui.page("/admin/routing", title="Routenplaner · Pathifier")
async def admin_routing_page(request: Request) -> RedirectResponse | None:
    me = session.current_user()
    if me is None:
        return session.login_redirect(request)
    if not me.is_admin:
        return RedirectResponse("/", status_code=303)
    service = get_routing_service()
    writable = service.store.writable()
    catalogue: dict = {}
    catalogue_error: str | None = None
    if writable:
        try:
            catalogue = await service.store.catalogue()
        except SegmentError as e:
            catalogue_error = str(e)
    available = {n: r.size for n, r in catalogue.items()}

    with frame(me, title=tr("Routenplaner")):
        dialog_host = ui.element("div")
        with ui.column().classes("w-full max-w-5xl mx-auto gap-4 p-2 sm:p-4").mark("routing-admin"):
            ui.label(tr("Routenplaner")).classes("text-2xl font-semibold")
            ui.label(tr("Der Planer nutzt BRouter als Routing-Dienst. Erst Adresse eintragen und "
                     "prüfen, dann Regionen laden und freischalten.")).classes(
                "text-sm pf-muted")  # fmt: skip

            # ---------------------------------------------------------- 1. address
            with ui.element("section").classes("pf-card w-full"):
                ui.label(tr("BRouter-Adresse")).classes("pf-section-title q-mb-sm")
                cfg = service.config()
                with ui.row().classes("w-full items-center gap-2 no-wrap"):
                    url = ui.input(
                        tr("Adresse"),
                        value=cfg.brouter_url or get_settings().brouter_url or DEFAULT_BROUTER_URL,
                        placeholder="http://brouter:17777",
                    ).classes("grow").props("dense outlined").mark("routing-url")  # fmt: skip
                    check_btn = (
                        ui.button(tr("Verbindung prüfen"), icon="network_check")
                        .props("no-caps")
                        .mark("routing-check")
                    )

                @ui.refreshable
                def health() -> None:
                    h = service.health
                    if h is None:
                        ui.label(tr("Noch nicht geprüft.")).classes("text-sm pf-muted")
                        return
                    with ui.row().classes("items-center gap-1 text-sm"):
                        ui.icon("check_circle" if h.ok else "error", size="xs").classes(
                            "text-positive" if h.ok else "text-negative"
                        )
                        parts = [late(h.message)]
                        if h.version:
                            parts.append(f"BRouter {h.version}")
                        if h.ms is not None:
                            parts.append(f"{round(h.ms)} ms")
                        ui.label(" · ".join(parts)).mark("routing-health")

                health()

                async def check() -> None:
                    if not _still_admin():
                        return
                    service.set_url(url.value)
                    url.value = service.config().brouter_url or ""
                    check_btn.props("loading")
                    try:
                        await service.check()
                    finally:
                        check_btn.props(remove="loading")
                    health.refresh()
                    unlock.refresh()

                check_btn.on_click(check)

            # ---------------------------------------------------------- 2. regions
            with ui.element("section").classes("pf-card w-full"):
                ui.label(tr("Regionen")).classes("pf-section-title q-mb-sm")
                if not writable:
                    ui.label(tr("Das Kartendaten-Verzeichnis ist hier nicht beschreibbar: Die "
                             "Regionen werden auf dem BRouter-Host verwaltet.")).classes(
                        "text-sm pf-muted")  # fmt: skip
                else:
                    ui.label(tr("Kacheln von 5° × 5° (feiner geht BRouter nicht). Antippen wählt "
                                "eine "
                             "Kachel aus oder ab. Die Daten kommen von brouter.de und werden "
                             "wöchentlich auf Neuerungen geprüft.")).classes(
                        "text-sm pf-muted")  # fmt: skip
                    if catalogue_error:
                        ui.label(tr(
                            "Kachelliste von brouter.de nicht abrufbar: {0}",
                            catalogue_error,
                        )
                                 ).classes("text-sm text-negative")  # fmt: skip
                    with ui.row().classes("gap-1 q-my-sm"):
                        for preset, tiles in PRESETS.items():
                            ui.button(tr(preset), on_click=lambda _, t=tiles: add(t)).props(
                                "outline no-caps dense size=sm color=primary"
                            ).mark(f"routing-preset-{preset}")
                region_map = RegionMap(map_config=user_map_config(me.id), readonly=not writable)

                @ui.refreshable
                def tile_list() -> None:
                    states = service.tile_states(catalogue)
                    region_map.show(available, [{"name": t.name, "state": _map_state(t)}
                                                for t in states])  # fmt: skip
                    if not states:
                        ui.label(tr("Noch keine Region gewählt.")).classes("text-sm pf-muted")
                        return
                    with (
                        ui.element("div").classes("pf-table-wrap w-full"),
                        ui.element("table").classes("pf-table pf-table--text"),
                    ):
                        with ui.element("thead"), ui.element("tr"):
                            for h in (tr("Kachel"), tr("Größe"), "Status", ""):
                                with ui.element("th"):
                                    ui.label(h)
                        with ui.element("tbody"):
                            for t in states:
                                text, cls = _status_text(t)
                                with ui.element("tr").mark(f"routing-tile-{t.name}"):
                                    with ui.element("td"):
                                        ui.label(
                                            t.name + ("" if t.selected else tr(" (abgewählt)"))
                                        )
                                    with ui.element("td"):
                                        ui.label(_size(t.size))
                                    with ui.element("td"):
                                        ui.label(text).classes(f"{cls} pf-wrap")
                                    with ui.element("td"):
                                        ui.button(
                                            icon="delete",
                                            on_click=lambda _, n=t.name: confirm_remove(n),
                                        ).props("flat round dense size=sm").tooltip(
                                            tr("Abwählen und löschen")
                                        ).mark(f"routing-remove-{t.name}")
                    selected = [t for t in states if t.selected]
                    missing = [t for t in selected if not t.loaded]
                    total = sum(t.size or 0 for t in selected)
                    free = service.store.free_bytes()
                    with ui.row().classes("w-full items-center gap-2 q-mt-sm"):
                        ui.label(tr("Gewählt: {0} Kacheln, {1}", len(selected), _size(total))
                                 + (tr(" · frei: {0}", _size(free)) if free is not None else "")
                                 ).classes("text-sm pf-muted")  # fmt: skip
                        ui.space()
                        if service.syncing():
                            ui.spinner(size="sm")
                            ui.label(tr("Lädt …")).classes("text-sm")
                        else:
                            if missing:
                                need = sum(t.size or 0 for t in missing)
                                ui.button(tr("Laden ({0})", _size(need)), icon="download",
                                          on_click=sync).props("no-caps").mark(
                                    "routing-sync")  # fmt: skip
                            elif selected:
                                ui.button(tr("Jetzt aktualisieren"), icon="sync",
                                          on_click=lambda: sync(check_updates=True)).props(
                                    "flat no-caps").mark("routing-update")  # fmt: skip

                tile_list()

            def add(tiles: tuple[str, ...]) -> None:
                if _still_admin():
                    service.set_tiles([*service.config().tiles, *tiles])
                    tile_list.refresh()

            def toggle(e) -> None:
                if not _still_admin():
                    return
                name = e.args.get("name")
                cfg = service.config()
                if name in service.store.local():
                    confirm_remove(name)
                elif name in cfg.tiles:
                    service.set_tiles([t for t in cfg.tiles if t != name])
                else:
                    service.set_tiles([*cfg.tiles, name])
                tile_list.refresh()

            region_map.on("toggle", toggle)

            def confirm_remove(name: str) -> None:
                loaded = name in service.store.local()
                if not loaded:
                    service.remove_tile(name)
                    tile_list.refresh()
                    return
                with dialog_host, ui.dialog() as dialog, ui.card():
                    ui.label(tr(
                        "Kachel {0} abwählen und die Kartendaten löschen? Routen in "
                        "dieser Gegend lassen sich danach nicht mehr planen.",
                        name,
                    ))  # fmt: skip
                    with ui.row().classes("w-full justify-end"):
                        ui.button(tr("Abbrechen"), on_click=dialog.close).props("flat")

                        def ok() -> None:
                            dialog.close()
                            if _still_admin():
                                service.remove_tile(name)
                                tile_list.refresh()
                                unlock.refresh()

                        ui.button(tr("Löschen"), on_click=ok).props("color=negative").mark(
                            "routing-remove-ok"
                        )
                dialog.on("hide", dialog.delete)
                dialog.open()

            def sync(check_updates: bool = False) -> None:
                if _still_admin():
                    service.request_sync(check_updates=check_updates)
                    ui.notify(tr("Kartendaten werden geladen.") if not check_updates
                              else tr("Suche nach neueren Kartendaten."))  # fmt: skip
                    tile_list.refresh()

            # ---------------------------------------------------------- 3. unlock
            with ui.element("section").classes("pf-card w-full"):
                ui.label(tr("Freischalten")).classes("pf-section-title q-mb-sm")

                @ui.refreshable
                def unlock() -> None:
                    cfg = service.config()
                    why = service.can_enable()

                    def flip(e) -> None:
                        if not _still_admin():
                            return
                        try:
                            service.set_enabled(bool(e.value))
                        except RoutingConfigError as err:
                            ui.notify(late(err), type="warning")
                        unlock.refresh()

                    ui.switch(tr("Routenplaner für alle freischalten"), value=cfg.enabled,
                              on_change=flip).props(
                        "disable" if why and not cfg.enabled else "").mark(
                        "routing-enable")  # fmt: skip
                    if why and not cfg.enabled:
                        ui.label(why).classes("text-sm pf-muted").mark("routing-enable-why")
                    elif cfg.enabled:
                        ui.label(tr("Alle Benutzer sehen den Planer.")).classes("text-sm pf-muted")

                unlock()

            state = {"syncing": service.syncing()}

            def tick() -> None:
                busy = service.syncing()
                if busy or state["syncing"]:
                    tile_list.refresh()
                    if not busy:
                        unlock.refresh()
                state["syncing"] = busy

            ui.timer(REFRESH_S, tick)
    return None
