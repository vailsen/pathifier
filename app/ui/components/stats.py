from nicegui import ui

from app.ui.components.map import JS_DIR


class StatsView(ui.element, component=JS_DIR / "pathifier_stats.js"):
    """Dashboard, computed client-side from the overview data. Event: ``open`` ({id})."""

    def __init__(self, *, cache_key: str, smart_folders: list[dict]) -> None:
        super().__init__()
        self._props["cacheKey"] = cache_key
        self._props["smartFolders"] = smart_folders

    def refresh(self) -> None:
        self.run_method("refresh")
