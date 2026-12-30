"""Download a track: as GPX (with heart rate, cadence, power) or as a Garmin FIT course."""

from nicegui import ui

from app.i18n import tr


def download_dialog(item_id: int) -> None:
    with (
        ui.context.client.layout,
        ui.dialog() as dialog,
        ui.card().classes("w-full max-w-sm p-5 gap-3"),
    ):
        ui.label(tr("Herunterladen als …")).classes("text-lg font-medium")

        def get(url: str) -> None:
            dialog.close()
            ui.download.from_url(url)

        with ui.column().classes("w-full gap-2"):
            ui.button(
                "GPX", icon="description", on_click=lambda: get(f"/api/export/gpx/{item_id}")
            ).props("outline no-caps align=left").classes("w-full").mark("download-gpx")
            ui.label(tr(
                "Für andere Apps (Locus, Komoot …), mit Puls, Trittfrequenz und Leistung."))\
                .classes("text-xs pf-muted -mt-1")  # fmt: skip
            ui.button(
                tr("Garmin-Strecke (FIT)"),
                icon="route",
                on_click=lambda: get(f"/api/export/course/{item_id}"),
            ).props("outline no-caps align=left").classes("w-full").mark("download-fit")
            ui.label(tr("FIT-Course für Garmin-Geräte (Ordner NewFiles) oder Garmin Connect."))\
                .classes("text-xs pf-muted -mt-1")  # fmt: skip
        with ui.row().classes("w-full justify-end"):
            ui.button(tr("Abbrechen"), on_click=dialog.close).props("flat")
    dialog.on("hide", dialog.delete)
    dialog.open()
