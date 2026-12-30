"""Account page: "Fotoorte korrigieren" - photos located by hand at one spot get their place on
the tour. A dry run lists every tour with its photos (thumbnail, time, how far it would move)
and a sketch (track, the shared spot, the new places); only the confirmed ones are written to
Immich, and every run can be undone. Logic: ``app/integrations/immich_geofix.py``."""

import math
from datetime import datetime

from nicegui import ui

from app.auth.users import User
from app.config import local_tz
from app.i18n import dec, late, tr
from app.integrations import immich_geofix as geofix
from app.integrations.immich_sync import get_immich_service
from app.ui import format as fmt

W, H, PAD = 320, 190, 12


def _clock(ts: float) -> str:
    return datetime.fromtimestamp(ts, local_tz()).strftime("%H:%M")


def _km(m: float) -> str:
    return dec(f"{m / 1000:.1f} km") if m >= 1000 else f"{m:.0f} m"


def sketch(tour: geofix.TourFix) -> str:
    """SVG: the track (green), the shared spot the photos have now (red ×) and their new places
    (orange, numbered by time). Only numbers go in - no text from outside."""
    pts = [*tour.track, *tour.spots, *((p.new_lat, p.new_lon) for p in tour.photos)]
    lat0 = sum(p[0] for p in pts) / len(pts)
    k = math.cos(math.radians(lat0))
    xs, ys = [p[1] * k for p in pts], [-p[0] for p in pts]
    x0, y0 = min(xs), min(ys)
    span = max(max(xs) - x0, max(ys) - y0, 1e-6)
    scale = min((W - 2 * PAD) / max(max(xs) - x0, 1e-9), (H - 2 * PAD) / max(max(ys) - y0, 1e-9))
    scale = min(scale, (W - 2 * PAD) / span * 4)  # a tiny tour does not fill the whole box

    def xy(lat: float, lon: float) -> tuple[float, float]:
        return PAD + (lon * k - x0) * scale, PAD + (-lat - y0) * scale

    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in (xy(*p) for p in tour.track))
    parts = [
        f'<svg viewBox="0 0 {W} {H}" width="100%" style="max-width:{W}px" '
        'xmlns="http://www.w3.org/2000/svg" role="img">',
        f'<rect width="{W}" height="{H}" rx="8" style="fill: var(--pf-soft)"/>',
        f'<polyline points="{line}" fill="none" stroke="#2F6B4F" stroke-width="2.5" '
        'stroke-linejoin="round" stroke-linecap="round"/>',
    ]
    photos = sorted(tour.photos, key=lambda p: p.taken_at)
    for p in photos:  # dashed: from the spot to the new place
        (ax, ay), (bx, by) = xy(p.old_lat, p.old_lon), xy(p.new_lat, p.new_lon)
        parts.append(f'<line x1="{ax:.1f}" y1="{ay:.1f}" x2="{bx:.1f}" y2="{by:.1f}" '
                     'stroke="#B4641A" stroke-dasharray="3 3" opacity=".6"/>')  # fmt: skip
    for n, p in enumerate(photos, 1):
        x, y = xy(p.new_lat, p.new_lon)
        parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="7" fill="#E08A2E" stroke="#fff"/>'
                     f'<text x="{x:.1f}" y="{y + 3.5:.1f}" font-size="9" text-anchor="middle" '
                     f'fill="#fff" font-family="Inter, sans-serif">{n}</text>')  # fmt: skip
    for lat, lon in tour.spots:
        x, y = xy(lat, lon)
        parts.append(f'<g stroke="#C62828" stroke-width="3" stroke-linecap="round">'
                     f'<line x1="{x - 6:.1f}" y1="{y - 6:.1f}" x2="{x + 6:.1f}" y2="{y + 6:.1f}"/>'
                     f'<line x1="{x - 6:.1f}" y1="{y + 6:.1f}" x2="{x + 6:.1f}" y2="{y - 6:.1f}"/>'
                     "</g>")  # fmt: skip
    parts.append("</svg>")
    return "".join(parts)


class GeofixCard:
    def __init__(self, user: User) -> None:
        self.user = user
        self.service = get_immich_service()
        self.tours: list[geofix.TourFix] = []
        self.chosen: dict[tuple[int, int], bool] = {}  # (tour, photo) -> write it
        self.busy = False
        with ui.card().classes("w-full p-5 gap-3").props("flat bordered").mark("geofix-card"):
            with ui.row().classes("w-full items-center gap-2 no-wrap"):
                ui.icon("edit_location_alt", size="sm", color="primary")
                ui.label(tr("Fotoorte korrigieren")).classes("text-lg font-medium")
            ui.label(
                tr(
                    "Für Kamerafotos ohne GPS, denen du in Immich von Hand einen Ort gegeben hast: "
                    "Liegen mehrere Fotos auf exakt demselben Punkt und wurden sie während einer "
                    "deiner Touren aufgenommen, setzt Pathifier jedes auf die Stelle der Strecke, "
                    "an der du zur Aufnahmezeit warst. Der Probelauf ändert nichts – du siehst "
                    "erst alle Touren und Fotos und bestätigst dann."
                )
            ).classes("text-sm pf-muted")
            with ui.row().classes("w-full justify-end"):
                self.run_button = (
                    ui.button(tr("Probelauf starten"), icon="manage_search", on_click=self._dry_run)
                    .props("no-caps outline")
                    .mark("geofix-dry-run")
                )
            self.result = ui.column().classes("w-full gap-3")
            self.past = ui.column().classes("w-full gap-1")
            self.dialog_host = ui.element("div")
        self._history()

    # ------------------------------------------------------------ dry run

    async def _dry_run(self) -> None:
        if self.busy:
            return
        self.busy = True
        self.run_button.disable()
        self.result.clear()
        with self.result, ui.row().classes("items-center gap-2"):
            ui.spinner(size="sm")
            ui.label(tr("Gleiche mit Immich ab und suche …")).classes("text-sm")
        try:
            self.tours = await geofix.dry_run(self.service, self.user.id)
        finally:
            self.busy = False
            self.run_button.enable()
        self.chosen = {(t.item_id, p.photo_id): True for t in self.tours for p in t.photos}
        self._show()

    def _show(self) -> None:
        self.result.clear()
        with self.result:
            if not self.tours:
                ui.label(tr("Keine Fotos gefunden, die korrigiert werden müssten.")).classes(
                    "text-sm"
                ).mark("geofix-none")
                return
            n = sum(len(t.photos) for t in self.tours)
            ui.label(
                tr(
                    "Probelauf: {0} Fotos in {1} Touren würden verschoben. Bisher ist nichts "
                    "geändert. Rotes ×: wo die Fotos jetzt liegen, orange: wo sie hinkämen "
                    "(nummeriert nach Aufnahmezeit).",
                    n,
                    len(self.tours),
                )
            ).classes("text-sm font-medium").mark("geofix-summary")
            for tour in self.tours:
                self._tour(tour)
            with ui.row().classes("w-full justify-end gap-2 items-center"):
                ui.button(tr("Verwerfen"), on_click=self._discard).props("flat no-caps")
                self.apply_button = (
                    ui.button(on_click=self._confirm).props("no-caps").mark("geofix-apply")
                )
            self._update_count()

    def _tour(self, tour: geofix.TourFix) -> None:
        photos = sorted(tour.photos, key=lambda p: p.taken_at)
        with (
            ui.column()
            .classes("w-full gap-2 p-3 rounded-borders")
            .style("border: 1px solid var(--pf-border)")
        ):
            with ui.row().classes("w-full items-center no-wrap gap-2"):
                box = ui.checkbox(value=True).mark("geofix-tour")
                with ui.column().classes("gap-0 min-w-0"):
                    ui.label(tour.name or tr("Ohne Titel")).classes("text-sm font-medium ellipsis")
                    spots = ", ".join(f"{lat:.5f}, {lon:.5f}" for lat, lon in tour.spots)
                    moved = [p.moved_m for p in photos]
                    ui.label(
                        tr(
                            "{0}, {1}–{2} · {3} Fotos jetzt bei {4} · verschoben um {5}–{6}",
                            fmt.date(tour.start),
                            _clock(tour.start),
                            _clock(tour.end),
                            len(photos),
                            spots,
                            _km(min(moved)),
                            _km(max(moved)),
                        )
                    ).classes("text-xs pf-muted")
            with (
                ui.expansion(tr("Fotos und Skizze ansehen"))
                .classes("w-full text-sm")
                .props("dense")
            ):
                ui.html(sketch(tour)).classes("w-full")
                checks = []
                with ui.row().classes("w-full gap-2"):
                    for n, p in enumerate(photos, 1):
                        with ui.column().classes("gap-0 items-center").style("width: 92px"):
                            ui.image(f"/api/immich/thumb/{p.photo_id}").props(
                                'loading="lazy" ratio=1 fit="cover"'
                            ).classes("w-full rounded-borders")
                            ui.label(f"{n} · {_clock(p.taken_at)}").classes("text-xs")
                            ui.label(f"→ {_km(p.moved_m)}").classes("text-xs pf-muted")
                            c = ui.checkbox(value=True).props("dense size=xs")
                            c.on_value_change(lambda e, key=(tour.item_id, p.photo_id):
                                              self._set(key, e.value))  # fmt: skip
                            checks.append(c)

            def whole(e, tour=tour, checks=checks) -> None:
                for p in tour.photos:
                    self.chosen[(tour.item_id, p.photo_id)] = e.value
                for c in checks:
                    c.set_value(e.value)
                self._update_count()

            box.on_value_change(whole)

    def _set(self, key: tuple[int, int], value: bool) -> None:
        self.chosen[key] = value
        self._update_count()

    def _selected(self) -> list[tuple[int, geofix.PhotoFix]]:
        return [(t.item_id, p) for t in self.tours for p in t.photos
                if self.chosen.get((t.item_id, p.photo_id))]  # fmt: skip

    def _update_count(self) -> None:
        n = len(self._selected())
        self.apply_button.text = tr("{0} Fotos in Immich speichern", n)
        self.apply_button.set_enabled(n > 0)

    def _discard(self) -> None:
        self.tours, self.chosen = [], {}
        self.result.clear()

    # ------------------------------------------------------------ apply / undo

    def _confirm(self) -> None:
        chosen = self._selected()
        if not chosen:
            return
        tours = len({t for t, _ in chosen})
        with self.dialog_host, ui.dialog() as dialog, ui.card().classes("w-[28rem] max-w-full"):
            ui.label(tr("Orte in Immich ändern?")).classes("text-lg font-medium")
            ui.label(
                tr(
                    "{0} Fotos aus {1} Touren bekommen in Immich ihren Ort auf der Strecke. "
                    "Pathifier merkt sich die alten Orte – der Lauf lässt sich unten rückgängig "
                    "machen. Fotos, deren Ort in Immich inzwischen anders ist, bleiben "
                    "unverändert.",
                    len(chosen),
                    tours,
                )
            ).classes("text-sm")
            with ui.row().classes("w-full justify-end"):
                ui.button(tr("Abbrechen"), on_click=dialog.close).props("flat no-caps")

                async def ok() -> None:
                    dialog.close()
                    await self._apply(chosen)

                ui.button(tr("Speichern"), on_click=ok).props("no-caps").mark("geofix-apply-ok")
        dialog.on("hide", dialog.delete)
        dialog.open()

    async def _apply(self, chosen: list[tuple[int, geofix.PhotoFix]]) -> None:
        self.busy = True
        self.run_button.disable()
        self.result.clear()
        with self.result, ui.row().classes("items-center gap-2"):
            ui.spinner(size="sm")
            status = ui.label(tr("Speichere in Immich …")).classes("text-sm")

        def progress(n: int, total: int) -> None:
            status.text = tr("Speichere in Immich … {0} von {1}", n, total)

        try:
            res = await geofix.apply(self.service, self.user.id, chosen, progress)
        finally:
            self.busy = False
            self.run_button.enable()
        self.tours, self.chosen = [], {}
        self._report(res, tr("gespeichert"))
        self._history()

    def _report(self, res: geofix.Result, verb: str) -> None:
        self.result.clear()
        text = tr("{0} Fotos {1}.", res.done, verb)
        if res.skipped:
            text += tr(
                " {0} übersprungen (in Immich inzwischen geändert oder gelöscht).",
                res.skipped,
            )
        if res.failed:
            text += tr(" {0} fehlgeschlagen.", res.failed)
        with self.result:
            ui.label(text).classes("text-sm").mark("geofix-result")
            if res.message:
                ui.label(f"⚠ {late(res.message)}").classes("text-sm text-negative")

    def _history(self) -> None:
        self.past.clear()
        runs = geofix.history(self.user.id)
        if not runs:
            return
        with self.past:
            ui.label(tr("Bisherige Korrekturen")).classes("text-sm font-medium mt-2")
            for run in runs:
                with ui.row().classes("w-full items-center justify-between no-wrap"):
                    ui.label(
                        tr(
                            "{0} · {1} Fotos in {2} Touren",
                            fmt.date_time(run.batch),
                            run.photos,
                            run.tours,
                        )
                    ).classes("text-sm")
                    if run.undone:
                        ui.label(tr("zurückgesetzt")).classes("text-xs pf-muted")
                    else:
                        ui.button(
                            tr("Rückgängig"), on_click=lambda run=run: self._confirm_undo(run)
                        ).props("flat dense no-caps").mark("geofix-undo")

    def _confirm_undo(self, run: geofix.Run) -> None:
        with self.dialog_host, ui.dialog() as dialog, ui.card().classes("w-[26rem] max-w-full"):
            ui.label(
                tr(
                    "Die {0} Fotos dieser Korrektur wieder an ihren alten Ort setzen? Fotos, die "
                    "du in Immich seitdem selbst verschoben hast, bleiben, wo sie sind.",
                    run.photos,
                )
            ).classes("text-sm")
            with ui.row().classes("w-full justify-end"):
                ui.button(tr("Abbrechen"), on_click=dialog.close).props("flat no-caps")

                async def ok() -> None:
                    dialog.close()
                    self.busy = True
                    self.run_button.disable()
                    try:
                        res = await geofix.undo(self.service, self.user.id, run.batch)
                    finally:
                        self.busy = False
                        self.run_button.enable()
                    self._report(res, tr("zurückgesetzt"))
                    self._history()

                ui.button(tr("Rückgängig machen"), on_click=ok).props("no-caps").mark(
                    "geofix-undo-ok"
                )
        dialog.on("hide", dialog.delete)
        dialog.open()
