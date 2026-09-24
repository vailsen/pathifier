from nicegui import ui
from starlette.requests import Request
from starlette.responses import RedirectResponse

from app.auth import session
from app.db import get_db
from app.library import organise
from app.ui.components.stats import StatsView
from app.ui.detail import open_detail
from app.ui.layout import frame


@ui.page("/stats", title="Statistik · Pathifier")
def stats_page(request: Request) -> RedirectResponse | None:
    user = session.current_user()
    if user is None:
        return session.login_redirect(request)
    folders = [
        {"id": sf.id, "name": sf.name, "filter": sf.filter}
        for sf in organise.list_smart_folders(get_db(), user.id)
    ]
    with frame(user, title="Statistik"):
        # same cache key as the map: both read the same IndexedDB copy of the overview
        view = StatsView(cache_key=f"u{user.id}", smart_folders=folders).classes("w-full")
        view.mark("stats")

        async def open_item(e) -> None:
            await open_detail(user, e.args["id"], on_saved=view.refresh)

        view.on("open", open_item)
    return None
