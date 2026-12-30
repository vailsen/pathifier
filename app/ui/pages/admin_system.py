"""Admin: what the background work is doing and what went wrong (jobs, services per user,
file problems, recent warnings), plus backups. Refreshes itself every few seconds."""

import time
from datetime import datetime

from nicegui import background_tasks, ui
from starlette.requests import Request
from starlette.responses import RedirectResponse

from app.admin_status import SystemStatus, system_status
from app.auth import session
from app.backup import get_backup_service
from app.config import get_settings, local_tz
from app.db import get_db
from app.i18n import dec, late, thousands, tr
from app.jobs import Job
from app.library.service import get_library_service
from app.routing.service import get_routing_service
from app.ui.layout import frame

REFRESH_S = 5
STATE_LABELS = {
    "idle": "ok",
    "running": "läuft",
    "error": "Fehler",
    "auth_error": "Anmeldung nötig",
}


def _clock(ts: float) -> str:
    return datetime.fromtimestamp(ts, local_tz()).strftime(tr("%d.%m. %H:%M:%S"))


def _ago(ts: float | None) -> str:
    if not ts:
        return "–"
    s = max(0, time.time() - ts)
    if s < 90:
        return tr("gerade eben")
    if s < 5400:
        return tr("vor {0} min", round(s / 60))
    if s < 172800:
        return tr("vor {0} h", round(s / 3600))
    return tr("vor {0} Tagen", round(s / 86400))


def _iso_ts(iso: str | None) -> float | None:
    if not iso:
        return None
    try:
        return time.mktime(time.strptime(iso, "%Y-%m-%dT%H:%M:%SZ")) - time.timezone
    except ValueError:
        return None


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _problem_text(errors: int, conflicts: int) -> str:
    parts = []
    if errors:
        parts.append(_plural(errors, tr("Fehler"), tr("Fehler")))
    if conflicts:
        parts.append(_plural(conflicts, tr("Konflikt"), tr("Konflikte")))
    return ", ".join(parts)


def _size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else dec(f"{n:.1f} {unit}")
        n /= 1024
    return str(n)


def _duration(s: float) -> str:
    return dec(f"{s:.1f} s") if s < 60 else f"{int(s // 60)} min {int(s % 60):02d} s"


def _still_admin() -> bool:
    user = session.current_user()
    if user is None or not user.is_admin:
        ui.navigate.to("/login")
        return False
    return True


def _cell(text: str, cls: str = "") -> None:
    with ui.element("td").classes(cls):
        ui.label(text)


def _result(ok: bool | None) -> None:
    if ok is None:
        ui.spinner(size="xs")
    elif ok:
        ui.icon("check_circle", size="xs").classes("text-positive").tooltip(tr("erfolgreich"))
    else:
        ui.icon("error", size="xs").classes("text-negative").tooltip(tr("fehlgeschlagen"))


def _service(state: dict | None) -> None:
    with ui.element("td"):
        if state is None:
            ui.label("–").classes("pf-muted")
            return
        bad = state["state"] in ("error", "auth_error")
        with ui.row().classes("items-center gap-1 no-wrap"):
            ui.icon("error" if bad else "check_circle", size="xs").classes(
                "text-negative" if bad else "text-positive"
            )
            ui.label(f"{tr(STATE_LABELS.get(state['state'], state['state']))} · "
                     f"{_ago(_iso_ts(state['last_sync_at']))}")  # fmt: skip
        if bad and state["message"]:
            ui.label(late(state["message"])).classes("text-xs text-negative pf-wrap")


def _kpis(s: SystemStatus) -> None:
    settings = get_settings()
    newest = s.backups[0] if s.backups else None
    service = get_backup_service()
    backup_old = newest is None or (
        settings.backup_interval_s and time.time() - newest.mtime > 2 * settings.backup_interval_s
    )
    with ui.element("div").classes("pf-kpis pf-kpis--auto w-full"):
        for label, value, sub, warn in (
            (tr("Benutzer"), str(len(s.users)),
             tr("{0} aktiv", sum(u.is_active for u in s.users)), False),
            (tr("Dateien"), thousands(sum(u.files + u.garmin_files for u in s.users)),
             tr("{0} Einträge", thousands(s.items)), False),
            (tr("Dateiprobleme"), str(s.problem_count), tr("Fehler und Sync-Konflikte"),
             s.problem_count > 0),
            (tr("Datenbank"), _size(s.db_size), f"WAL {_size(s.wal_size)}", False),
            (tr("Letzte Sicherung"), _ago(newest.mtime) if newest else tr("keine"),
             late(service.last_error or "") or (_plural(len(s.backups), tr("Kopie"), tr("Kopien"))
                                    if newest else tr("noch nie gesichert")),
             bool(backup_old or service.last_error)),
            _routing_kpi(),
        ):  # fmt: skip
            with ui.element("div").classes("pf-kpi" + (" pf-kpi--warn" if warn else "")):
                ui.label(label).classes("pf-kpi-label")
                ui.label(value).classes("pf-kpi-value")
                ui.label(sub).classes("pf-kpi-sub")


def _routing_kpi() -> tuple[str, str, str, bool]:
    state, text = get_routing_service().status_line()
    value = {"off": tr("aus"), "ok": tr("bereit"), "error": tr("Fehler")}[state]
    return tr("Routenplaner"), value, text, state == "error"


def _jobs(s: SystemStatus, names: dict[int, str]) -> None:
    rows: list[Job] = [*reversed(s.running), *s.history]
    if not rows:
        ui.label(tr("Seit dem Start lief noch nichts.")).classes("text-sm pf-muted")
        return
    with (
        ui.element("div").classes("pf-table-wrap"),
        ui.element("table").classes("pf-table pf-table--text"),
    ):
        with ui.element("thead"), ui.element("tr"):
            for h in ("", "Start", "Job", tr("Benutzer"), tr("Dauer"), tr("Ergebnis")):
                with ui.element("th"):
                    ui.label(h)
        with ui.element("tbody"):
            for j in rows[:30]:
                with ui.element("tr"):
                    with ui.element("td"):
                        _result(j.ok if j.finished else None)
                    _cell(_clock(j.started))
                    _cell(late(j.label))
                    _cell(names.get(j.user_id, "–") if j.user_id else "–")
                    _cell(_duration(j.duration))
                    _cell(late(j.message or ""), "pf-wrap")


def _users(s: SystemStatus, rescan) -> None:
    with (
        ui.element("div").classes("pf-table-wrap"),
        ui.element("table").classes("pf-table pf-table--text"),
    ):
        with ui.element("thead"), ui.element("tr"):
            for h in (tr("Benutzer"), tr("Anmeldung"), tr("Dateien"), tr("Probleme"),
                      tr("Letzter Scan"), "Garmin", "Immich", ""):  # fmt: skip
                with ui.element("th"):
                    ui.label(h)
        with ui.element("tbody"):
            for u in s.users:
                with ui.element("tr"):
                    with ui.element("td"), ui.row().classes("items-center gap-1 no-wrap"):
                        ui.label(u.username).classes("font-medium")
                        if u.is_admin:
                            ui.badge("Admin").props("outline color=primary")
                        if u.auth_source != "local":
                            ui.badge("SSO").props("outline color=grey-7")
                        if not u.is_active:
                            ui.badge(tr("inaktiv")).props("color=grey-6")
                    _cell(_ago(_iso_ts(u.last_login_at)))
                    _cell(
                        f"{u.files} + {u.garmin_files} Garmin" if u.garmin_files else str(u.files)
                    )
                    _cell(_problem_text(u.errors, u.conflicts) or "–",
                          "text-negative" if u.errors or u.conflicts else "pf-muted")  # fmt: skip
                    with ui.element("td"), ui.row().classes("items-center gap-1 no-wrap"):
                        if u.scanning:
                            ui.spinner(size="xs")
                            ui.label(tr("läuft"))
                        elif u.last_scan:
                            _result(u.last_scan.ok)
                            ui.label(_ago(u.last_scan.finished)).tooltip(
                                late(u.last_scan.message or "")
                            )
                        else:
                            ui.label("–").classes("pf-muted")
                    _service(u.garmin)
                    _service(u.immich)
                    with ui.element("td"):
                        ui.button(icon="sync", on_click=lambda _, uid=u.id: rescan(uid)).props(
                            "flat round dense size=sm"
                        ).tooltip(tr("Neu einlesen")).mark(f"rescan-{u.username}")


def _problems(s: SystemStatus) -> None:
    if not s.problems:
        ui.label(tr("Keine – alle Dateien wurden gelesen.")).classes("text-sm pf-muted")
        return
    with (
        ui.element("div").classes("pf-table-wrap"),
        ui.element("table").classes("pf-table pf-table--text"),
    ):
        with ui.element("thead"), ui.element("tr"):
            for h in (tr("Benutzer"), tr("Datei"), tr("Art"), tr("Meldung")):
                with ui.element("th"):
                    ui.label(h)
        with ui.element("tbody"):
            for p in s.problems:
                with ui.element("tr"):
                    _cell(p.username)
                    _cell(("Garmin: " if p.source == "garmin" else "") + p.rel_path, "pf-wrap")
                    _cell(tr("Sync-Konflikt") if p.status == "conflict" else tr("Fehler"))
                    _cell(late(p.error or ""), "pf-wrap pf-muted")
    if s.problem_count > len(s.problems):
        ui.label(tr("… und {0} weitere", s.problem_count - len(s.problems))).classes(
            "text-sm pf-muted"
        )


def _log(s: SystemStatus) -> None:
    if not s.log:
        ui.label(tr("Keine Warnungen seit dem Start.")).classes("text-sm pf-muted")
        return
    with ui.column().classes("w-full gap-1 pf-log"):
        for line in s.log:
            with ui.row().classes("w-full no-wrap gap-2 items-start"):
                ui.label(_clock(line.time)).classes("pf-muted shrink-0")
                ui.label(line.level).classes(
                    "shrink-0 "
                    + ("text-negative" if line.level in ("ERROR", "CRITICAL") else "text-warning")
                )
                ui.label(line.message).classes("pf-wrap")


@ui.page("/admin/system", title="System · Pathifier")
def admin_system_page(request: Request) -> RedirectResponse | None:
    me = session.current_user()
    if me is None:
        return session.login_redirect(request)
    if not me.is_admin:
        return RedirectResponse("/", status_code=303)
    library = get_library_service()

    def load() -> SystemStatus:
        scanning = {uid for uid, st in library.status.items() if st.running}
        return system_status(get_db(), get_settings(), scanning)

    def rescan(user_id: int) -> None:
        if _still_admin():
            library.request_scan(user_id)
            ui.notify(tr("Einlesen gestartet."))
            refresh()

    def rescan_all() -> None:
        if _still_admin():
            background_tasks.create(library.scan_all(), name="scan-all")
            ui.notify(tr("Alle Bibliotheken werden neu eingelesen."))

    async def backup_now() -> None:
        if not _still_admin():
            return
        f = await get_backup_service().run()
        if f is None:
            ui.notify(
                tr("Sicherung fehlgeschlagen: {0}", late(get_backup_service().last_error or "")),
                type="negative",
            )
        else:
            ui.notify(tr("Gesichert: {0}", f.path.name), type="positive")
        refresh()

    @ui.refreshable
    def content() -> None:
        s = load()
        names = {u.id: u.username for u in s.users}
        _kpis(s)
        with ui.element("section").classes("pf-card w-full"):
            ui.label("Jobs").classes("pf-section-title q-mb-sm")
            _jobs(s, names)
        with ui.element("section").classes("pf-card w-full"):
            ui.label(tr("Benutzer und Dienste")).classes("pf-section-title q-mb-sm")
            _users(s, rescan)
        with ui.element("section").classes("pf-card w-full"):
            ui.label(tr("Dateiprobleme ({0})", s.problem_count)).classes("pf-section-title q-mb-sm")
            _problems(s)
        with ui.element("section").classes("pf-card w-full"):
            ui.label(tr("Warnungen und Fehler im Protokoll")).classes("pf-section-title q-mb-sm")
            _log(s)

    def refresh() -> None:
        content.refresh()

    with frame(me, title="System"):
        with ui.column().classes("w-full max-w-6xl mx-auto gap-4 p-2 sm:p-4").mark("system"):
            with ui.row().classes("w-full items-center gap-2"):
                ui.label("System").classes("text-2xl font-semibold")
                ui.space()
                ui.button(tr("Alle neu einlesen"), icon="sync", on_click=rescan_all).props(
                    "flat no-caps"
                ).mark("rescan-all")
                ui.button(tr("Jetzt sichern"), icon="backup", on_click=backup_now).props(
                    "no-caps"
                ).mark("backup-now")
            content()
            ui.timer(REFRESH_S, refresh)
    return None
