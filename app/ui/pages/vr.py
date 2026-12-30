"""/vr?ids=1,2,3[&sim=1]: tours on a terrain model in 3D - and in VR or mixed reality through
WebXR (Meta Quest browser). Opened from the overview map (the tours in view) or a detail."""

from nicegui import ui
from starlette.requests import Request
from starlette.responses import RedirectResponse

from app import prefs
from app.auth import session
from app.db import get_db
from app.i18n import tr
from app.ui.components.map import VrView, user_map_config
from app.ui.theme import apply_colors
from app.ui.vr import parse_ids, vr_items


@ui.page("/vr", title="3D/VR · Pathifier")
def vr_page(request: Request, ids: str = "", sim: int = 0) -> RedirectResponse | None:
    user = session.current_user()
    if user is None:
        return session.login_redirect(request)
    with get_db().connect() as conn:
        apply_colors(prefs.theme(conn, user.id))
    ui.query("body").classes("pf-vr-body")
    items = vr_items(user.id, parse_ids(ids))
    if not items:
        with ui.column().classes("w-full items-center q-pa-xl gap-3"):
            ui.label(tr("Keine Tour mit Strecke ausgewählt.")).classes("text-lg")
            ui.label(
                tr(
                    "In der Karte den Ausschnitt wählen und dort „3D/VR“ antippen, "
                    "oder in den Details einer Tour."
                )
            ).classes("pf-muted text-center")
            ui.link(tr("Zur Karte"), "/")
        return None
    heading = items[0]["name"] if len(items) == 1 else tr("{0} Touren", len(items))
    view = VrView(
        items=items, map_config=user_map_config(user.id), heading=heading,
        sim_id=items[0]["id"] if sim else None,
    ).mark("vr")  # fmt: skip
    view.on("back", lambda: ui.navigate.to("/"))
    return None
