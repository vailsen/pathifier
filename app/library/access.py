"""Who may see/change what.

Every user has a private library. Owners share single files or folders (incl. everything
below) with users or groups, read-only ('r') or read/write ('rw').
"""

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
    kind: Literal["folder", "file"]
    path: str  # folder path ('' = whole library) or the file's current path
    file_id: int | None
    perm: Perm

    def covers(self, rel: str) -> bool:
        return rel == self.path if self.kind == "file" else under(self.path, rel)


def under(folder: str, rel: str) -> bool:
    """``rel`` is ``folder`` itself or inside it."""
    return folder == "" or rel == folder or rel.startswith(folder + "/")


_SHARE_SQL = """
SELECT s.owner_id, u.username, s.target_kind, s.target_ref, f.rel_path AS file_path,
       MAX(s.perm) AS perm
FROM shares s
JOIN users u ON u.id = s.owner_id
LEFT JOIN files f ON s.target_kind = 'file' AND f.id = CAST(s.target_ref AS INTEGER)
WHERE u.is_active = 1 AND {where}
GROUP BY s.owner_id, s.target_kind, s.target_ref
ORDER BY u.username, s.target_kind DESC, COALESCE(f.rel_path, s.target_ref)
"""


def _rows_to_shares(rows: list[sqlite3.Row], perm: Perm | None = None) -> list[Share]:
    out = []
    for r in rows:
        if r["target_kind"] == "file":
            if r["file_path"] is None:
                continue  # file is gone (the cleanup trigger removes the row with the file)
            out.append(Share(r["owner_id"], r["username"], "file", r["file_path"],
                             int(r["target_ref"]), perm or r["perm"]))  # fmt: skip
        else:
            out.append(Share(r["owner_id"], r["username"], "folder", r["target_ref"], None,
                             perm or r["perm"]))  # fmt: skip
    return out


def shares_for(conn: sqlite3.Connection, user_id: int) -> list[Share]:
    """Files/folders of *other* users this user can access (best permission per target)."""
    where = (
        "s.owner_id != :me AND ((s.grantee_kind = 'user' AND s.grantee_id = :me) OR "
        "(s.grantee_kind = 'group' AND s.grantee_id IN "
        " (SELECT group_id FROM group_members WHERE user_id = :me)))"
    )
    return _rows_to_shares(conn.execute(_SHARE_SQL.format(where=where), {"me": user_id}).fetchall())


def outgoing_shares(conn: sqlite3.Connection, owner_id: int) -> list[Share]:
    """Everything this user shares with others (perm 'owner' from their point of view)."""
    rows = conn.execute(_SHARE_SQL.format(where="s.owner_id = :me"), {"me": owner_id}).fetchall()
    return _rows_to_shares(rows, perm="owner")


def share_roots(shares: list[Share]) -> list[Share]:
    """Shares not contained in another share of the same owner (tree roots)."""
    return [
        s
        for s in shares
        if not any(
            o is not s and o.owner_id == s.owner_id and o.kind == "folder"
            and under(o.path, s.path) and (o.path != s.path or s.kind == "file")
            for o in shares
        )
    ]  # fmt: skip


def permission(shares: list[Share], user_id: int, owner_id: int, rel: str) -> Perm | None:
    if user_id == owner_id:
        return "owner"
    perms = [s.perm for s in shares if s.owner_id == owner_id and s.covers(rel)]
    return max(perms, key=lambda p: _RANK[p]) if perms else None


def permission_for(conn: sqlite3.Connection, user_id: int, owner_id: int, rel: str) -> Perm | None:
    if user_id == owner_id:
        return "owner"
    return permission(shares_for(conn, user_id), user_id, owner_id, rel)


def can_write(perm: Perm | None) -> bool:
    return perm in ("owner", "rw")


def scope_token(shares: list[Share]) -> str:
    """Changes whenever the set of visible shares changes -> clients reload fully."""
    raw = "|".join(
        f"{s.owner_id}:{s.kind}:{s.file_id if s.kind == 'file' else s.path}:{s.perm}"
        for s in sorted(shares, key=lambda s: (s.owner_id, s.kind, s.path))
    )
    return hashlib.sha1(raw.encode()).hexdigest()[:12]
