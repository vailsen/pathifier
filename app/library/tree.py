"""Tree nodes for the library panel (Quasar QTree format), built from the index only.

Node ids: ``d:<owner>:<folder>``, ``f:<file id>``, ``i:<item id>`` - unique across owners, so
the own library and shared folders can live side by side.
"""

import sqlite3
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from app.ingest.symbols import glyph
from app.library.access import Perm, Share, permission, share_roots, shares_for, under
from app.library.paths import parent_of
from app.library.styles import Resolver, load_styles, load_visibility

FOLDER_COLOR = "#D59B2A"
POI_COLOR = "#2F6B4F"


@dataclass(frozen=True)
class NodeTarget:
    kind: str  # 'folder' | 'file' | 'item' (an item inside a multi-item file)
    owner_id: int
    rel_path: str  # folder path, or the path of the (item's) file
    item_id: int | None
    file_id: int | None
    perm: Perm


@dataclass
class TreeData:
    nodes: list[dict]
    shared: list[dict] = field(default_factory=list)
    targets: dict[str, NodeTarget] = field(default_factory=dict)
    # item id -> node ids of all ancestors (to expand the path when the map selects it)
    ancestors: dict[int, list[str]] = field(default_factory=dict)
    item_nodes: dict[int, str] = field(default_factory=dict)
    conflicts: list[str] = field(default_factory=list)  # own library only
    errors: dict[str, str] = field(default_factory=dict)  # node id -> message


def _sort(nodes: list[dict]) -> None:
    nodes.sort(key=lambda n: (0 if n["id"].startswith("d:") else 1, n["label"].casefold()))
    for n in nodes:
        if "children" in n:
            _sort(n["children"])


class _Builder:
    def __init__(self, conn: sqlite3.Connection, viewer_id: int, shares: list[Share]) -> None:
        self.conn = conn
        self.viewer_id = viewer_id
        self.shares = shares
        owners = {viewer_id, *(s.owner_id for s in shares)}
        self.resolver = Resolver(load_styles(conn, owners), load_visibility(conn, viewer_id))
        self.data = TreeData(nodes=[])

    def subtree(self, owner_id: int, prefix: str, root_children: list[dict], root_id: str | None,
                own: bool) -> None:  # fmt: skip
        folders = [
            r[0]
            for r in self.conn.execute(
                "SELECT rel_path FROM folders WHERE owner_id = ?", (owner_id,)
            )
            if under(prefix, r[0]) and r[0] != prefix
        ]
        files = [
            f
            for f in self.conn.execute(
                "SELECT id, rel_path, status, error FROM files WHERE owner_id = ? "
                "AND source = 'library'",
                (owner_id,),
            )
            if under(prefix, f["rel_path"])
        ]
        items = self.conn.execute(
            "SELECT i.id, i.file_id, i.kind, i.name, i.icon, t.icon AS type_icon, t.color "
            "FROM items i LEFT JOIN type_overrides o ON o.item_id = i.id "
            "LEFT JOIN activity_types t ON t.id = COALESCE(o.type_id, i.type_id) "
            "WHERE i.owner_id = ? ORDER BY i.file_id, i.idx_in_file",
            (owner_id,),
        ).fetchall()
        by_file: dict[int, list[sqlite3.Row]] = {}
        for it in items:
            by_file.setdefault(it["file_id"], []).append(it)

        def perm(rel: str) -> Perm:
            p = permission(self.shares, self.viewer_id, owner_id, rel)
            assert p is not None
            return p

        folder_nodes: dict[str, dict] = {}

        def folder(rel: str) -> list[dict]:
            if rel == prefix:
                return root_children
            if rel not in folder_nodes:
                node = {
                    "id": f"d:{owner_id}:{rel}", "label": PurePosixPath(rel).name,
                    "icon": "folder", "iconColor": FOLDER_COLOR, "children": [],
                    "hidden": self.resolver.folder_hidden(owner_id, rel),
                }  # fmt: skip
                folder_nodes[rel] = node
                self.data.targets[node["id"]] = NodeTarget(
                    "folder", owner_id, rel, None, None, perm(rel)
                )
                folder(parent_of(rel)).append(node)
            return folder_nodes[rel]["children"]

        for rel in sorted(folders):
            folder(rel)

        def item_node(it: sqlite3.Row, rel: str, label: str) -> dict:
            style = self.resolver.style(owner_id, rel, it["file_id"], it["id"])
            if it["kind"] == "poi":
                icon, color = glyph(style.icon or it["icon"]), style.color or POI_COLOR
            else:
                icon, color = it["type_icon"] or "route", style.color or it["color"] or "#475569"
            return {
                "id": f"i:{it['id']}", "label": label, "icon": icon, "iconColor": color,
                "hidden": self.resolver.hidden(owner_id, rel, it["file_id"], it["id"]),
            }  # fmt: skip

        for f in files:
            rel = f["rel_path"]
            name = PurePosixPath(rel).name
            parent = parent_of(rel)
            file_items = by_file.get(f["id"], [])
            fid = f"f:{f['id']}"
            status_nodes = {
                "conflict": ("sync_problem", "#C77700"),
                "error": ("error_outline", "#B3261E"),
                "pending": ("hourglass_empty", "#8A847A"),
            }
            if f["status"] in status_nodes:
                icon, color = status_nodes[f["status"]]
                node = {"id": fid, "label": name, "icon": icon, "iconColor": color}
                if f["status"] == "conflict":
                    if own:
                        self.data.conflicts.append(rel)
                elif f["status"] == "error":
                    self.data.errors[fid] = f["error"] or "Fehler"
            elif len(file_items) == 1:
                node = item_node(file_items[0], rel, name)
            else:
                node = {
                    "id": fid, "label": name, "icon": "description", "iconColor": "#6E685E",
                    "hidden": self.resolver.hidden(owner_id, rel, f["id"], None),
                    "children": [item_node(it, rel, it["name"] or "Ohne Titel")
                                 for it in file_items],
                }  # fmt: skip
            folder(parent).append(node)
            p = perm(rel)
            self.data.targets[node["id"]] = NodeTarget("file", owner_id, rel, None, f["id"], p)
            parents = ([root_id] if root_id else []) + [
                f"d:{owner_id}:{a}" for a in _ancestors(parent) if under(prefix, a) and a != prefix
            ]
            for it in file_items:
                node_id = f"i:{it['id']}"
                self.data.item_nodes[it["id"]] = node_id
                if node["id"] == node_id:  # single-item file shown as the item itself
                    target = NodeTarget("file", owner_id, rel, it["id"], f["id"], p)
                    self.data.ancestors[it["id"]] = parents
                else:
                    target = NodeTarget("item", owner_id, rel, it["id"], f["id"], p)
                    self.data.ancestors[it["id"]] = [*parents, node["id"]]
                self.data.targets[node_id] = target


def build_tree(conn: sqlite3.Connection, viewer_id: int) -> TreeData:
    shares = shares_for(conn, viewer_id)
    b = _Builder(conn, viewer_id, shares)
    b.subtree(viewer_id, "", b.data.nodes, None, own=True)
    for s in share_roots(shares):
        root_id = f"d:{s.owner_id}:{s.folder}"
        label = f"{PurePosixPath(s.folder).name} · {s.owner_name}" if s.folder else (
            f"Bibliothek · {s.owner_name}")  # fmt: skip
        root = {
            "id": root_id, "label": label, "icon": "folder_shared", "iconColor": FOLDER_COLOR,
            "children": [], "hidden": b.resolver.folder_hidden(s.owner_id, s.folder),
        }  # fmt: skip
        b.data.targets[root_id] = NodeTarget("folder", s.owner_id, s.folder, None, None, s.perm)
        b.subtree(s.owner_id, s.folder, root["children"], root_id, own=False)
        b.data.shared.append(root)
    _sort(b.data.nodes)
    _sort(b.data.shared)
    return b.data


def _ancestors(rel: str) -> list[str]:
    parts = rel.split("/") if rel else []
    return ["/".join(parts[: i + 1]) for i in range(len(parts))]
