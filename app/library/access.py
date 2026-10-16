"""Who may see/change what.

Every user has a private library. Owners share single files or folders (incl. everything
below) with users or groups, read-only ('r') or read/write ('rw').

Garmin data is private - except activities the owner linked into a shared library folder
(``garmin_links``) or shared one by one (``garmin_shares``, kind ``garmin``): both only for
reading.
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
    kind: Literal["folder", "file", "garmin"]
    path: str  # folder path ('' = whole library) or the file's current path
    file_id: int | None
    perm: Perm
    item_id: int | None = None  # kind 'garmin': the shared activity

    def covers(self, rel: str) -> bool:
        """Library paths only - a shared Garmin activity never covers a library path."""
        if self.kind == "garmin":
            return False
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


_GARMIN_SQL = """
SELECT DISTINCT s.owner_id, u.username, s.item_id, i.file_id, f.rel_path
FROM garmin_shares s
JOIN users u ON u.id = s.owner_id
JOIN items i ON i.id = s.item_id JOIN files f ON f.id = i.file_id AND f.source = 'garmin'
WHERE u.is_active = 1 AND {where}
ORDER BY u.username, i.start_time
"""

_TO_ME = (
    "s.owner_id != :me AND ((s.grantee_kind = 'user' AND s.grantee_id = :me) OR "
    "(s.grantee_kind = 'group' AND s.grantee_id IN "
    " (SELECT group_id FROM group_members WHERE user_id = :me)))"
)


def _garmin_shares(conn: sqlite3.Connection, where: str, me: int, perm: Perm) -> list[Share]:
    return [
        Share(
            r["owner_id"], r["username"], "garmin", r["rel_path"], r["file_id"], perm, r["item_id"]
        )
        for r in conn.execute(_GARMIN_SQL.format(where=where), {"me": me})
    ]


def shares_for(conn: sqlite3.Connection, user_id: int) -> list[Share]:
    """Files/folders/Garmin activities of *other* users this user can access (best permission
    per target)."""
    rows = conn.execute(_SHARE_SQL.format(where=_TO_ME), {"me": user_id}).fetchall()
    return _rows_to_shares(rows) + _garmin_shares(conn, _TO_ME, user_id, "r")


def outgoing_shares(conn: sqlite3.Connection, owner_id: int) -> list[Share]:
    """Everything this user shares with others (perm 'owner' from their point of view)."""
    rows = conn.execute(_SHARE_SQL.format(where="s.owner_id = :me"), {"me": owner_id}).fetchall()
    return _rows_to_shares(rows, perm="owner") + _garmin_shares(
        conn, "s.owner_id = :me", owner_id, "owner"
    )


def direct_items(shares: list[Share]) -> set[int]:
    """Garmin activities shared one by one (``garmin_shares``)."""
    return {s.item_id for s in shares if s.kind == "garmin" and s.item_id is not None}


def share_roots(shares: list[Share]) -> list[Share]:
    """Shares not contained in another share of the same owner (tree roots)."""
    return [
        s
        for s in shares
        if s.kind == "garmin" or not any(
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
        f"{s.owner_id}:{s.kind}:{_ref(s)}:{s.perm}"
        for s in sorted(shares, key=lambda s: (s.owner_id, s.kind, s.path))
    )
    return hashlib.sha1(raw.encode()).hexdigest()[:12]


def _ref(s: Share) -> object:
    return {"file": s.file_id, "garmin": s.item_id}.get(s.kind, s.path)


def linked_folders(conn: sqlite3.Connection, item_id: int) -> list[str]:
    return [r[0] for r in conn.execute(
        "SELECT folder FROM garmin_links WHERE item_id = ?", (item_id,))]  # fmt: skip


def item_permission(conn: sqlite3.Connection, user_id: int, item_id: int) -> Perm | None:
    """The user's permission on an item: library items by their file's path, Garmin
    activities only for their owner - or read-only when shared directly or through a share
    of a folder they are linked into."""
    row = conn.execute(
        "SELECT i.owner_id, f.source, f.rel_path FROM items i JOIN files f ON f.id = i.file_id "
        "WHERE i.id = ?",
        (item_id,),
    ).fetchone()
    if row is None:
        return None
    if row["owner_id"] == user_id:
        return "owner"
    if row["source"] == "library":
        return permission_for(conn, user_id, row["owner_id"], row["rel_path"])
    shares = shares_for(conn, user_id)
    if item_id in direct_items(shares):
        return "r"
    folders = linked_folders(conn, item_id)
    seen = any(permission(shares, user_id, row["owner_id"], f) for f in folders)
    return "r" if seen else None


def shared_links(conn: sqlite3.Connection, shares: list[Share]) -> dict[int, list[str]]:
    """Garmin item id -> the folders it is linked into that ``shares`` cover (other owners'
    activities a viewer sees through a folder share)."""
    out: dict[int, list[str]] = {}
    for owner in {s.owner_id for s in shares if s.kind == "folder"}:
        folders = [s.path for s in shares if s.owner_id == owner and s.kind == "folder"]
        for item_id, folder in conn.execute(
            "SELECT item_id, folder FROM garmin_links WHERE owner_id = ?", (owner,)
        ):
            if any(under(p, folder) for p in folders):
                out.setdefault(item_id, []).append(folder)
    return out
