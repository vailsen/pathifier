"""Groups (admin-managed); folders are shared with groups, not with single users."""

import sqlite3
from dataclasses import dataclass

from app.auth.users import UserError
from app.db import Database
from app.i18n import tr


@dataclass(frozen=True)
class Group:
    id: int
    name: str
    member_ids: frozenset[int]


def list_groups(db: Database) -> list[Group]:
    with db.connect() as conn:
        groups = conn.execute("SELECT id, name FROM groups ORDER BY name COLLATE NOCASE").fetchall()
        members: dict[int, set[int]] = {}
        for r in conn.execute("SELECT group_id, user_id FROM group_members"):
            members.setdefault(r["group_id"], set()).add(r["user_id"])
    return [Group(g["id"], g["name"], frozenset(members.get(g["id"], ()))) for g in groups]


def create_group(db: Database, name: str) -> int:
    name = name.strip()
    if not name or len(name) > 60:
        raise UserError(tr("Gruppenname: 1–60 Zeichen."))
    try:
        with db.connect() as conn:
            return conn.execute(
                "INSERT INTO groups (name) VALUES (?) RETURNING id", (name,)
            ).fetchone()[0]
    except sqlite3.IntegrityError as e:
        raise UserError(tr("Die Gruppe „{0}“ gibt es schon.", name)) from e


def delete_group(db: Database, group_id: int) -> None:
    with db.transaction() as conn:
        conn.execute("DELETE FROM groups WHERE id = ?", (group_id,))
        conn.execute("UPDATE revision SET value = value + 1 WHERE id = 1")  # scopes change


def set_members(db: Database, group_id: int, user_ids: set[int]) -> None:
    with db.transaction() as conn:
        conn.execute("DELETE FROM group_members WHERE group_id = ?", (group_id,))
        conn.executemany(
            "INSERT INTO group_members (group_id, user_id) VALUES (?, ?)",
            [(group_id, u) for u in sorted(user_ids)],
        )
        conn.execute("UPDATE revision SET value = value + 1 WHERE id = 1")
