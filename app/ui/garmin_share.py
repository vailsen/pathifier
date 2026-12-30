"""Share Garmin activities with users or groups - read-only, one by one (``garmin_shares``)."""

from nicegui import events, ui

from app.auth.groups import list_groups
from app.auth.users import User, list_users
from app.db import Database
from app.i18n import late, tr
from app.library import organise
from app.library.organise import Forbidden


def garmin_share_dialog(db: Database, user: User, item_ids: list[int], what: str) -> None:
    """``what``: shown in the text (the activity's name or "3 Aktivitäten")."""
    grantees: dict[str, str] = {}
    for u in list_users(db):
        if u.id != user.id and u.is_active:
            grantees[f"user:{u.id}"] = u.username
    for g in list_groups(db):
        grantees[f"group:{g.id}"] = tr("Gruppe: {0}", g.name)

    # under the layout: the panel that opens it re-renders its action bar
    with (
        ui.context.client.layout,
        ui.dialog() as dialog,
        ui.card().classes("w-full max-w-md p-5 gap-4"),
    ):
        ui.label(tr("Freigeben")).classes("text-lg font-medium")
        ui.label(
            tr(
                "„{0}“ für andere freigeben – nur zum Ansehen. Es erscheint bei ihnen unter "
                "„Geteilt“; deine übrigen Garmin-Daten bleiben privat.",
                what,
            )
        ).classes("text-sm pf-muted -mt-2")
        entries = ui.column().classes("w-full gap-1")

        def change(grantee: str, on: bool) -> bool:
            gkind, gid = grantee.split(":")
            try:
                organise.set_garmin_share(db, user, item_ids, gkind, int(gid), on)
            except (Forbidden, ValueError) as e:
                ui.notify(late(e), type="negative")
                return False
            render()
            return True

        def render() -> None:
            entries.clear()
            # several activities: everyone who sees at least one of them
            seen: dict[str, tuple[organise.ShareEntry, int]] = {}
            for item_id in item_ids:
                for sh in organise.list_garmin_shares(db, user.id, item_id):
                    key = f"{sh.grantee_kind}:{sh.grantee_id}"
                    seen[key] = (sh, seen.get(key, (sh, 0))[1] + 1)
            with entries:
                if not seen:
                    ui.label(tr("Noch nicht freigegeben.")).classes("text-sm pf-muted")
                for key, (sh, count) in seen.items():
                    with ui.row().classes("w-full items-center no-wrap gap-2"):
                        ui.icon("group" if sh.grantee_kind == "group" else "person", size="xs")
                        ui.label(sh.name).classes("flex-1 truncate")
                        if len(item_ids) > 1 and count < len(item_ids):
                            ui.label(tr("{0} von {1}", count, len(item_ids))).classes(
                                "text-xs pf-muted"
                            )
                        ui.button(icon="close", on_click=lambda k=key: change(k, False)).props(
                            "flat round dense size=sm"
                        ).classes("text-grey-8").tooltip(tr("Freigabe entfernen")).mark(
                            "garmin-share-remove"
                        )

        render()
        if grantees:

            def pick(e: events.ValueChangeEventArguments) -> None:
                if not e.value:
                    return
                if change(e.value, True):
                    ui.notify(
                        tr("Freigegeben für {0}.", grantees.get(e.value, "?")), type="positive"
                    )
                who.set_value(None)

            who = ui.select(grantees, label=tr("Freigeben für …"), with_input=True, on_change=pick)
            who.classes("w-full").mark("garmin-share-grantee")
        else:
            ui.label(tr("Es gibt noch keine anderen Benutzer.")).classes("text-sm pf-muted")
        with ui.row().classes("w-full justify-end"):
            ui.button(tr("Fertig"), on_click=dialog.close).props("flat").mark("garmin-share-done")
    dialog.on("hide", dialog.delete)
    dialog.open()
