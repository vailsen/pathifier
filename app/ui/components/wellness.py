from nicegui import ui

from app.ui.components.map import JS_DIR


class WellnessView(ui.element, component=JS_DIR / "pathifier_wellness.js"):
    """Garmin health widgets (values via /api/garmin/wellness). Event: ``widgets`` ({hidden})."""

    def __init__(self, *, hidden: list[str]) -> None:
        super().__init__()
        self._props["hidden"] = hidden
