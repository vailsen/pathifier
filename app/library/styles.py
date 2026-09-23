"""Style cascade (folder -> subfolder -> file -> item) and per-viewer visibility.

Both are evaluated on the fly: the overview payload is built once per revision and the tree
only for open pages, so there is nothing to keep in sync.
"""

import sqlite3
from dataclasses import dataclass, replace

from app.library.paths import parent_of

PATTERNS = ("solid", "dash", "dot")
# outdoor palette for the picker; no violet (see CLAUDE.md design rules)
PALETTE = ["#C2410C", "#DC2626", "#B45309", "#CA8A04", "#2F6B4F", "#15803D", "#0F766E",
           "#0E7490", "#1D4ED8", "#475569", "#78350F", "#111827"]  # fmt: skip


@dataclass(frozen=True)
class Style:
    color: str | None = None
    pattern: str | None = None
    icon: str | None = None

    def over(self, base: "Style") -> "Style":
        """This style's set fields on top of ``base``."""
        return replace(
            base,
            **{k: v for k, v in (("color", self.color), ("pattern", self.pattern),
                                 ("icon", self.icon)) if v is not None},
        )  # fmt: skip


EMPTY = Style()
Key = tuple[str, str]  # (target_kind, target_ref)


def load_styles(conn: sqlite3.Connection, owner_ids: set[int]) -> dict[int, dict[Key, Style]]:
    out: dict[int, dict[Key, Style]] = {o: {} for o in owner_ids}
    if not owner_ids:
        return out
    marks = ",".join("?" for _ in owner_ids)
    for r in conn.execute(
        f"SELECT owner_id, target_kind, target_ref, color, pattern, icon FROM styles "
        f"WHERE owner_id IN ({marks})",
        tuple(owner_ids),
    ):
        out[r["owner_id"]][(r["target_kind"], r["target_ref"])] = Style(
            r["color"], r["pattern"], r["icon"]
        )
    return out


def load_visibility(conn: sqlite3.Connection, user_id: int) -> dict[tuple[int, str, str], bool]:
    return {
        (r["owner_id"], r["target_kind"], r["target_ref"]): bool(r["hidden"])
        for r in conn.execute(
            "SELECT owner_id, target_kind, target_ref, hidden FROM visibility WHERE user_id = ?",
            (user_id,),
        )
    }


def _folder_chain(rel_path: str) -> list[str]:
    """'a/b/c.gpx' -> ['', 'a', 'a/b'] (root first)."""
    chain, folder = [], parent_of(rel_path)
    while True:
        chain.append(folder)
        if folder == "":
            break
        folder = parent_of(folder)
    return chain[::-1]


class Resolver:
    """Effective style/visibility with per-folder memoization (thousands of items per call)."""

    def __init__(
        self, styles: dict[int, dict[Key, Style]], visibility: dict[tuple[int, str, str], bool]
    ):
        self.styles = styles
        self.visibility = visibility
        self._folder_style: dict[tuple[int, str], Style] = {}
        self._folder_hidden: dict[tuple[int, str], bool] = {}

    def folder_style(self, owner: int, folder: str) -> Style:
        key = (owner, folder)
        if key not in self._folder_style:
            base = EMPTY if folder == "" else self.folder_style(owner, parent_of(folder))
            own = self.styles.get(owner, {}).get(("folder", folder), EMPTY)
            self._folder_style[key] = own.over(base)
        return self._folder_style[key]

    def style(self, owner: int, rel_path: str, file_id: int, item_id: int | None) -> Style:
        rows = self.styles.get(owner, {})
        result = self.folder_style(owner, parent_of(rel_path))
        result = rows.get(("file", str(file_id)), EMPTY).over(result)
        if item_id is not None:
            result = rows.get(("item", str(item_id)), EMPTY).over(result)
        return result

    def folder_hidden(self, owner: int, folder: str) -> bool:
        key = (owner, folder)
        if key not in self._folder_hidden:
            explicit = self.visibility.get((owner, "folder", folder))
            if explicit is not None:
                self._folder_hidden[key] = explicit
            else:
                self._folder_hidden[key] = (
                    False if folder == "" else self.folder_hidden(owner, parent_of(folder))
                )
        return self._folder_hidden[key]

    def hidden(self, owner: int, rel_path: str, file_id: int, item_id: int | None) -> bool:
        """The most specific explicit setting wins (item > file > deepest folder)."""
        if item_id is not None:
            explicit = self.visibility.get((owner, "item", str(item_id)))
            if explicit is not None:
                return explicit
        explicit = self.visibility.get((owner, "file", str(file_id)))
        if explicit is not None:
            return explicit
        return self.folder_hidden(owner, parent_of(rel_path))


def set_style(conn: sqlite3.Connection, owner_id: int, kind: str, ref: str, style: Style) -> None:
    if style == EMPTY:
        conn.execute(
            "DELETE FROM styles WHERE owner_id = ? AND target_kind = ? AND target_ref = ?",
            (owner_id, kind, ref),
        )
        return
    conn.execute(
        "INSERT INTO styles (owner_id, target_kind, target_ref, color, pattern, icon) "
        "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (owner_id, target_kind, target_ref) "
        "DO UPDATE SET color = excluded.color, pattern = excluded.pattern, icon = excluded.icon",
        (owner_id, kind, ref, style.color, style.pattern, style.icon),
    )


def get_style(conn: sqlite3.Connection, owner_id: int, kind: str, ref: str) -> Style:
    r = conn.execute(
        "SELECT color, pattern, icon FROM styles WHERE owner_id = ? AND target_kind = ? "
        "AND target_ref = ?",
        (owner_id, kind, ref),
    ).fetchone()
    return Style(r["color"], r["pattern"], r["icon"]) if r else EMPTY


def set_hidden(
    conn: sqlite3.Connection, user_id: int, owner_id: int, kind: str, ref: str, hidden: bool | None
) -> None:
    """``None`` removes the explicit setting (inherit again)."""
    if hidden is None:
        conn.execute(
            "DELETE FROM visibility WHERE user_id = ? AND owner_id = ? AND target_kind = ? "
            "AND target_ref = ?",
            (user_id, owner_id, kind, ref),
        )
        return
    conn.execute(
        "INSERT INTO visibility (user_id, owner_id, target_kind, target_ref, hidden) "
        "VALUES (?, ?, ?, ?, ?) ON CONFLICT (user_id, owner_id, target_kind, target_ref) "
        "DO UPDATE SET hidden = excluded.hidden",
        (user_id, owner_id, kind, ref, int(hidden)),
    )


def touch_target(conn: sqlite3.Connection, owner_id: int, kind: str, ref: str, rev: int) -> None:
    """Mark the items below a target as changed so overview deltas carry the new style."""
    if kind == "item":
        conn.execute("UPDATE items SET updated_rev = ? WHERE id = ? AND owner_id = ?",
                     (rev, int(ref), owner_id))  # fmt: skip
    elif kind == "file":
        conn.execute("UPDATE items SET updated_rev = ? WHERE file_id = ? AND owner_id = ?",
                     (rev, int(ref), owner_id))  # fmt: skip
    else:
        conn.execute(
            "UPDATE items SET updated_rev = ? WHERE owner_id = ? AND file_id IN ("
            " SELECT id FROM files WHERE owner_id = ? AND (? = '' OR rel_path = ? "
            " OR substr(rel_path, 1, length(?) + 1) = ? || '/'))",
            (rev, owner_id, owner_id, ref, ref, ref, ref),
        )


def relocate_folder_refs(conn: sqlite3.Connection, owner_id: int, old: str, new: str) -> None:
    """After a WebUI rename/move of a folder: styles, visibility and ACLs follow it."""
    assert old, "the library root cannot be renamed"
    for table, column, owner_col in (
        ("styles", "target_ref", "owner_id"),
        ("visibility", "target_ref", "owner_id"),
        ("folder_acl", "folder_path", "owner_id"),
    ):
        kind = "" if table == "folder_acl" else " AND target_kind = 'folder'"
        conn.execute(
            f"UPDATE {table} SET {column} = ? || substr({column}, length(?) + 1) "
            f"WHERE {owner_col} = ?{kind} AND ({column} = ? "
            f"OR substr({column}, 1, length(?) + 1) = ? || '/')",
            (new, old, owner_id, old, old, old),
        )


def drop_folder_refs(conn: sqlite3.Connection, owner_id: int, folder: str) -> None:
    """After deleting a folder: a new folder with the same name starts clean."""
    assert folder, "the library root cannot be deleted"
    for table, column in (("styles", "target_ref"), ("visibility", "target_ref"),
                          ("folder_acl", "folder_path")):  # fmt: skip
        kind = "" if table == "folder_acl" else " AND target_kind = 'folder'"
        conn.execute(
            f"DELETE FROM {table} WHERE owner_id = ?{kind} AND ({column} = ? "
            f"OR substr({column}, 1, length(?) + 1) = ? || '/')",
            (owner_id, folder, folder, folder),
        )
