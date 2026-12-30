"""Route planner page: /plan (new), /plan/{id} (edit). Query: ``start``/``end`` = "lon,lat",
``loop=1``, ``profile=<key>``. Only with the feature unlocked (docs/ROUTING.md §3.3)."""

from nicegui import ui
from starlette.requests import Request
from starlette.responses import RedirectResponse

from app.auth import session
from app.db import get_db
from app.i18n import tr
from app.routing import plans
from app.routing.service import get_routing_service
from app.ui.components.map import Planner, user_geocoder, user_map_config
from app.ui.layout import frame


def _lonlat(raw: str | None) -> tuple[float, float] | None:
    try:
        lon, lat = (float(v) for v in (raw or "").split(","))
    except ValueError:
        return None
    return (lon, lat) if -180 <= lon <= 180 and -85 <= lat <= 85 else None


TYPE_PROFILE = {"hiking": "hike", "walking": "hike", "running": "run", "trail_running": "trail",
                "cycling": "bike", "mtb": "mtb"}  # fmt: skip
TEMPLATE_VIAS = 6  # points along a tour used as a template (start, end and these)


def template_from_item(me, item_id: int) -> dict | None:
    """Start/end/via points and profile from a visible tour ("Als Vorlage planen")."""
    from app.api.items import item_file_path, load_item
    from app.ingest.models import ParsedTrack
    from app.ingest.pipeline import parse_path
    from app.routing.brouter import distance_m

    found = load_item(me, item_id)
    if found is None:
        return None
    item, _ = found
    try:
        parsed = parse_path(item_file_path(item))
    except Exception:
        return None
    idx = item["idx_in_file"] or 0
    track = parsed[idx] if 0 <= idx < len(parsed) else None
    if not isinstance(track, ParsedTrack) or len(track.lat) < 2:
        return None
    n = len(track.lat)
    picks = sorted({round(k * (n - 1) / (TEMPLATE_VIAS + 1)) for k in range(TEMPLATE_VIAS + 2)})
    pts = [(float(track.lon[i]), float(track.lat[i])) for i in picks]
    loop = distance_m(pts[0], pts[-1]) < 300
    if loop:
        pts = pts[:-1]
    return {"points": pts, "loop": loop, "profile": TYPE_PROFILE.get(item["type_key"] or "")}


def _page(request: Request, plan_id: int | None) -> RedirectResponse | None:
    me = session.current_user()
    if me is None:
        return session.login_redirect(request)
    if not get_routing_service().enabled():
        with (
            frame(me, title=tr("Planen")),
            ui.column().classes("w-full max-w-xl mx-auto p-4 gap-2"),
        ):
            ui.label(tr("Der Routenplaner ist nicht freigeschaltet.")).classes("text-lg").mark(
                "plan-disabled"
            )
            if me.is_admin:
                ui.link(tr("Routenplaner einrichten"), "/admin/routing")
        return None
    if plan_id is not None:
        with get_db().connect() as conn:
            if plans.get_plan(conn, me.id, plan_id) is None:
                return RedirectResponse("/plan", status_code=303)
    q = request.query_params
    template = None
    if q.get("item", "").isdigit():
        template = template_from_item(me, int(q["item"]))
    ui.query(".q-page").classes("flex")
    ui.query(".nicegui-content").classes("p-0 flex-1 relative")
    with frame(me, title=tr("Planen")):
        planner = Planner(
            map_config=user_map_config(me.id), plan_id=plan_id, start=_lonlat(q.get("start")),
            end=_lonlat(q.get("end")), loop=q.get("loop") == "1", profile=q.get("profile"),
            user_id=me.id, geocoder=user_geocoder(me.id),
        ).classes("absolute inset-0").mark("planner")  # fmt: skip
        if template:
            planner._props["template"] = template
        planner.on("close", lambda: ui.navigate.to("/"))
    return None


@ui.page("/plan", title="Planen · Pathifier")
def plan_new(request: Request) -> RedirectResponse | None:
    return _page(request, None)


@ui.page("/plan/{plan_id}", title="Planen · Pathifier")
def plan_edit(request: Request, plan_id: int) -> RedirectResponse | None:
    return _page(request, plan_id)
