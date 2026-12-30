"""Number formats shared by the planner's server-side lists (same as pathifier_plangeo.js)."""

from app.i18n import dec


def fmt_km(m: float | None) -> str:
    if m is None:
        return "–"
    if m < 1000:
        return f"{round(m)} m"
    return dec(f"{m / 1000:.{2 if m < 10000 else 1}f} km")
