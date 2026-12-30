"""User-maintained metadata: styles, visibility, notes, type overrides, smart folders, ACLs.

Every mutation checks the permission, bumps the revision, marks affected items as changed
(so overview deltas carry it) and notifies open pages.
"""

import json
import sqlite3
from dataclasses import dataclass

from app.auth.users import User
from app.db import Database
from app.i18n import tr
from app.library import dedup, repo
from app.library.access import Perm, can_write, item_permission, permission_for
from app.library.service import get_library_service
from app.library.styles import (
    Style,
    clear_hidden_below,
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
    if target.kind == "item":  # Garmin activities: private, or read-only via a shared link
        return item_permission(conn, user.id, int(target.ref))
    if target.kind == "file" and target.owner_id != user.id:
        row = conn.execute("SELECT source FROM files WHERE id = ?", (int(target.ref),)).fetchone()
        if row is None or row["source"] != "library":
            return None
    return permission_for(conn, user.id, target.owner_id, target.rel_path)


def _notify(owner_id: int, rev: int) -> None:
    get_library_service().changed.emit(owner_id, rev)


def update_style(db: Database, user: User, target: Target, style: Style) -> None:
    with db.transaction() as conn:
        if not can_write(_perm(conn, user, target)):
            raise Forbidden(tr("Stile darf nur ändern, wer Schreibrechte hat."))
        rev = repo.bump_revision(conn)
        set_style(conn, target.owner_id, target.kind, target.ref, style)
        touch_target(conn, target.owner_id, target.kind, target.ref, rev)
    _notify(target.owner_id, rev)


def update_hidden(db: Database, user: User, target: Target, hidden: bool | None) -> None:
    """Visibility is per viewer, so read access suffices."""
    with db.transaction() as conn:
        if _perm(conn, user, target) is None:
            raise Forbidden(tr("Kein Zugriff."))
        rev = repo.bump_revision(conn)
        if target.kind == "folder":
            clear_hidden_below(conn, user.id, target.owner_id, target.ref)
        set_hidden(conn, user.id, target.owner_id, target.kind, target.ref, hidden)
        touch_target(conn, target.owner_id, target.kind, target.ref, rev)
    _notify(target.owner_id, rev)


def _item_target(conn: sqlite3.Connection, item_id: int) -> Target:
    row = repo.get_item(conn, item_id)
    if row is None:
        raise Forbidden(tr("Element nicht gefunden."))
    return Target(row["owner_id"], "item", str(item_id), row["rel_path"])


def get_note(db: Database, item_id: int) -> str:
    with db.connect() as conn:
        row = conn.execute("SELECT markdown FROM notes WHERE item_id = ?", (item_id,)).fetchone()
    return row["markdown"] if row else ""


def update_note(db: Database, user: User, item_id: int, markdown: str) -> None:
    with db.transaction() as conn:
        target = _item_target(conn, item_id)
        if not can_write(_perm(conn, user, target)):
            raise Forbidden(tr("Notizen darf nur ändern, wer Schreibrechte hat."))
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
            raise Forbidden(tr("Den Typ darf nur ändern, wer Schreibrechte hat."))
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


def update_recorded(db: Database, user: User, item_id: int, recorded: bool | None) -> None:
    """Recorded activity (True) or planned route (False); ``None`` goes back to the parser's
    decision. Garmin twins are re-linked right away (planned routes have none)."""
    with db.transaction() as conn:
        target = _item_target(conn, item_id)
        if not can_write(_perm(conn, user, target)):
            raise Forbidden(tr("Das darf nur ändern, wer Schreibrechte hat."))
        rev = repo.bump_revision(conn)
        if recorded is None:
            conn.execute("DELETE FROM recorded_overrides WHERE item_id = ?", (item_id,))
        else:
            conn.execute(
                "INSERT INTO recorded_overrides (item_id, recorded) VALUES (?, ?) "
                "ON CONFLICT (item_id) DO UPDATE SET recorded = excluded.recorded",
                (item_id, int(recorded)),
            )
        touch_target(conn, target.owner_id, "item", str(item_id), rev)
        dedup.link_duplicates(conn, target.owner_id, rev)
    _notify(target.owner_id, rev)


def file_renamed(db: Database, owner_id: int, old: str, new: str) -> None:
    """A WebUI rename of a library file whose content changes too (title written into it):
    the index row follows, so the next scan updates the items in place (ids, notes, styles
    stay) instead of seeing one file vanish and another appear."""
    with db.transaction() as conn:
        conn.execute(
            "UPDATE files SET rel_path = ? WHERE owner_id = ? AND source = 'library' "
            "AND rel_path = ?",
            (new, owner_id, old),
        )


def folder_renamed(db: Database, owner_id: int, old: str, new: str) -> None:
    """Styles, visibility and shares follow a renamed/moved folder. Runs after the scan that
    indexed the new path, so the items there are touched again (the map gets the styles back)
    and the trees rebuild (the folder keeps its symbol)."""
    with db.transaction() as conn:
        relocate_folder_refs(conn, owner_id, old, new)
        rev = repo.bump_revision(conn)
        touch_target(conn, owner_id, "folder", new, rev)
    _notify(owner_id, rev)


def item_removed(db: Database, owner_id: int, file_id: int, idx: int) -> None:
    """Before the rescan after removing item ``idx`` from its file: drop its row and move the
    later items up one position, so their ids (notes, styles, types) stay with them."""
    with db.transaction() as conn:
        row = conn.execute(
            "SELECT id FROM items WHERE file_id = ? AND owner_id = ? AND idx_in_file = ?",
            (file_id, owner_id, idx),
        ).fetchone()
        if row is None:
            return
        for table in ("styles", "visibility"):
            conn.execute(f"DELETE FROM {table} WHERE owner_id = ? AND target_kind = 'item' "
                         "AND target_ref = ?", (owner_id, str(row[0])))  # fmt: skip
        rev = repo.bump_revision(conn)
        conn.execute("DELETE FROM items WHERE id = ?", (row[0],))
        # clients drop it with the next overview delta
        conn.execute("UPDATE item_tombstones SET deleted_rev = ? WHERE owner_id = ? "
                     "AND item_id = ?", (rev, owner_id, row[0]))  # fmt: skip
        conn.execute("UPDATE items SET updated_rev = ? WHERE file_id = ?", (rev, file_id))
        for (item_id,) in conn.execute(
            "SELECT id FROM items WHERE file_id = ? AND idx_in_file > ? ORDER BY idx_in_file",
            (file_id, idx),
        ).fetchall():
            conn.execute("UPDATE items SET idx_in_file = idx_in_file - 1 WHERE id = ?", (item_id,))
    _notify(owner_id, rev)


def folder_deleted(db: Database, owner_id: int, folder: str) -> None:
    with db.transaction() as conn:
        drop_folder_refs(conn, owner_id, folder)


def copy_metadata(
    db: Database, user: User, src_owner: int, dst_owner: int, pairs: list[tuple[str, str]]
) -> int:
    """After a copy (and the scan that indexed it): notes, type overrides and styles of the
    originals follow to the copies. Items are matched by their position in the file. Shares
    and per-viewer visibility are not copied (a copy starts private). Returns items updated."""
    done = 0
    with db.transaction() as conn:
        rev = repo.bump_revision(conn)
        for src_rel, dst_rel in pairs:
            src = conn.execute(
                "SELECT id FROM files WHERE owner_id = ? AND rel_path = ? AND source = 'library'",
                (src_owner, src_rel),
            ).fetchone()
            if src is None:  # a folder: its own folder-level style
                style = conn.execute(
                    "SELECT color, pattern, icon FROM styles WHERE owner_id = ? "
                    "AND target_kind = 'folder' AND target_ref = ?",
                    (src_owner, src_rel),
                ).fetchone()
                if style:
                    _put_style(conn, dst_owner, "folder", dst_rel, style)
                continue
            dst = conn.execute(
                "SELECT id FROM files WHERE owner_id = ? AND rel_path = ? AND source = 'library'",
                (dst_owner, dst_rel),
            ).fetchone()
            if dst is None:
                continue  # not indexed (e.g. unreadable): nothing to attach to
            style = conn.execute(
                "SELECT color, pattern, icon FROM styles WHERE owner_id = ? "
                "AND target_kind = 'file' AND target_ref = ?",
                (src_owner, str(src["id"])),
            ).fetchone()
            if style:
                _put_style(conn, dst_owner, "file", str(dst["id"]), style)
            new_items = {
                r["idx_in_file"]: r["id"]
                for r in conn.execute(
                    "SELECT id, idx_in_file FROM items WHERE file_id = ?", (dst["id"],)
                )
            }
            for it in conn.execute(
                "SELECT i.id, i.idx_in_file, n.markdown, o.type_id FROM items i "
                "LEFT JOIN notes n ON n.item_id = i.id "
                "LEFT JOIN type_overrides o ON o.item_id = i.id WHERE i.file_id = ?",
                (src["id"],),
            ).fetchall():
                new_id = new_items.get(it["idx_in_file"])
                if new_id is None:
                    continue
                if it["markdown"]:
                    conn.execute(
                        "INSERT INTO notes (item_id, markdown, updated_by) VALUES (?, ?, ?) "
                        "ON CONFLICT (item_id) DO UPDATE SET markdown = excluded.markdown",
                        (new_id, it["markdown"], user.id),
                    )
                if it["type_id"] is not None:
                    conn.execute(
                        "INSERT OR REPLACE INTO type_overrides (item_id, type_id) VALUES (?, ?)",
                        (new_id, it["type_id"]),
                    )
                style = conn.execute(
                    "SELECT color, pattern, icon FROM styles WHERE owner_id = ? "
                    "AND target_kind = 'item' AND target_ref = ?",
                    (src_owner, str(it["id"])),
                ).fetchone()
                if style:
                    _put_style(conn, dst_owner, "item", str(new_id), style)
                conn.execute("UPDATE items SET updated_rev = ? WHERE id = ?", (rev, new_id))
                done += 1
    return done


def _put_style(conn, owner_id: int, kind: str, ref: str, style) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO styles (owner_id, target_kind, target_ref, color, pattern, icon) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (owner_id, kind, ref, style["color"], style["pattern"], style["icon"]),
    )


# ------------------------------------------------------------------ smart folders


@dataclass(frozen=True)
class SmartFolder:
    id: int
    name: str
    icon: str
    filter: dict
    favorite: bool = False


def list_smart_folders(db: Database, user_id: int) -> list[SmartFolder]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT id, name, icon, filter_json, favorite FROM smart_folders WHERE owner_id = ? "
            "ORDER BY sort_order, name COLLATE NOCASE",
            (user_id,),
        ).fetchall()
    return [
        SmartFolder(
            r["id"], r["name"], r["icon"], json.loads(r["filter_json"]), bool(r["favorite"])
        )
        for r in rows
    ]


def save_smart_folder(db: Database, user_id: int, name: str, filter_: dict) -> int:
    name = name.strip()
    if not name:
        raise ValueError(tr("Bitte einen Namen angeben."))
    with db.connect() as conn:
        return conn.execute(
            "INSERT INTO smart_folders (owner_id, name, filter_json) VALUES (?, ?, ?) RETURNING id",
            (user_id, name[:80], json.dumps(filter_)),
        ).fetchone()[0]


def rename_smart_folder(db: Database, user_id: int, folder_id: int, name: str) -> None:
    if not name.strip():
        raise ValueError(tr("Bitte einen Namen angeben."))
    with db.connect() as conn:
        conn.execute(
            "UPDATE smart_folders SET name = ? WHERE id = ? AND owner_id = ?",
            (name.strip()[:80], folder_id, user_id),
        )


def set_smart_favorite(db: Database, user_id: int, folder_id: int, on: bool) -> None:
    with db.connect() as conn:
        conn.execute(
            "UPDATE smart_folders SET favorite = ? WHERE id = ? AND owner_id = ?",
            (int(on), folder_id, user_id),
        )


def delete_smart_folder(db: Database, user_id: int, folder_id: int) -> None:
    with db.connect() as conn:
        conn.execute(
            "DELETE FROM smart_folders WHERE id = ? AND owner_id = ?", (folder_id, user_id)
        )


# ------------------------------------------------------------------ sharing


@dataclass(frozen=True)
class ShareEntry:
    grantee_kind: str  # 'user' | 'group'
    grantee_id: int
    name: str
    perm: str


def list_shares(db: Database, owner_id: int, kind: str, ref: str) -> list[ShareEntry]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT s.grantee_kind, s.grantee_id, s.perm, "
            "CASE s.grantee_kind WHEN 'user' THEN u.username ELSE g.name END AS name "
            "FROM shares s LEFT JOIN users u ON s.grantee_kind = 'user' AND u.id = s.grantee_id "
            "LEFT JOIN groups g ON s.grantee_kind = 'group' AND g.id = s.grantee_id "
            "WHERE s.owner_id = ? AND s.target_kind = ? AND s.target_ref = ? "
            "ORDER BY s.grantee_kind DESC, name COLLATE NOCASE",
            (owner_id, kind, ref),
        ).fetchall()
    return [
        ShareEntry(r["grantee_kind"], r["grantee_id"], r["name"] or "?", r["perm"]) for r in rows
    ]


def shared_targets(db: Database, owner_id: int) -> set[tuple[str, str]]:
    """(kind, ref) of everything the owner shares - to mark it in their own tree."""
    with db.connect() as conn:
        return {
            (r[0], r[1])
            for r in conn.execute(
                "SELECT DISTINCT target_kind, target_ref FROM shares WHERE owner_id = ?",
                (owner_id,),
            )
        }


def set_share(
    db: Database,
    user: User,
    kind: str,
    ref: str,
    grantee_kind: str,
    grantee_id: int,
    perm: str | None,
) -> None:
    """Only the owner shares their files/folders. ``perm=None`` removes the share."""
    if kind not in ("folder", "file") or grantee_kind not in ("user", "group"):
        raise ValueError(tr("Ungültige Freigabe."))
    if grantee_kind == "user" and grantee_id == user.id:
        raise ValueError(tr("Mit sich selbst teilen ist nicht nötig."))
    with db.transaction() as conn:
        if kind == "file":
            row = conn.execute("SELECT owner_id FROM files WHERE id = ?", (int(ref),)).fetchone()
            if row is None or row["owner_id"] != user.id:
                raise Forbidden(tr("Nur eigene Dateien können freigegeben werden."))
        rev = repo.bump_revision(conn)
        if perm is None:
            conn.execute(
                "DELETE FROM shares WHERE owner_id = ? AND target_kind = ? AND target_ref = ? "
                "AND grantee_kind = ? AND grantee_id = ?",
                (user.id, kind, ref, grantee_kind, grantee_id),
            )
        else:
            if perm not in ("r", "rw"):
                raise ValueError(perm)
            conn.execute(
                "INSERT INTO shares (owner_id, target_kind, target_ref, grantee_kind, grantee_id, "
                "perm) VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (owner_id, target_kind, target_ref, "
                "grantee_kind, grantee_id) DO UPDATE SET perm = excluded.perm",
                (user.id, kind, ref, grantee_kind, grantee_id, perm),
            )
    _notify(user.id, rev)


def list_garmin_shares(db: Database, owner_id: int, item_id: int) -> list[ShareEntry]:
    """Who sees this Garmin activity (always read-only)."""
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT s.grantee_kind, s.grantee_id, "
            "CASE s.grantee_kind WHEN 'user' THEN u.username ELSE g.name END AS name "
            "FROM garmin_shares s "
            "LEFT JOIN users u ON s.grantee_kind = 'user' AND u.id = s.grantee_id "
            "LEFT JOIN groups g ON s.grantee_kind = 'group' AND g.id = s.grantee_id "
            "WHERE s.owner_id = ? AND s.item_id = ? "
            "ORDER BY s.grantee_kind DESC, name COLLATE NOCASE",
            (owner_id, item_id),
        ).fetchall()
    return [ShareEntry(r["grantee_kind"], r["grantee_id"], r["name"] or "?", "r") for r in rows]


def garmin_shared_items(db: Database, owner_id: int) -> set[int]:
    """The owner's Garmin activities shared directly - to mark them in the Garmin tree."""
    with db.connect() as conn:
        return {
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT item_id FROM garmin_shares WHERE owner_id = ?", (owner_id,)
            )
        }


def set_garmin_share(
    db: Database, user: User, item_ids: list[int], grantee_kind: str, grantee_id: int, on: bool
) -> None:
    """Share the owner's Garmin activities with a user or group (read-only), or stop it."""
    if grantee_kind not in ("user", "group"):
        raise ValueError(tr("Ungültige Freigabe."))
    if grantee_kind == "user" and grantee_id == user.id:
        raise ValueError(tr("Mit sich selbst teilen ist nicht nötig."))
    with db.transaction() as conn:
        for item_id in item_ids:
            row = conn.execute(
                "SELECT i.owner_id, f.source FROM items i JOIN files f ON f.id = i.file_id "
                "WHERE i.id = ?",
                (item_id,),
            ).fetchone()
            if row is None or row["owner_id"] != user.id or row["source"] != "garmin":
                raise Forbidden(tr("Nur eigene Garmin-Aktivitäten können freigegeben werden."))
        rev = repo.bump_revision(conn)
        for item_id in item_ids:
            if on:
                conn.execute(
                    "INSERT OR IGNORE INTO garmin_shares (owner_id, item_id, grantee_kind, "
                    "grantee_id) VALUES (?, ?, ?, ?)",
                    (user.id, item_id, grantee_kind, grantee_id),
                )
            else:
                conn.execute(
                    "DELETE FROM garmin_shares WHERE owner_id = ? AND item_id = ? "
                    "AND grantee_kind = ? AND grantee_id = ?",
                    (user.id, item_id, grantee_kind, grantee_id),
                )
            conn.execute("UPDATE items SET updated_rev = ? WHERE id = ?", (rev, item_id))
    _notify(user.id, rev)


# ------------------------------------------------------------------ series (Garmin, private)


def update_series(
    db: Database, user: User, series_id: int, *, hidden: bool | None = None, name: str | None = None
) -> None:
    """Hide/show a whole series at once, or rename it. Series are private to their owner."""
    with db.transaction() as conn:
        row = conn.execute("SELECT owner_id FROM series WHERE id = ?", (series_id,)).fetchone()
        if row is None or row["owner_id"] != user.id:
            raise Forbidden(tr("Serie nicht gefunden."))
        rev = repo.bump_revision(conn)
        if name is not None:
            if not name.strip():
                raise ValueError(tr("Bitte einen Namen angeben."))
            conn.execute("UPDATE series SET name = ? WHERE id = ?", (name.strip()[:80], series_id))
        if hidden is not None:
            conn.execute("UPDATE series SET hidden = ? WHERE id = ?", (int(hidden), series_id))
            conn.execute(
                "UPDATE items SET updated_rev = ? WHERE id IN "
                "(SELECT item_id FROM merged_members WHERE series_id = ?)",
                (rev, series_id),
            )
    _notify(user.id, rev)


def _own_group(conn: sqlite3.Connection, user: User, series_id: int) -> sqlite3.Row:
    row = conn.execute(
        "SELECT id, owner_id, merged_into FROM series WHERE id = ?", (series_id,)
    ).fetchone()
    if row is None or row["owner_id"] != user.id:
        raise Forbidden(tr("Gruppe nicht gefunden."))
    return row


def merge_series(db: Database, user: User, series_id: int, other_id: int) -> None:
    """Merge group ``other_id`` (with any parts merged into it) into ``series_id``, which keeps
    its name. Each part stays a group of its own underneath, so new tours of a part land in the
    merged group and the merge can be undone."""
    with db.transaction() as conn:
        keep, other = _own_group(conn, user, series_id), _own_group(conn, user, other_id)
        root = keep["merged_into"] or keep["id"]  # a part: merge into its group
        joining = other["merged_into"] or other["id"]
        if joining == root:
            raise ValueError(tr("Die Gruppen sind schon zusammengeführt."))
        rev = repo.bump_revision(conn)
        conn.execute(
            "UPDATE series SET merged_into = ? WHERE id = ? OR merged_into = ?",
            (root, joining, joining),
        )
        conn.execute("UPDATE series SET hidden = 0 WHERE merged_into = ?", (root,))
        conn.execute(
            "UPDATE items SET updated_rev = ? WHERE id IN "
            "(SELECT item_id FROM merged_members WHERE series_id = ?)",
            (rev, root),
        )
    _notify(user.id, rev)


def unmerge_series(db: Database, user: User, series_id: int) -> None:
    """Split a merged group into its parts again (each with its own name)."""
    with db.transaction() as conn:
        row = _own_group(conn, user, series_id)
        root = row["merged_into"] or row["id"]
        rev = repo.bump_revision(conn)
        conn.execute(
            "UPDATE items SET updated_rev = ? WHERE id IN "
            "(SELECT item_id FROM merged_members WHERE series_id = ?)",
            (rev, root),
        )
        conn.execute("UPDATE series SET merged_into = NULL WHERE merged_into = ?", (root,))
        # a merged group whose own tours left it (clustering) only held the parts
        conn.execute(
            "DELETE FROM series WHERE id = ? AND NOT EXISTS "
            "(SELECT 1 FROM series_members WHERE series_id = ?)",
            (root, root),
        )
    _notify(user.id, rev)


# ------------------------------------------------------------------ Garmin links


def link_garmin(db: Database, user: User, item_ids: list[int], folder: str) -> tuple[int, int]:
    """Show the user's Garmin activities in a library folder - as links, no copies.
    Returns (linked, skipped): skipped are activities with a library twin (the copy is in the
    library already), foreign ids and links that exist."""
    with db.transaction() as conn:
        if (
            folder
            and not conn.execute(
                "SELECT 1 FROM folders WHERE owner_id = ? AND rel_path = ?", (user.id, folder)
            ).fetchone()
        ):
            raise Forbidden(tr("Diesen Ordner gibt es nicht (mehr)."))
        ok = [
            r[0]
            for chunk in range(0, len(item_ids), 500)
            for r in conn.execute(
                "SELECT i.id FROM items i JOIN files f ON f.id = i.file_id "
                "WHERE i.owner_id = ? AND f.source = 'garmin' AND i.kind = 'track' "
                "AND NOT EXISTS (SELECT 1 FROM items d WHERE d.duplicate_of = i.id) "
                f"AND i.id IN ({','.join('?' for _ in item_ids[chunk : chunk + 500])})",
                (user.id, *item_ids[chunk : chunk + 500]),
            )
        ]
        rev = repo.bump_revision(conn)
        linked = 0
        for item_id in ok:
            linked += conn.execute(
                "INSERT OR IGNORE INTO garmin_links (owner_id, item_id, folder) VALUES (?, ?, ?)",
                (user.id, item_id, folder),
            ).rowcount
            conn.execute("UPDATE items SET updated_rev = ? WHERE id = ?", (rev, item_id))
    _notify(user.id, rev)
    return linked, len(item_ids) - linked


def library_copy(db: Database, user: User, garmin_item_id: int) -> tuple[str, str] | None:
    """(file, folder) of the user's library copy of a Garmin activity (its twin), if that
    file holds only this one track - the one that "Kopie durch Verknüpfung ersetzen" deletes.
    None if there is no such copy (or it shares its file with other tracks: never delete)."""
    with db.connect() as conn:
        row = conn.execute(
            "SELECT f.id, f.rel_path FROM items i JOIN files f ON f.id = i.file_id "
            "JOIN items g ON g.id = i.duplicate_of "
            "JOIN files gf ON gf.id = g.file_id AND gf.source = 'garmin' "
            "WHERE i.duplicate_of = ? AND i.owner_id = ? AND g.owner_id = ? "
            "AND f.source = 'library' ORDER BY i.id LIMIT 1",
            (garmin_item_id, user.id, user.id),
        ).fetchone()
        if row is None:
            return None
        n = conn.execute("SELECT count(*) FROM items WHERE file_id = ?", (row[0],)).fetchone()[0]
    if n != 1:
        return None
    rel = row[1]
    return rel, rel.rpartition("/")[0]


def unlink_garmin(db: Database, user: User, item_id: int, folder: str) -> None:
    with db.transaction() as conn:
        rev = repo.bump_revision(conn)
        conn.execute(
            "DELETE FROM garmin_links WHERE owner_id = ? AND item_id = ? AND folder = ?",
            (user.id, item_id, folder),
        )
        conn.execute("UPDATE items SET updated_rev = ? WHERE id = ?", (rev, item_id))
    _notify(user.id, rev)


def move_garmin_link(db: Database, user: User, item_id: int, old: str, new: str) -> None:
    """Drag a linked activity to another folder."""
    if old == new:
        return
    link_garmin(db, user, [item_id], new)
    unlink_garmin(db, user, item_id, old)


# ------------------------------------------------------------------ extracting from GPX files


def item_metadata(db: Database, owner_id: int, item_id: int) -> dict:
    """What the users keep on one item (style, per-viewer visibility, notes, type and
    planned/recorded overrides) - to carry it over when the item moves into a file of its own."""
    ref = str(item_id)
    with db.connect() as conn:
        return {
            "styles": [tuple(r) for r in conn.execute(
                "SELECT color, pattern, icon FROM styles WHERE owner_id = ? "
                "AND target_kind = 'item' AND target_ref = ?", (owner_id, ref))],
            "visibility": [tuple(r) for r in conn.execute(
                "SELECT user_id, hidden FROM visibility WHERE owner_id = ? "
                "AND target_kind = 'item' AND target_ref = ?", (owner_id, ref))],
            "notes": [tuple(r) for r in conn.execute(
                "SELECT markdown, updated_by, updated_at FROM notes WHERE item_id = ?",
                (item_id,))],
            "type": [tuple(r) for r in conn.execute(
                "SELECT type_id FROM type_overrides WHERE item_id = ?", (item_id,))],
            "recorded": [tuple(r) for r in conn.execute(
                "SELECT recorded FROM recorded_overrides WHERE item_id = ?", (item_id,))],
        }  # fmt: skip


def apply_item_metadata(db: Database, owner_id: int, rel_path: str, meta: dict) -> None:
    """After the scan that indexed the new single-item file ``rel_path``: its item gets
    ``meta`` (from ``item_metadata``)."""
    with db.transaction() as conn:
        row = conn.execute(
            "SELECT i.id FROM items i JOIN files f ON f.id = i.file_id WHERE f.owner_id = ? "
            "AND f.source = 'library' AND f.rel_path = ? ORDER BY i.idx_in_file LIMIT 1",
            (owner_id, rel_path),
        ).fetchone()
        if row is None:
            return
        item_id, ref = row[0], str(row[0])
        for color, pattern, icon in meta.get("styles", []):
            conn.execute(
                "INSERT OR REPLACE INTO styles (owner_id, target_kind, target_ref, color, pattern, "
                "icon) VALUES (?, 'item', ?, ?, ?, ?)",
                (owner_id, ref, color, pattern, icon))  # fmt: skip
        for user_id, hidden in meta.get("visibility", []):
            conn.execute(
                "INSERT OR REPLACE INTO visibility (user_id, owner_id, target_kind, target_ref, "
                "hidden) VALUES (?, ?, 'item', ?, ?)",
                (user_id, owner_id, ref, hidden))  # fmt: skip
        for markdown, by, at in meta.get("notes", []):
            conn.execute(
                "INSERT OR REPLACE INTO notes (item_id, markdown, updated_by, updated_at) "
                "VALUES (?, ?, ?, ?)", (item_id, markdown, by, at))  # fmt: skip
        for (type_id,) in meta.get("type", []):
            conn.execute("INSERT OR REPLACE INTO type_overrides (item_id, type_id) VALUES (?, ?)",
                         (item_id, type_id))  # fmt: skip
        for (recorded,) in meta.get("recorded", []):
            conn.execute(
                "INSERT OR REPLACE INTO recorded_overrides (item_id, recorded) VALUES (?, ?)",
                (item_id, recorded),
            )
        rev = repo.bump_revision(conn)
        conn.execute("UPDATE items SET updated_rev = ? WHERE id = ?", (rev, item_id))
    _notify(owner_id, rev)
