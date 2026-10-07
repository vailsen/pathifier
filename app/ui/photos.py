"""Immich photos in the detail dialog: thumbnail strip and a viewer (preview size first,
the original only on request; upload budget)."""

from collections.abc import Callable

from nicegui import ui

from app.integrations.immich_sync import Photo
from app.ui import format as fmt

INITIAL = 40  # thumbnails in the strip before "show all"


def open_viewer(photos: list[Photo], index: int, immich_url: str | None) -> None:
    state = {"i": index}
    with ui.dialog().props("maximized transition-show=fade transition-hide=fade") as dialog:
        with ui.card().classes("w-full h-full p-0 gap-0 pf-viewer"):
            with ui.row().classes("w-full items-center no-wrap gap-2 px-3 py-2"):
                counter = ui.label().classes("text-sm pf-muted")
                caption = ui.label().classes("text-sm truncate flex-1").mark("viewer-caption")
                open_link = ui.link("In Immich öffnen", "#", new_tab=True).mark("viewer-immich")
                open_link.classes("text-sm text-primary no-underline")
                ui.button(icon="download", on_click=lambda: download()).props(
                    "flat round dense"
                ).tooltip("Original herunterladen").mark("viewer-original")
                ui.button(icon="close", on_click=dialog.close).props("flat round dense")
            with ui.element("div").classes("pf-viewer-stage"):
                image = ui.image().props("fit=contain").classes("pf-viewer-image")
                image.mark("viewer-image")
                prev_btn = ui.button(icon="chevron_left", on_click=lambda: step(-1))
                prev_btn.props("round unelevated color=white text-color=grey-9").classes(
                    "pf-viewer-nav pf-viewer-prev"
                )
                next_btn = ui.button(icon="chevron_right", on_click=lambda: step(1))
                next_btn.mark("viewer-next")
                next_btn.props("round unelevated color=white text-color=grey-9").classes(
                    "pf-viewer-nav pf-viewer-next"
                )
            video_note = ui.label("Video – zum Abspielen das Original herunterladen.").classes(
                "text-sm pf-muted px-3 pb-2"
            )

        def show() -> None:
            p = photos[state["i"]]
            image.set_source(f"/api/immich/preview/{p.id}")
            counter.text = f"{state['i'] + 1} / {len(photos)}"
            caption.text = " · ".join(x for x in (fmt.date_time(p.taken_at), p.name) if x)
            open_link.set_visibility(bool(immich_url))
            if immich_url:
                open_link.props(f'href="{immich_url}/photos/{p.asset_id}"')
            video_note.set_visibility(p.kind == "video")
            prev_btn.set_visibility(state["i"] > 0)
            next_btn.set_visibility(state["i"] < len(photos) - 1)

        def step(delta: int) -> None:
            state["i"] = max(0, min(len(photos) - 1, state["i"] + delta))
            show()

        def download() -> None:
            ui.download.from_url(f"/api/immich/original/{photos[state['i']].id}")

        def on_key(e) -> None:
            if not e.action.keydown:
                return
            if e.key.arrow_left:
                step(-1)
            elif e.key.arrow_right:
                step(1)

        keyboard = ui.keyboard(on_key=on_key, ignore=["input", "textarea"])
        show()

    def cleanup() -> None:
        keyboard.delete()
        dialog.delete()

    dialog.on("hide", cleanup)
    dialog.open()


_HOVER = "document.dispatchEvent(new CustomEvent('pf-photo-hover', {{ detail: {} }}))"
_WHEEL = (
    "(e) => { const el = e.currentTarget;"
    " if (el.scrollWidth <= el.clientWidth || Math.abs(e.deltaX) > Math.abs(e.deltaY)) return;"
    " el.scrollLeft += e.deltaY; e.preventDefault(); }"
)


def photo_strip(photos: list[Photo], immich_url: str | None) -> Callable[[int], None]:
    """Thumbnails in a horizontally scrolling row (lazy-loaded by the browser). Returns a
    function that opens the viewer at a photo index."""
    host = ui.element("div").classes("hidden")  # the viewer (teleported) outlives rebuilds
    with ui.element("div").classes("pf-photo-strip-wrap"):
        row = ui.row().classes("pf-photo-strip no-wrap gap-2").mark("detail-photos")
        strip = f"document.getElementById('c{row.id}')"
        # a mouse wheel scrolls the strip sideways (only Shift+wheel would otherwise)
        row.on("wheel", js_handler=_WHEEL)
        for side, icon in (("left", "chevron_left"), ("right", "chevron_right")):
            sign = "-" if side == "left" else ""
            nav = ui.button(icon=icon).props(
                "round dense unelevated size=sm color=white text-color=grey-9"
            )
            nav.classes(f"pf-strip-nav pf-strip-nav--{side}")
            nav.on("click", js_handler=(
                f"() => {strip}.scrollBy("
                f"{{left: {sign}{strip}.clientWidth * 0.8, behavior: 'smooth'}})"
            ))  # fmt: skip

    def view(i: int) -> None:
        with host:
            open_viewer(photos, i, immich_url)

    def fill(limit: int | None) -> None:
        row.clear()
        with row:
            for i, p in enumerate(photos[:limit] if limit else photos):
                tile = ui.element("div").classes("pf-photo").on("click", lambda _, i=i: view(i))
                # hover: the detail map makes this photo's marker pop out (in the browser only)
                tile.on("mouseenter", js_handler=f"() => {_HOVER.format(p.id)}")
                tile.on("mouseleave", js_handler=f"() => {_HOVER.format('null')}")
                with tile:
                    # q-img loads lazily and stays an empty tile if Immich is unreachable
                    ui.image(f"/api/immich/thumb/{p.id}").props(
                        "fit=cover no-spinner no-transition"
                    ).mark("detail-photo")
                    if p.kind == "video":
                        ui.icon("play_circle", size="sm").classes("pf-photo-badge")
            rest = len(photos) - INITIAL
            if limit and rest > 0:
                ui.button(f"+{rest}", on_click=lambda: fill(None)).props("flat no-caps").classes(
                    "pf-photo-more"
                ).tooltip("Alle Fotos anzeigen")

    if photos:
        fill(INITIAL)
    return view
