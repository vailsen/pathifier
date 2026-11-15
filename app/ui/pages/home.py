from nicegui import ui
from starlette.requests import Request
from starlette.responses import RedirectResponse

from app.auth import session
from app.db import get_db
from app.integrations.immich_sync import get_immich_service, photos_of_day
from app.routing import plans
from app.routing.service import get_routing_service
from app.ui.components.map import OverviewMap, user_geocoder, user_map_config
from app.ui.detail import open_detail
from app.ui.garmin_panel import GarminPanel
from app.ui.group import open_group
from app.ui.layout import frame
from app.ui.library_panel import LibraryPanel
from app.ui.photos import open_viewer
from app.ui.plans_panel import PlansPanel


@ui.page("/", title="Pathifier")
def home_page(request: Request) -> RedirectResponse | None:
    user = session.current_user()
    if user is None:
        return session.login_redirect(request)

    ui.query(".q-page").classes("flex")
    ui.query(".nicegui-content").classes("p-0 flex-1 relative")
    with frame(user, nav=True) as drawer_slot:
        immich = get_immich_service()
        overview = OverviewMap(
            map_config=user_map_config(user.id),
            cache_key=f"u{user.id}",
            photos_url="/api/immich/photos" if immich.is_connected(user.id) else "",
            geocoder=user_geocoder(user.id),
            user_id=user.id,
        ).classes("absolute inset-0")

        def on_immich(user_id: int) -> None:
            if user_id == user.id and immich.status(user.id).state == "idle":
                overview.reload_photos()

        immich.changed.subscribe(on_immich)

        async def open_item(item_id: int) -> None:
            await open_detail(user, item_id, on_saved=overview.refresh)

        assert drawer_slot is not None
        with get_db().connect() as conn:
            show_plans = get_routing_service().enabled() or bool(plans.list_plans(conn, user.id))
        with drawer_slot:
            # the two data sources side by side as tabs; smart folders and groups (both span
            # library and Garmin) below them
            with (
                ui.tabs()
                .props("dense no-caps inline-label align=justify")
                .classes("w-full pf-source-tabs") as tabs
            ):
                lib_tab = ui.tab("library", "Bibliothek", icon="folder").mark("tab-library")
                garmin_tab = ui.tab("garmin", "Garmin", icon="watch").mark("tab-garmin")
                plans_tab = (
                    ui.tab("plans", "Routen", icon="alt_route").mark("tab-plans")
                    if show_plans
                    else None
                )
            # dragging a Garmin activity over the library tab opens it (to drop it on a folder)
            for tab in (lib_tab, garmin_tab):
                tab.on("dragenter", js_handler="(e) => e.currentTarget.click()")
            with (
                ui.tab_panels(tabs, value=lib_tab)
                .props("keep-alive")
                .classes("w-full pf-source-panels")
            ):
                with ui.tab_panel(lib_tab).classes("p-0") as lib_host:
                    pass
                with ui.tab_panel(garmin_tab).classes("p-0 pt-2") as garmin_host:
                    pass
                if plans_tab is not None:
                    with ui.tab_panel(plans_tab).classes("p-0"):
                        PlansPanel(user, overview, lambda: ui.context.client.layout)
                    tabs.on_value_change(
                        lambda e: overview.run_method("showPlans", e.value == "plans")
                    )
            below = ui.column().classes("w-full gap-0")
            with lib_host:
                panel = LibraryPanel(user, overview, on_open=open_item, below=below)
            with garmin_host:
                garmin = GarminPanel(user, overview, on_open=open_item)

        def reveal(item_id: int | None) -> None:
            # both trees follow the map: a linked Garmin activity is highlighted in both, and a
            # tree that does not hold the new selection drops its old highlight; the tab
            # switches to the source that holds it (the library wins for linked ones)
            in_garmin = garmin.reveal(item_id)
            if not in_garmin:
                garmin.clear_selection()
            in_library = panel.reveal(item_id)
            if in_library and tabs.value != "library" and not in_garmin:
                tabs.set_value("library")
            elif in_garmin and not in_library and tabs.value != "garmin":
                tabs.set_value("garmin")

        overview.on("select", lambda e: reveal(e.args.get("id")))
        overview.on("open", lambda e: open_item(e.args["id"]))

        async def open_tour_group(e) -> None:
            await open_group(user, e.args["id"], focus=e.args.get("item"), on_open=open_item,
                             on_changed=overview.refresh)  # fmt: skip

        overview.on("group", open_tour_group)
        overview.on("save-place", lambda e: panel.save_place_dialog(e.args))

        def show_photo(e) -> None:
            """A photo on the map: the photo viewer with all photos of that day."""
            with get_db().connect() as conn:
                photos, index = photos_of_day(conn, user.id, int(e.args.get("id", 0)))
            if photos:
                with ui.context.client.layout:
                    open_viewer(photos, index, immich.status(user.id).link_url)

        overview.on("photo", show_photo)
    return None
