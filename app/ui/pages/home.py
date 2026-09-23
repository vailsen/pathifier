from nicegui import ui
from starlette.requests import Request
from starlette.responses import RedirectResponse

from app.auth import session
from app.config import get_settings
from app.ui.components.map import OverviewMap
from app.ui.detail import open_detail
from app.ui.garmin_panel import GarminPanel
from app.ui.layout import frame
from app.ui.library_panel import LibraryPanel


@ui.page("/", title="Pathifier")
def home_page(request: Request) -> RedirectResponse | None:
    user = session.current_user()
    if user is None:
        return session.login_redirect(request)

    ui.query(".q-page").classes("flex")
    ui.query(".nicegui-content").classes("p-0 flex-1 relative")
    with frame(user, nav=True) as drawer_slot:
        overview = OverviewMap(
            style_url=get_settings().map_style_url, cache_key=f"u{user.id}"
        ).classes("absolute inset-0")

        async def open_item(item_id: int) -> None:
            await open_detail(user, item_id, on_saved=overview.refresh)

        assert drawer_slot is not None
        with drawer_slot:
            panel = LibraryPanel(user, overview, on_open=open_item)
            garmin = GarminPanel(user, overview, on_open=open_item)

        def reveal(item_id: int | None) -> None:
            if not garmin.reveal(item_id):
                panel.reveal(item_id)

        overview.on("select", lambda e: reveal(e.args.get("id")))
        overview.on("open", lambda e: open_item(e.args["id"]))
    return None
