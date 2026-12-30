from nicegui import ui
from starlette.requests import Request
from starlette.responses import RedirectResponse

from app import prefs
from app.auth import session
from app.auth.users import User
from app.db import get_db
from app.i18n import tr
from app.integrations import garmin_summary, garmin_wellness
from app.library import organise
from app.ui.activity_detail import open_activity
from app.ui.components.stats import StatsView
from app.ui.components.wellness import WellnessView
from app.ui.detail import open_detail
from app.ui.group import open_list
from app.ui.layout import frame
from app.ui.stats_sidebar import StatsSidebar


@ui.page("/stats", title="Statistik · Pathifier")
def stats_page(request: Request) -> RedirectResponse | None:
    user = session.current_user()
    if user is None:
        return session.login_redirect(request)
    folders = [
        {"id": sf.id, "name": sf.name, "filter": sf.filter}
        for sf in organise.list_smart_folders(get_db(), user.id)
    ]
    with get_db().connect() as conn:
        health = garmin_wellness.available(conn, user.id)
        tab = prefs.stats_tab(conn, user.id) if health else "tours"
        hidden = prefs.hidden_widgets(conn, user.id)
        smooth = prefs.wellness_smooth(conn, user.id)
    with frame(user, title=tr("Statistik"), nav=True) as drawer_slot:
        tabs: ui.tabs | None = None
        if not health:
            _tours(user, folders)
        else:
            # with Garmin: tours and health values as tabs (Garmin's health data stays private)
            with (
                ui.tabs(value=tab)
                .props("dense no-caps align=left inline-label")
                .classes("pf-stats-tabs text-grey-8") as tabs
            ):
                ui.tab("tours", tr("Touren"), icon="route").mark("stats-tab-tours")
                ui.tab("health", tr("Gesundheit"), icon="favorite").mark("stats-tab-health")

            def save_tab(e) -> None:
                with get_db().connect() as conn:
                    prefs.set_stats_tab(conn, user.id, e.value)

            tabs.on_value_change(save_tab)
            # keep-alive: each tab loads its data once, switching back is instant
            with (
                ui.tab_panels(tabs, value=tab).props("keep-alive").classes("pf-stats-panels w-full")
            ):
                with ui.tab_panel("tours"):
                    _tours(user, folders)
                with ui.tab_panel("health"):
                    with get_db().connect() as conn:
                        acts = garmin_summary.has_activities(conn, user.id)
                    view = WellnessView(
                        hidden=hidden, smooth=smooth,
                        activities_url="/api/garmin/activities" if acts else None,
                    ).classes("w-full")  # fmt: skip
                    view.mark("wellness")

                    def save_widgets(e) -> None:
                        with get_db().connect() as conn:
                            prefs.set_hidden_widgets(conn, user.id, e.args.get("hidden"))

                    view.on("widgets", save_widgets)

                    def save_smooth(e) -> None:
                        with get_db().connect() as conn:
                            prefs.set_wellness_smooth(conn, user.id, e.args)

                    view.on("smooth", save_smooth)
        assert drawer_slot is not None
        with drawer_slot:
            StatsSidebar(user, tabs, drawer_slot)
    return None


def _tours(user: User, folders: list[dict]) -> None:
    with get_db().connect() as conn:
        garmin = garmin_summary.has_activities(conn, user.id)
        default_loop = prefs.default_loop(conn, user.id)
    # same cache key as the map: both read the same IndexedDB copy of the overview
    view = StatsView(
        cache_key=f"u{user.id}", smart_folders=folders,
        activities_url="/api/garmin/activities" if garmin else None, default_loop=default_loop,
    ).classes("w-full")  # fmt: skip
    view.mark("stats")

    def save_default_loop(e) -> None:  # the star in the fitness card's menu
        with get_db().transaction() as conn:
            prefs.set_default_loop(conn, user.id, (e.args or {}).get("id"))

    view.on("default-loop", save_default_loop)
    # a Garmin activity without a track: its own view (no map)
    view.on("activity", lambda e: open_activity(user, int(e.args["aid"])))

    async def open_item(e) -> None:
        await open_detail(user, e.args["id"], on_saved=view.refresh)

    view.on("open", open_item)

    async def open_bar(e) -> None:
        # one bar of the chart: its tours in a list with a map (no segments, they differ)
        async def open_one(item_id: int) -> None:
            await open_detail(user, item_id, on_saved=view.refresh)

        await open_list(user, [int(i) for i in e.args.get("ids", [])][:2000],
                        str(e.args.get("title", "")), on_open=open_one,
                        on_changed=view.refresh)  # fmt: skip

    view.on("bar", open_bar)
