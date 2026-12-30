"""Equipment from Garmin (app/integrations/garmin_gear.py) in the details: icon, name, what it
is and how far it has gone with the user."""

from nicegui import ui

from app.i18n import tr
from app.ui import format as fmt


def gear_rows(gear: list[dict]) -> None:
    for g in gear:
        row = ui.row().classes("items-center gap-2 no-wrap text-sm pf-gear-row").mark("detail-gear")
        if g["retired"]:
            row.classes("pf-gear-row--retired")
        with row:
            ui.icon(f"img:/static/icons/gear-{g['icon']}.svg", size="22px").classes("pf-gear-icon")
            ui.label(g["name"]).classes("font-medium")
            parts = [g["label"]] + ([tr("„{0}“", g["nickname"])] if g.get("nickname") else [])
            parts.append(tr("insgesamt {0}", fmt.number(g["km"], "km")))
            if g["retired"]:
                parts.append(tr("ausgemustert"))
            ui.label(" · ".join(parts)).classes("pf-muted text-xs")
