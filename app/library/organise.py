"""User-maintained metadata: styles, visibility, notes, type overrides, smart folders, ACLs.

Every mutation checks the permission, bumps the revision, marks affected items as changed
(so overview deltas carry it) and notifies open pages.
"""

import json
import sqlite3
from dataclasses import dataclass

from app.auth.users import User
from app.db import Database
from app.library import repo
from app.library.access import Perm, can_write, permission_for
from app.library.service import get_library_service
from app.library.styles import (
    Style,
    drop_folder_refs,
    relocate_folder_refs,
    set_hidden,
    set_style,
    touch_target,
)


class Forbidden(PermissionError):
    """The user lacks the needed permission; message is shown in the UI."""


@dataclass(frozen=True)
class Target:
    """A tree element. ref: folder path, file id or item id (depending on ``kind``)."""

    owner_id: int
    kind: str
    ref: str
    rel_path: str  # folder path or path of the (item's) file, for permission checks


def _perm(conn: sqlite3.Connection, user: User, target: Target) -> Perm | None:
    return permission_for(conn, user.id, target.owner_id, target.rel_path)


def _notify(owner_id: int, rev: int) -> None:
    get_library_service().changed.emit(owner_id, rev)


def update_style(db: Database, user: User, target: Target, style: Style) -> None:
    with db.transaction() as conn:
        if not can_write(_perm(conn, user, target)):
            raise Forbidden("Stile darf nur ändern, wer Schreibrechte hat.")
        rev = repo.bump_revision(conn)
        set_style(conn, target.owner_id, target.kind, target.ref, style)
        touch_target(conn, target.owner_id, target.kind, target.ref, rev)
    _notify(target.owner_id, rev)


def update_hidden(db: Database, user: User, target: Target, hidden: bool | None) -> None:
    """Visibility is per viewer, so read access suffices."""
    with db.transaction() as conn:
        if _perm(conn, user, target) is None:
            raise Forbidden("Kein Zugriff.")
        rev = repo.bump_revision(conn)
        set_hidden(conn, user.id, target.owner_id, target.kind, target.ref, hidden)
        touch_target(conn, target.owner_id, target.kind, target.ref, rev)
    _notify(target.owner_id, rev)


def _item_target(conn: sqlite3.Connection, item_id: int) -> Target:
    row = repo.get_item(conn, item_id)
    if row is None:
        raise Forbidden("Element nicht gefunden.")
    return Target(row["owner_id"], "item", str(item_id), row["rel_path"])


def get_note(db: Database, item_id: int) -> str:
    with db.connect() as conn:
        row = conn.execute("SELECT markdown FROM notes WHERE item_id = ?", (item_id,)).fetchone()
    return row["markdown"] if row else ""


def update_note(db: Database, user: User, item_id: int, markdown: str) -> None:
    with db.transaction() as conn:
        target = _item_target(conn, item_id)
        if not can_write(_perm(conn, user, target)):
            raise Forbidden("Notizen darf nur ändern, wer Schreibrechte hat.")
        if markdown.strip():
            conn.execute(
                "INSERT INTO notes (item_id, markdown, updated_by) VALUES (?, ?, ?) "
                "ON CONFLICT (item_id) DO UPDATE SET markdown = excluded.markdown, "
                "updated_by = excluded.updated_by, "
                "updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')",
                (item_id, markdown, user.id),
            )
        else:
            conn.execute("DELETE FROM notes WHERE item_id = ?", (item_id,))


def update_type(db: Database, user: User, item_id: int, type_key: str | None) -> None:
    """``None`` goes back to the type from the file."""
    with db.transaction() as conn:
        target = _item_target(conn, item_id)
        if not can_write(_perm(conn, user, target)):
            raise Forbidden("Den Typ darf nur ändern, wer Schreibrechte hat.")
        rev = repo.bump_revision(conn)
        if type_key is None:
            conn.execute("DELETE FROM type_overrides WHERE item_id = ?", (item_id,))
        else:
            type_id = repo.type_ids(conn)[type_key]
            conn.execute(
                "INSERT INTO type_overrides (item_id, type_id) VALUES (?, ?) "
                "ON CONFLICT (item_id) DO UPDATE SET type_id = excluded.type_id",
                (item_id, type_id),
            )
        touch_target(conn, target.owner_id, "item", str(item_id), rev)
    _notify(target.owner_id, rev)


def folder_renamed(db: Database, owner_id: int, old: str, new: str) -> None:
    with db.transaction() as conn:
        relocate_folder_refs(conn, owner_id, old, new)


def folder_deleted(db: Database, owner_id: int, folder: str) -> None:
    with db.transaction() as conn:
        drop_folder_refs(conn, owner_id, folder)


# ------------------------------------------------------------------ smart folders


@dataclass(frozen=True)
class SmartFolder:
    id: int
    name: str
    icon: str
    filter: dict


def list_smart_folders(db: Database, user_id: int) -> list[SmartFolder]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT id, name, icon, filter_json FROM smart_folders WHERE owner_id = ? "
            "ORDER BY sort_order, name COLLATE NOCASE",
            (user_id,),
        ).fetchall()
    return [SmartFolder(r["id"], r["name"], r["icon"], json.loads(r["filter_json"])) for r in rows]


def save_smart_folder(db: Database, user_id: int, name: str, filter_: dict) -> int:
    name = name.strip()
    if not name:
        raise ValueError("Bitte einen Namen angeben.")
    with db.connect() as conn:
        return conn.execute(
            "INSERT INTO smart_folders (owner_id, name, filter_json) VALUES (?, ?, ?) RETURNING id",
            (user_id, name[:80], json.dumps(filter_)),
        ).fetchone()[0]


def rename_smart_folder(db: Database, user_id: int, folder_id: int, name: str) -> None:
    if not name.strip():
        raise ValueError("Bitte einen Namen angeben.")
    with db.connect() as conn:
        conn.execute(
            "UPDATE smart_folders SET name = ? WHERE id = ? AND owner_id = ?",
            (name.strip()[:80], folder_id, user_id),
        )


def delete_smart_folder(db: Database, user_id: int, folder_id: int) -> None:
    with db.connect() as conn:
        conn.execute(
            "DELETE FROM smart_folders WHERE id = ? AND owner_id = ?", (folder_id, user_id)
        )


# ------------------------------------------------------------------ folder ACLs


@dataclass(frozen=True)
class AclEntry:
    group_id: int
    group_name: str
    perm: str


def list_acl(db: Database, owner_id: int, folder: str) -> list[AclEntry]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT a.group_id, g.name, a.perm FROM folder_acl a "
            "JOIN groups g ON g.id = a.group_id "
            "WHERE a.owner_id = ? AND a.folder_path = ? ORDER BY g.name",
            (owner_id, folder),
        ).fetchall()
    return [AclEntry(r["group_id"], r["name"], r["perm"]) for r in rows]


def set_acl(db: Database, user: User, folder: str, group_id: int, perm: str | None) -> None:
    """Only the owner shares their folders. ``perm=None`` removes the share."""
    with db.transaction() as conn:
        rev = repo.bump_revision(conn)
        if perm is None:
            conn.execute(
                "DELETE FROM folder_acl WHERE owner_id = ? AND folder_path = ? AND group_id = ?",
                (user.id, folder, group_id),
            )
        else:
            if perm not in ("r", "rw"):
                raise ValueError(perm)
            conn.execute(
                "INSERT INTO folder_acl (owner_id, folder_path, group_id, perm) "
                "VALUES (?, ?, ?, ?) ON CONFLICT (owner_id, folder_path, group_id) "
                "DO UPDATE SET perm = excluded.perm",
                (user.id, folder, group_id, perm),
            )
    _notify(user.id, rev)
