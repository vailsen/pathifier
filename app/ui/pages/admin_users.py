import contextlib
from collections.abc import Callable

from nicegui import run, ui
from starlette.requests import Request
from starlette.responses import RedirectResponse

from app import user_removal
from app.auth import groups as groups_repo
from app.auth import session
from app.auth import users as users_repo
from app.auth.users import User, UserError
from app.config import get_settings
from app.db import get_db
from app.i18n import late, tr
from app.ui.layout import frame
from app.ui.menus import icon_item


def _still_admin() -> bool:
    """Re-check on every action: rights or the session may have changed while the page is open."""
    user = session.current_user()
    if user is None or not user.is_admin:
        ui.navigate.to("/login")
        return False
    return True


def _run_action(action: Callable[[], object], success: str, refresh: Callable[[], None]) -> None:
    if not _still_admin():
        return
    try:
        action()
    except UserError as e:
        ui.notify(late(e), type="negative")
        return
    ui.notify(success, type="positive")
    refresh()


def _confirm(message: str, confirm_label: str, on_confirm: Callable[[], None]) -> None:
    with ui.dialog() as dialog, ui.card().classes("p-5 gap-4 max-w-sm"):
        ui.label(message)
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button(tr("Abbrechen"), on_click=dialog.close).props("flat")

            def confirmed() -> None:
                dialog.close()
                on_confirm()

            ui.button(confirm_label, on_click=confirmed).props("color=negative")
    dialog.open()


def _password_dialog(target: User, refresh: Callable[[], None]) -> None:
    db = get_db()
    with ui.dialog() as dialog, ui.card().classes("p-5 gap-4 w-full max-w-sm"):
        ui.label(tr("Neues Passwort für {0}", target.username)).classes("text-lg font-medium")
        password = ui.input(tr("Neues Passwort"), password=True, password_toggle_button=True)
        password.props("autocomplete=new-password").classes("w-full")
        ui.label(tr("Bestehende Sitzungen des Benutzers werden beendet.")).classes(
            "text-sm pf-muted"
        )

        async def save() -> None:
            if not _still_admin():
                return
            try:
                await run.io_bound(users_repo.set_password, db, target.id, password.value)
            except UserError as e:
                ui.notify(late(e), type="negative")
                return
            dialog.close()
            ui.notify(tr("Passwort geändert."), type="positive")
            refresh()

        with ui.row().classes("w-full justify-end gap-2"):
            ui.button(tr("Abbrechen"), on_click=dialog.close).props("flat")
            ui.button(tr("Speichern"), on_click=save)
    dialog.open()


async def _reset_link_dialog(target: User) -> None:
    """A one-time link the admin hands over (no e-mail in the app)."""
    try:
        token = users_repo.create_reset_link(get_db(), target.id)
    except UserError as e:
        ui.notify(late(e), type="negative")
        return
    # the address as the browser sees it (behind the proxy the server may not know it)
    base = get_settings().public_url or ""
    with contextlib.suppress(TimeoutError):
        base = str(await ui.run_javascript("location.origin", timeout=5) or base)
    url = f"{base.rstrip('/')}/reset?token={token}"
    hours = users_repo.RESET_LINK_TTL_S // 3600
    # under the layout, not inside the (closing) menu that opened it
    with (
        ui.context.client.layout,
        ui.dialog() as dialog,
        ui.card().classes("w-full max-w-md p-5 gap-3"),
    ):
        ui.label(tr("Link zum Zurücksetzen für {0}", target.username)).classes(
            "text-lg font-medium"
        )
        ui.label(
            tr(
                "Gilt {0} Stunden und einmal. Gib ihn nur der Person selbst (z. B. per "
                "Nachricht); damit setzt sie ein neues Passwort. Ein älterer Link gilt nicht "
                "mehr.",
                hours,
            )
        ).classes("text-sm pf-muted")
        ui.input("Link", value=url).props("readonly").classes("w-full").mark("reset-link")
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button(tr("Kopieren"), icon="content_copy",
                      on_click=lambda: ui.clipboard.write(url)).props("flat")  # fmt: skip
            ui.button(tr("Fertig"), on_click=dialog.close)
    dialog.on("hide", dialog.delete)
    dialog.open()


def _size(n: int) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{n / 1e6:.0f} MB" if n >= 1e6 else "< 1 MB"


async def _delete_dialog(target: User, refresh: Callable[[], None]) -> None:
    """Delete a user with all their data - after showing what goes and typing the name."""
    db, settings = get_db(), get_settings()
    try:
        users_repo.check_deletable(db, target.id)
    except UserError as e:
        ui.notify(late(e), type="negative")
        return
    inv = await run.io_bound(user_removal.inventory, db, settings, target)
    # under the layout, not inside the (closing) menu that opened it
    with (
        ui.context.client.layout,
        ui.dialog() as dialog,
        ui.card().classes("w-full max-w-md p-5 gap-3"),
    ):
        ui.label(tr("„{0}“ und alle Daten löschen?", target.username)).classes(
            "text-lg font-medium"
        )
        with ui.column().classes("gap-1 text-sm"):
            ui.label(tr("• Bibliothek: {0} Dateien", inv.library_files))
            ui.label(tr("• Garmin: {0} Aktivitäten (und Gesundheitswerte)", inv.garmin_activities))
            ui.label(tr("• zusammen {0} auf der Festplatte", _size(inv.disk_bytes)))
            if inv.immich:
                ui.label(tr("• Immich-Verbindung und Foto-Index (die Fotos in Immich bleiben)"))
            if inv.shares:
                ui.label(tr("• {0} Freigaben an andere", inv.shares))
            ui.label(tr("• Notizen, Stile, Gruppen, Einstellungen, Zugangsdaten"))
        ui.label(
            tr(
                "Das lässt sich nicht rückgängig machen (nur aus einer Sicherung). Wird der "
                "Bibliotheksordner per Syncthing o. ä. synchronisiert, verschwinden die Dateien "
                "auch "
                "auf den anderen Geräten."
            )
        ).classes("text-sm text-negative")
        confirm = ui.input(tr("Zum Bestätigen „{0}“ eingeben", target.username)).classes("w-full")
        confirm.props("autocomplete=off").mark("delete-confirm")

        async def go() -> None:
            if (confirm.value or "").strip().lower() != target.username:
                ui.notify(tr("Der Name stimmt nicht."), type="warning")
                return
            button.props("loading")
            try:
                result = await user_removal.remove_user(db, settings, target.id)
            except UserError as e:
                ui.notify(late(e), type="negative")
                return
            finally:
                button.props(remove="loading")
            dialog.close()
            if result.problems:
                ui.notify(
                    tr(
                        "Benutzer gelöscht; {0} Dateien ließen sich nicht entfernen (siehe "
                        "System-Seite).",
                        len(result.problems),
                    ), type="warning", timeout=10000,
                )  # fmt: skip
            else:
                ui.notify(tr("Benutzer und Daten gelöscht."), type="positive")
            refresh()

        with ui.row().classes("w-full justify-end gap-2"):
            ui.button(tr("Abbrechen"), on_click=dialog.close).props("flat")
            button = ui.button(tr("Endgültig löschen"), on_click=go).props("color=negative")
            button.mark("delete-ok")
    dialog.on("hide", dialog.delete)
    dialog.open()


def _create_dialog(refresh: Callable[[], None]) -> None:
    db = get_db()
    with ui.dialog() as dialog, ui.card().classes("p-5 gap-4 w-full max-w-sm"):
        ui.label(tr("Neuer Benutzer")).classes("text-lg font-medium")
        username = ui.input(tr("Benutzername")).props("autocomplete=off").classes("w-full")
        username.mark("new-username")
        password = ui.input(tr("Passwort"), password=True, password_toggle_button=True)
        password.props("autocomplete=new-password").classes("w-full").mark("new-password")
        is_admin = ui.checkbox("Admin")

        async def save() -> None:
            if not _still_admin():
                return
            try:
                await run.io_bound(
                    lambda: users_repo.create_user(
                        db, username.value, password.value, is_admin=is_admin.value
                    )
                )
            except UserError as e:
                ui.notify(late(e), type="negative")
                return
            dialog.close()
            ui.notify(tr("Benutzer angelegt."), type="positive")
            refresh()

        with ui.row().classes("w-full justify-end gap-2"):
            ui.button(tr("Abbrechen"), on_click=dialog.close).props("flat")
            ui.button(tr("Anlegen"), on_click=save)
    dialog.open()


def _user_row(target: User, me: User, refresh: Callable[[], None]) -> None:
    db = get_db()
    is_me = target.id == me.id
    with ui.card().classes("w-full px-4 py-3").props("flat bordered"):
        with ui.row().classes("w-full items-center no-wrap gap-3"):
            ui.icon("person", size="sm").classes("pf-muted")
            with ui.column().classes("gap-0 min-w-0 flex-1"):
                with ui.row().classes("items-center gap-2"):
                    ui.label(target.username).classes("font-medium truncate")
                    if is_me:
                        ui.label(tr("(du)")).classes("text-sm pf-muted")
                with ui.row().classes("gap-1"):
                    if target.is_admin:
                        ui.badge("Admin").props("color=primary")
                    if not target.is_active:
                        ui.badge(tr("Deaktiviert")).props("color=grey-6")
                    ui.label(tr("seit {0}", target.created_at[:10])).classes("text-xs pf-muted")
            with ui.button(icon="more_vert").props("flat round").classes("text-grey-8"):
                with ui.menu():
                    icon_item(
                        tr("Passwort setzen"), "password", lambda: _password_dialog(target, refresh)
                    )
                    if not is_me and users_repo.has_password(db, target.id):
                        icon_item(
                            tr("Link zum Zurücksetzen"), "link", lambda: _reset_link_dialog(target)
                        ).mark(f"reset-link-{target.username}")
                    if not is_me:
                        icon_item(
                            tr("Admin-Recht entziehen")
                            if target.is_admin
                            else tr("Zum Admin machen"),
                            "remove_moderator" if target.is_admin else "admin_panel_settings",
                            lambda: _run_action(
                                lambda: users_repo.set_admin(db, target.id, not target.is_admin),
                                tr("Rechte geändert."),
                                refresh,
                            ),
                        )
                        icon_item(
                            tr("Deaktivieren") if target.is_active else tr("Aktivieren"),
                            "person_off" if target.is_active else "person",
                            lambda: _run_action(
                                lambda: users_repo.set_active(db, target.id, not target.is_active),
                                tr("Status geändert."),
                                refresh,
                            ),
                        )
                        ui.separator()
                        icon_item(
                            tr("Löschen …"),
                            "delete",
                            lambda: _delete_dialog(target, refresh),
                            negative=True,
                        ).mark(f"delete-{target.username}")


@ui.page("/admin/users", title="Benutzer · Pathifier")
def admin_users_page(request: Request) -> RedirectResponse | None:
    me = session.current_user()
    if me is None:
        return session.login_redirect(request)
    if not me.is_admin:
        return RedirectResponse("/", status_code=303)

    with frame(me, title=tr("Benutzerverwaltung")):
        with ui.column().classes("w-full max-w-2xl mx-auto gap-3 p-2 sm:p-4"):
            with ui.row().classes("w-full items-center"):
                ui.label(tr("Benutzer")).classes("text-2xl font-semibold")
                ui.space()
                ui.button(
                    tr("Neuer Benutzer"),
                    icon="person_add",
                    on_click=lambda: _create_dialog(user_list.refresh),
                )

            @ui.refreshable
            def user_list() -> None:
                for target in users_repo.list_users(get_db()):
                    _user_row(target, me, user_list.refresh)

            user_list()

            with ui.row().classes("w-full items-center mt-6"):
                ui.label(tr("Gruppen")).classes("text-2xl font-semibold")
                ui.space()
                new_group = (
                    ui.input(placeholder=tr("Neue Gruppe")).classes("w-48").mark("group-name")
                )

                def add_group() -> None:
                    if not _still_admin():
                        return
                    try:
                        groups_repo.create_group(get_db(), new_group.value or "")
                    except UserError as e:
                        ui.notify(late(e), type="negative")
                        return
                    new_group.value = ""
                    group_list.refresh()

                ui.button(icon="group_add", on_click=add_group).props("round").mark("group-add")
            ui.label(
                tr("Ordner werden an Gruppen freigegeben (in der Bibliothek über „Freigeben“).")
            ).classes("text-sm pf-muted -mt-2")

            @ui.refreshable
            def group_list() -> None:
                db = get_db()
                all_users = {u.id: u.username for u in users_repo.list_users(db)}
                groups = groups_repo.list_groups(db)
                if not groups:
                    ui.label(tr("Noch keine Gruppen.")).classes("text-sm pf-muted")
                for g in groups:
                    with ui.card().classes("w-full px-4 py-3").props("flat bordered"):
                        with ui.row().classes("w-full items-center no-wrap gap-3"):
                            ui.icon("group", size="sm").classes("pf-muted")
                            ui.label(g.name).classes("font-medium")
                            members = ui.select(
                                all_users, value=sorted(g.member_ids), multiple=True,
                                label=tr("Mitglieder"),
                                on_change=lambda e, gid=g.id: _set_members(gid, e.value),
                            ).props("use-chips dense").classes("flex-1 min-w-0")  # fmt: skip
                            members.mark(f"members-{g.name}")
                            ui.button(
                                icon="delete",
                                on_click=lambda gid=g.id, name=g.name: _confirm(
                                    tr("Gruppe „{0}“ löschen? Freigaben an sie entfallen.", name),
                                    tr("Löschen"),
                                    lambda: _delete_group(gid),
                                ),
                            ).props("flat round dense color=negative")

            def _set_members(group_id: int, user_ids: list[int]) -> None:
                if _still_admin():
                    groups_repo.set_members(get_db(), group_id, set(user_ids or []))

            def _delete_group(group_id: int) -> None:
                if _still_admin():
                    groups_repo.delete_group(get_db(), group_id)
                    group_list.refresh()

            group_list()
    return None
