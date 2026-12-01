from nicegui import ui

from app.ui.components.map import JS_DIR


class StatsView(ui.element, component=JS_DIR / "pathifier_stats.js"):
    """Dashboard, computed client-side from the overview data. Event: ``open`` ({id})."""

    def __init__(
        self, *, cache_key: str, smart_folders: list[dict], activities_url: str | None = None,
        default_loop: int | None = None,
    ) -> None:  # fmt: skip
        super().__init__()
        self._props["cacheKey"] = cache_key
        self._props["smartFolders"] = smart_folders
        if activities_url:  # Garmin's summaries: activities without a track count, too
            self._props["activitiesUrl"] = activities_url
        # fitness on the home loops (groups of similar tours with heart rate)
        self._props["loopsUrl"] = "/api/stats/loops"
        self._props["defaultLoop"] = default_loop  # event "default-loop" sets it

    def refresh(self) -> None:
        self.run_method("refresh")
