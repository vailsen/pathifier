from pathlib import Path

from nicegui import ui

JS_DIR = Path(__file__).resolve().parents[2] / "static" / "js"


class OverviewMap(ui.element, component=JS_DIR / "pathifier_map.js"):
    """MapLibre overview incl. filters and result list (all client-side).

    Events: ``select`` ({id}), ``open`` ({id}), ``loaded`` ({total}).
    """

    def __init__(self, *, style_url: str, cache_key: str) -> None:
        super().__init__()
        self._props["styleUrl"] = style_url
        self._props["cacheKey"] = cache_key

    def fly_to(self, item_id: int) -> None:
        self.run_method("select", item_id)

    def refresh(self) -> None:
        self.run_method("refresh")


class DetailView(ui.element, component=JS_DIR / "pathifier_detail.js"):
    """Full-resolution map + linked charts for one item. Event: ``thumbnail``."""

    def __init__(self, *, item_id: int, style_url: str, color: str, needs_thumbnail: bool) -> None:
        super().__init__()
        self._props["itemId"] = item_id
        self._props["styleUrl"] = style_url
        self._props["color"] = color
        self._props["needsThumbnail"] = needs_thumbnail
