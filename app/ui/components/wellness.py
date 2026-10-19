from nicegui import ui

from app.ui.components.map import JS_DIR


class WellnessView(ui.element, component=JS_DIR / "pathifier_wellness.js"):
    """Garmin health widgets (values via /api/garmin/wellness). Events: ``widgets`` ({hidden}),
    ``smooth`` ({on, months}: moving average)."""

    def __init__(
        self, *, hidden: list[str], smooth: dict, activities_url: str | None = None
    ) -> None:
        super().__init__()
        self._props["hidden"] = hidden
        self._props["smooth"] = smooth
        if activities_url:  # Garmin's activity summaries: recovery after training
            self._props["activitiesUrl"] = activities_url
