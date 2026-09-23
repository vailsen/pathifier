from pathlib import Path

from nicegui import ui

JS_DIR = Path(__file__).resolve().parents[2] / "static" / "js"


class OverviewMap(ui.element, component=JS_DIR / "pathifier_map.js"):
    """MapLibre overview incl. filters and result list (all client-side).

    Events: ``select`` ({id}), ``open`` ({id}), ``loaded`` ({total}),
    ``save-filter`` ({filter}) when the user wants to keep the current filter as smart folder.
    """

    def __init__(self, *, style_url: str, cache_key: str, photos_url: str = "") -> None:
        super().__init__()
        self._props["styleUrl"] = style_url
        self._props["cacheKey"] = cache_key
        self._props["photosUrl"] = photos_url  # empty: no Immich, no photo layer toggle

    def fly_to(self, item_id: int) -> None:
        self.run_method("select", item_id)

    def refresh(self) -> None:
        self.run_method("refresh")

    def reload_photos(self) -> None:
        """The Immich index changed; the browser revalidates the layer (a 304 if unchanged)."""
        self.run_method("reloadPhotos")

    def apply_filter(self, filter_: dict) -> None:
        """Apply a saved filter (smart folder); the map does the rest client-side."""
        self.run_method("setFilterState", filter_)


class DetailView(ui.element, component=JS_DIR / "pathifier_detail.js"):
    """Full-resolution map + linked charts for one item.

    Events: ``thumbnail`` (screenshot stored), ``photo`` ({id}: a photo marker was clicked).
    """

    def __init__(
        self, *, item_id: int, style_url: str, color: str, needs_thumbnail: bool,
        photos: list[dict] | None = None,
    ) -> None:  # fmt: skip
        super().__init__()
        self._props["photos"] = photos or []
        self._props["itemId"] = item_id
        self._props["styleUrl"] = style_url
        self._props["color"] = color
        self._props["needsThumbnail"] = needs_thumbnail
