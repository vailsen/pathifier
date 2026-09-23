"""Who may see/change what. Owners have full access; groups get 'r' or 'rw' on folders
(inherited by everything below)."""

import hashlib
import sqlite3
from dataclasses import dataclass
from typing import Literal

Perm = Literal["owner", "rw", "r"]
_RANK = {"r": 1, "rw": 2, "owner": 3}


@dataclass(frozen=True)
class Share:
    owner_id: int
    owner_name: str
    folder: str  # '' = the whole library
    perm: Literal["r", "rw"]


def under(folder: str, rel: str) -> bool:
    """``rel`` is ``folder`` itself or inside it."""
    return folder == "" or rel == folder or rel.startswith(folder + "/")


def shares_for(conn: sqlite3.Connection, user_id: int) -> list[Share]:
    """Folders of *other* users this user can access (best permission per folder)."""
    rows = conn.execute(
        "SELECT a.owner_id, u.username, a.folder_path, MAX(a.perm) AS perm "
        "FROM folder_acl a JOIN group_members m ON m.group_id = a.group_id "
        "JOIN users u ON u.id = a.owner_id "
        "WHERE m.user_id = ? AND a.owner_id != ? AND u.is_active = 1 "
        "GROUP BY a.owner_id, a.folder_path ORDER BY u.username, a.folder_path",
        (user_id, user_id),
    ).fetchall()
    return [Share(r["owner_id"], r["username"], r["folder_path"], r["perm"]) for r in rows]


def share_roots(shares: list[Share]) -> list[Share]:
    """Shares not contained in another share of the same owner (tree roots)."""
    return [
        s
        for s in shares
        if not any(o is not s and o.owner_id == s.owner_id and under(o.folder, s.folder)
                   and o.folder != s.folder for o in shares)
    ]  # fmt: skip


def permission(shares: list[Share], user_id: int, owner_id: int, rel: str) -> Perm | None:
    if user_id == owner_id:
        return "owner"
    perms = [s.perm for s in shares if s.owner_id == owner_id and under(s.folder, rel)]
    return max(perms, key=lambda p: _RANK[p]) if perms else None


def permission_for(conn: sqlite3.Connection, user_id: int, owner_id: int, rel: str) -> Perm | None:
    if user_id == owner_id:
        return "owner"
    return permission(shares_for(conn, user_id), user_id, owner_id, rel)


def can_write(perm: Perm | None) -> bool:
    return perm in ("owner", "rw")


def scope_token(shares: list[Share]) -> str:
    """Changes whenever the set of visible folders changes -> clients reload fully."""
    raw = "|".join(f"{s.owner_id}:{s.folder}:{s.perm}" for s in sorted(shares, key=repr))
    return hashlib.sha1(raw.encode()).hexdigest()[:12]
