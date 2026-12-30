"""Page frame: header with user menu, optional collapsible navigation drawer.

On narrow viewports Quasar turns the drawer into an overlay automatically.
"""

from collections.abc import Iterator
from contextlib import contextmanager, suppress

from nicegui import events, ui

from app import lifecycle, prefs
from app.auth import session
from app.auth.users import User
from app.config import get_settings
from app.db import get_db
from app.i18n import tr
from app.routing.service import get_routing_service
from app.ui.menus import icon_item
from app.ui.theme import apply_colors


def _logout() -> None:
    via = session.login_via()
    session.logout()
    settings = get_settings()
    if via in ("header", "oidc") and settings.auth_logout_url:
        ui.navigate.to(settings.auth_logout_url)  # end the Authelia session too
    else:
        ui.navigate.to("/login")


def _user_menu(user: User) -> None:
    with ui.button(icon="account_circle").props("flat round").classes("text-grey-8"):
        with ui.menu().props("anchor='bottom right' self='top right'"):
            ui.item(user.username).props("dense").classes("text-weight-medium pf-muted")
            ui.separator()
            icon_item(tr("Konto"), "manage_accounts", lambda: ui.navigate.to("/account"))
            if user.is_admin:
                icon_item(tr("Benutzerverwaltung"), "group", lambda: ui.navigate.to("/admin/users"))
                icon_item("System", "monitor_heart", lambda: ui.navigate.to("/admin/system")).mark(
                    "nav-system"
                )
                icon_item(
                    tr("Routenplaner"), "alt_route", lambda: ui.navigate.to("/admin/routing")
                ).mark("nav-routing")
            # forward-auth without a logout URL: the next request would log in again anyway
            if session.login_via() != "header" or get_settings().auth_logout_url:
                ui.separator()
                icon_item(tr("Abmelden"), "logout", _logout).mark("logout")


# Dragging the drawer's right edge: the width follows the pointer in the browser (NiceGUI's
# element props, so later server updates keep it); only the final width goes to the server.
_RESIZE_JS = """
<script>
document.addEventListener("pointerdown", (e) => {
  const handle = e.target.closest && e.target.closest(".pf-drawer-handle");
  if (!handle || typeof mounted_app === "undefined") return;
  const id = Number(handle.dataset.drawer);
  const aside = handle.closest(".q-drawer");
  const [low, high] = JSON.parse(handle.dataset.limits);
  const left = aside.getBoundingClientRect().left;
  let width = null;
  e.preventDefault();
  handle.setPointerCapture(e.pointerId);
  document.body.classList.add("pf-resizing");
  const move = (ev) => {
    width = Math.round(Math.min(high, Math.max(low, ev.clientX - left)));
    mounted_app.elements[id].props.width = width;
  };
  const up = () => {
    handle.removeEventListener("pointermove", move);
    handle.removeEventListener("pointerup", up);
    handle.removeEventListener("pointercancel", up);
    document.body.classList.remove("pf-resizing");
    if (width) emitEvent("pf-drawer-width", width);
  };
  handle.addEventListener("pointermove", move);
  handle.addEventListener("pointerup", up);
  handle.addEventListener("pointercancel", up);
});
</script>
"""


def _patient_drawer_state(drawer: ui.left_drawer) -> None:
    """A ``value=None`` drawer asks the browser on every (re)connect whether it is open, with
    NiceGUI's 1 s limit. A phone just back from the background often answers later, and the
    TimeoutError lands in the error log: same question, more time, a late answer is no error."""
    client = drawer.client
    client.connect_handlers[:] = [
        h for h in client.connect_handlers if getattr(h, "__name__", "") != "_request_value"
    ]

    async def ask() -> None:
        # too late is fine: the browser reports changes itself (update:model-value)
        with suppress(TimeoutError):
            drawer.value = await client.run_javascript(
                f"!getHtmlElement({drawer.id}).parentElement.classList"
                '.contains("q-layout--prevent-focus")',
                timeout=10,
            )

    client.on_connect(ask)


def _nav_drawer(user: User) -> tuple[ui.left_drawer, ui.column]:
    """Drawer with a slot for the library and Garmin panels; its width can be dragged."""
    with get_db().connect() as conn:
        width = prefs.drawer_width(conn, user.id)
    with ui.left_drawer(value=None).props("bordered").classes("p-3 gap-5") as drawer:
        drawer._props["width"] = width  # a number, as Quasar expects
        _patient_drawer_state(drawer)
        # phones/tablets (overlay drawer): a clear way out; the map strip on the right closes too
        ui.button(icon="close", on_click=drawer.hide).props("flat round dense").classes(
            "pf-drawer-close lt-md text-grey-8"
        ).tooltip(tr("Menü schließen")).mark("drawer-close")
        slot = ui.column().classes("w-full gap-2")
        _, low, high = prefs.DRAWER_WIDTH
        ui.element("div").classes("pf-drawer-handle").props(
            f'data-drawer="{drawer.id}" data-limits="[{low},{high}]" title="{tr("Breite ziehen")}"'
        ).mark("drawer-handle")
    ui.add_body_html(_RESIZE_JS)

    def save(e: events.GenericEventArguments) -> None:
        with get_db().transaction() as conn:
            stored = prefs.set_drawer_width(conn, user.id, e.args)
        if stored is not None:
            drawer._props["width"] = stored  # no update: the browser has it already

    ui.on("pf-drawer-width", save)
    return drawer, slot


def _current_path() -> str:
    try:
        return ui.context.client.request.url.path
    except (AttributeError, RuntimeError):
        return ""


@contextmanager
def frame(user: User, *, title: str | None = None, nav: bool = False) -> Iterator[ui.column | None]:
    """Standard page chrome. ``nav=True`` adds the collapsible navigation drawer and yields
    the slot at its top (for the library tree)."""
    with get_db().connect() as conn:
        apply_colors(prefs.theme(conn, user.id))
    lifecycle.track(user.id)
    drawer, slot = _nav_drawer(user) if nav else (None, None)
    with ui.header().classes("pf-header items-center no-wrap gap-1 px-2 py-1"):
        if drawer is not None:
            ui.button(icon="menu", on_click=drawer.toggle).props("flat round").classes(
                "text-grey-8"
            ).tooltip("Navigation")
        with ui.link(target="/").classes(
            "no-underline flex no-wrap flex-none items-center gap-2 px-2"
        ):
            ui.icon("route", size="sm", color="primary")
            ui.label("Pathifier").classes("text-lg font-semibold").style("color: var(--pf-text)")
        if title:
            ui.label("·").classes("pf-muted gt-xs")  # no room on a phone
            ui.label(title).classes("text-base pf-muted truncate min-w-0 gt-xs")
        ui.space()
        with ui.row().classes("items-center gap-0 no-wrap"):
            # Statistik -> Karte -> Planen; the page shown is marked (the map is the start page)
            path = _current_path()

            def nav_button(icon: str, target: str, tip: str, mark: str, active: bool) -> None:
                ui.button(icon=icon, on_click=lambda: ui.navigate.to(target)).props(
                    "flat round"
                ).classes("pf-nav-active" if active else "text-grey-8").tooltip(tip).mark(mark)

            nav_button(
                "insights", "/stats", tr("Statistik"), "nav-stats", path.startswith("/stats")
            )
            nav_button("map", "/", tr("Karte"), "nav-map", path == "/")
            if get_routing_service().enabled():
                on_plan = path.startswith("/plan")
                nav_button("alt_route", "/plan", tr("Route planen"), "nav-plan", on_plan)
        _user_menu(user)
    yield slot
