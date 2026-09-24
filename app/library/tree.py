"""Tree nodes for the library panel (Quasar QTree format), built from the index only.

Two trees: the user's own library, and the shared section. The shared section looks the same
for everyone involved: it lists what others share with me *and* what I share with others,
each labelled "<name> · <owner>".

Node ids: ``d:<owner>:<folder>``, ``f:<file id>``, ``i:<item id>``; in the shared section with
the prefix ``s|`` (the same object may appear in both trees).
"""

import sqlite3
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from app.ingest.symbols import glyph
from app.library.access import (
    Perm,
    Share,
    outgoing_shares,
    permission,
    share_roots,
    shares_for,
    under,
)
from app.library.paths import parent_of
from app.library.styles import Resolver, load_styles, load_visibility

FOLDER_COLOR = "#D59B2A"
POI_COLOR = "#2F6B4F"
SHARED_PREFIX = "s|"
_STATUS_NODES = {
    "conflict": ("sync_problem", "#C77700"),
    "error": ("error_outline", "#B3261E"),
    "pending": ("hourglass_empty", "#8A847A"),
}


@dataclass(frozen=True)
class NodeTarget:
    kind: str  # 'folder' | 'file' | 'item' (an item inside a multi-item file)
    owner_id: int
    rel_path: str  # folder path, or the path of the (item's) file
    item_id: int | None
    file_id: int | None
    perm: Perm
    share_root: bool = False  # root of a share in the shared section


@dataclass
class TreeData:
    nodes: list[dict]
    shared: list[dict] = field(default_factory=list)
    targets: dict[str, NodeTarget] = field(default_factory=dict)
    # item id -> (tree, node ids of all ancestors) to expand the path when the map selects it
    ancestors: dict[int, list[str]] = field(default_factory=dict)
    item_nodes: dict[int, str] = field(default_factory=dict)
    conflicts: list[str] = field(default_factory=list)  # own library only
    errors: dict[str, str] = field(default_factory=dict)  # node id -> message


def _sort(nodes: list[dict]) -> None:
    nodes.sort(key=lambda n: (0 if n["icon"] in ("folder", "folder_shared") else 1,
                              n["label"].casefold()))  # fmt: skip
    for n in nodes:
        if "children" in n:
            _sort(n["children"])


class _Builder:
    def __init__(self, conn: sqlite3.Connection, viewer_id: int) -> None:
        self.conn = conn
        self.viewer_id = viewer_id
        self.incoming = shares_for(conn, viewer_id)
        self.outgoing = outgoing_shares(conn, viewer_id)
        owners = {viewer_id, *(s.owner_id for s in self.incoming)}
        self.resolver = Resolver(load_styles(conn, owners), load_visibility(conn, viewer_id))
        self.shared_folders = {s.path for s in self.outgoing if s.kind == "folder"}
        self.shared_files = {s.file_id for s in self.outgoing if s.kind == "file"}
        self.data = TreeData(nodes=[])
        self._rows: dict[
            int, tuple[list[str], list[sqlite3.Row], dict[int, list[sqlite3.Row]]]
        ] = {}

    def rows(
        self, owner_id: int
    ) -> tuple[list[str], list[sqlite3.Row], dict[int, list[sqlite3.Row]]]:
        if owner_id not in self._rows:
            folders = [r[0] for r in self.conn.execute(
                "SELECT rel_path FROM folders WHERE owner_id = ?", (owner_id,))]  # fmt: skip
            files = self.conn.execute(
                "SELECT id, rel_path, status, error FROM files WHERE owner_id = ? "
                "AND source = 'library'",
                (owner_id,),
            ).fetchall()
            by_file: dict[int, list[sqlite3.Row]] = {}
            for it in self.conn.execute(
                "SELECT i.id, i.file_id, i.kind, i.name, i.icon, t.icon AS type_icon, t.color "
                "FROM items i LEFT JOIN type_overrides o ON o.item_id = i.id "
                "LEFT JOIN activity_types t ON t.id = COALESCE(o.type_id, i.type_id) "
                "WHERE i.owner_id = ? ORDER BY i.file_id, i.idx_in_file",
                (owner_id,),
            ):
                by_file.setdefault(it["file_id"], []).append(it)
            self._rows[owner_id] = (folders, files, by_file)
        return self._rows[owner_id]

    def perm(self, owner_id: int, rel: str) -> Perm:
        p = permission(self.incoming, self.viewer_id, owner_id, rel)
        assert p is not None
        return p

    def add(
        self,
        owner_id: int,
        root_children: list[dict],
        *,
        prefix: str = "",
        only_file: int | None = None,
        root_ancestors: list[str] | None = None,
        id_prefix: str = "",
        label_suffix: str = "",
    ) -> None:
        """Add a folder subtree (below ``prefix``) or a single file to ``root_children``."""
        folders, files, by_file = self.rows(owner_id)
        own = owner_id == self.viewer_id and not id_prefix
        root_ancestors = root_ancestors or []
        folder_nodes: dict[str, dict] = {}

        def folder(rel: str) -> list[dict]:
            if rel == prefix or only_file is not None:
                return root_children
            if rel not in folder_nodes:
                node = {
                    "id": f"{id_prefix}d:{owner_id}:{rel}", "label": PurePosixPath(rel).name,
                    "icon": "folder", "iconColor": FOLDER_COLOR, "children": [],
                    "hidden": self.resolver.folder_hidden(owner_id, rel),
                    "shared": own and rel in self.shared_folders,
                }  # fmt: skip
                folder_nodes[rel] = node
                self.data.targets[node["id"]] = NodeTarget(
                    "folder", owner_id, rel, None, None, self.perm(owner_id, rel)
                )
                folder(parent_of(rel)).append(node)
            return folder_nodes[rel]["children"]

        if only_file is None:
            for rel in sorted(f for f in folders if under(prefix, f) and f != prefix):
                folder(rel)

        def item_node(it: sqlite3.Row, rel: str, label: str) -> dict:
            style = self.resolver.style(owner_id, rel, it["file_id"], it["id"])
            if it["kind"] == "poi":
                icon, color = glyph(style.icon or it["icon"]), style.color or POI_COLOR
            else:
                icon, color = it["type_icon"] or "route", style.color or it["color"] or "#6B7280"
            return {
                "id": f"{id_prefix}i:{it['id']}", "label": label, "icon": icon, "iconColor": color,
                "hidden": self.resolver.hidden(owner_id, rel, it["file_id"], it["id"]),
            }  # fmt: skip

        for f in files:
            rel = f["rel_path"]
            if only_file is not None and f["id"] != only_file:
                continue
            if only_file is None and not under(prefix, rel):
                continue
            label = PurePosixPath(rel).name + (label_suffix if only_file is not None else "")
            parent = parent_of(rel)
            file_items = by_file.get(f["id"], [])
            fid = f"{id_prefix}f:{f['id']}"
            if f["status"] in _STATUS_NODES:
                icon, color = _STATUS_NODES[f["status"]]
                node = {"id": fid, "label": label, "icon": icon, "iconColor": color}
                if f["status"] == "conflict" and own:
                    self.data.conflicts.append(rel)
                elif f["status"] == "error":
                    self.data.errors[fid] = f["error"] or "Fehler"
            elif len(file_items) == 1:
                node = item_node(file_items[0], rel, label)
            else:
                node = {
                    "id": fid, "label": label, "icon": "description", "iconColor": "#6E685E",
                    "hidden": self.resolver.hidden(owner_id, rel, f["id"], None),
                    "children": [item_node(it, rel, it["name"] or "Ohne Titel")
                                 for it in file_items],
                }  # fmt: skip
            node["shared"] = own and f["id"] in self.shared_files
            folder(parent).append(node)
            p = self.perm(owner_id, rel)
            is_root = only_file is not None
            self.data.targets[node["id"]] = NodeTarget(
                "file", owner_id, rel, None, f["id"], p, is_root
            )
            parents = [*root_ancestors] + (
                [] if only_file is not None
                else [f"{id_prefix}d:{owner_id}:{a}" for a in _ancestors(parent)
                      if under(prefix, a) and a != prefix]
            )  # fmt: skip
            for it in file_items:
                node_id = f"{id_prefix}i:{it['id']}"
                if node["id"] == node_id:  # single-item file shown as the item itself
                    target = NodeTarget("file", owner_id, rel, it["id"], f["id"], p, is_root)
                    ancestors = parents
                else:
                    target = NodeTarget("item", owner_id, rel, it["id"], f["id"], p)
                    ancestors = [*parents, node["id"]]
                self.data.targets[node_id] = target
                # the own tree wins when an item is in both trees
                if it["id"] not in self.data.item_nodes:
                    self.data.item_nodes[it["id"]] = node_id
                    self.data.ancestors[it["id"]] = ancestors


def build_tree(conn: sqlite3.Connection, viewer_id: int) -> TreeData:
    b = _Builder(conn, viewer_id)
    b.add(viewer_id, b.data.nodes)

    # shared section: what others share with me and what I share - same look for everyone
    roots: list[Share] = share_roots(b.incoming) + share_roots(b.outgoing)
    for s in roots:
        suffix = f" · {s.owner_name}"
        if s.kind == "file":
            b.add(s.owner_id, b.data.shared, only_file=s.file_id, id_prefix=SHARED_PREFIX,
                  label_suffix=suffix)  # fmt: skip
            continue
        root_id = f"{SHARED_PREFIX}d:{s.owner_id}:{s.path}"
        label = (PurePosixPath(s.path).name if s.path else "Bibliothek") + suffix
        root = {
            "id": root_id, "label": label, "icon": "folder_shared", "iconColor": FOLDER_COLOR,
            "children": [], "hidden": b.resolver.folder_hidden(s.owner_id, s.path),
        }  # fmt: skip
        b.data.targets[root_id] = NodeTarget(
            "folder", s.owner_id, s.path, None, None, b.perm(s.owner_id, s.path), True
        )
        b.add(s.owner_id, root["children"], prefix=s.path, root_ancestors=[root_id],
              id_prefix=SHARED_PREFIX)  # fmt: skip
        b.data.shared.append(root)
    _sort(b.data.nodes)
    _sort(b.data.shared)
    return b.data


def _ancestors(rel: str) -> list[str]:
    parts = rel.split("/") if rel else []
    return ["/".join(parts[: i + 1]) for i in range(len(parts))]
