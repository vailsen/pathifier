from nicegui import ui
from starlette.requests import Request
from starlette.responses import RedirectResponse

from app.auth import session
from app.db import get_db
from app.integrations.immich_sync import get_immich_service, photos_of_day
from app.ui.components.map import OverviewMap, user_geocoder, user_map_config
from app.ui.detail import open_detail
from app.ui.garmin_panel import GarminPanel
from app.ui.group import open_group
from app.ui.layout import frame
from app.ui.library_panel import LibraryPanel
from app.ui.photos import open_viewer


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
        with drawer_slot:
            panel = LibraryPanel(user, overview, on_open=open_item)
            garmin = GarminPanel(user, overview, on_open=open_item)

        def reveal(item_id: int | None) -> None:
            # both trees follow the map: a linked Garmin activity is highlighted in both, and a
            # tree that does not hold the new selection drops its old highlight
            if not garmin.reveal(item_id):
                garmin.clear_selection()
            panel.reveal(item_id)

        overview.on("select", lambda e: reveal(e.args.get("id")))
        overview.on("open", lambda e: open_item(e.args["id"]))

        async def open_tour_group(e) -> None:
            await open_group(user, e.args["id"], focus=e.args.get("item"), on_open=open_item,
                             on_changed=overview.refresh)  # fmt: skip

        overview.on("group", open_tour_group)
        overview.on("save-place", lambda e: panel.save_place_dialog(e.args))

        def show_photo(e) -> None:
            """A map photo without a tour: the photo viewer with all photos of that day."""
            with get_db().connect() as conn:
                photos, index = photos_of_day(conn, user.id, int(e.args.get("id", 0)))
            if photos:
                with ui.context.client.layout:
                    open_viewer(photos, index, immich.status(user.id).link_url)

        overview.on("photo", show_photo)
    return None
