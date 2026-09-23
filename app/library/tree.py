"""Tree nodes for the library panel (Quasar QTree format), built from the index only."""

import sqlite3
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from app.library.paths import parent_of


@dataclass
class TreeData:
    nodes: list[dict]
    # node id -> ("folder"|"file"|"item", rel_path of the folder/file, item id or None)
    targets: dict[str, tuple[str, str, int | None]] = field(default_factory=dict)
    # item id -> node ids of all ancestors (to expand the path when the map selects it)
    ancestors: dict[int, list[str]] = field(default_factory=dict)
    item_nodes: dict[int, str] = field(default_factory=dict)
    conflicts: list[str] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)


def _sort_key(node: dict) -> tuple[int, str]:
    return (0 if node["id"].startswith("d:") else 1, node["label"].casefold())


def build_tree(conn: sqlite3.Connection, owner_id: int) -> TreeData:
    folders = [
        r[0] for r in conn.execute("SELECT rel_path FROM folders WHERE owner_id = ?", (owner_id,))
    ]
    files = conn.execute(
        "SELECT id, rel_path, status, error FROM files WHERE owner_id = ? AND source = 'library'",
        (owner_id,),
    ).fetchall()
    items = conn.execute(
        "SELECT i.id, i.file_id, i.kind, i.name, i.icon, t.icon AS type_icon, t.color "
        "FROM items i LEFT JOIN activity_types t ON t.id = i.type_id "
        "WHERE i.owner_id = ? ORDER BY i.file_id, i.idx_in_file",
        (owner_id,),
    ).fetchall()
    data = TreeData(nodes=[])
    by_file: dict[int, list[sqlite3.Row]] = {}
    for it in items:
        by_file.setdefault(it["file_id"], []).append(it)

    folder_nodes: dict[str, dict] = {}

    def folder(rel: str) -> list[dict]:
        if rel == "":
            return data.nodes
        if rel not in folder_nodes:
            node = {"id": f"d:{rel}", "label": PurePosixPath(rel).name, "icon": "folder",
                    "iconColor": "amber-8", "children": []}  # fmt: skip
            folder_nodes[rel] = node
            data.targets[node["id"]] = ("folder", rel, None)
            folder(parent_of(rel)).append(node)
        return folder_nodes[rel]["children"]

    for rel in sorted(folders):
        folder(rel)

    def item_node(it: sqlite3.Row, label: str) -> dict:
        if it["kind"] == "poi":
            icon, color = it["icon"] or "place", "primary"
        else:
            icon, color = it["type_icon"] or "route", it["color"] or "grey-8"
        return {"id": f"i:{it['id']}", "label": label, "icon": icon, "iconColor": color}

    for f in files:
        rel = f["rel_path"]
        name = PurePosixPath(rel).name
        parent = parent_of(rel)
        siblings = folder(parent)
        file_items = by_file.get(f["id"], [])
        if f["status"] == "conflict":
            node = {
                "id": f"f:{f['id']}",
                "label": name,
                "icon": "sync_problem",
                "iconColor": "warning",
            }
            data.conflicts.append(rel)
        elif f["status"] == "error":
            node = {
                "id": f"f:{f['id']}",
                "label": name,
                "icon": "error_outline",
                "iconColor": "negative",
            }
            data.errors[rel] = f["error"] or "Fehler"
        elif f["status"] == "pending":
            node = {
                "id": f"f:{f['id']}",
                "label": name,
                "icon": "hourglass_empty",
                "iconColor": "grey-6",
            }
        elif len(file_items) == 1:
            node = item_node(file_items[0], name)
        else:
            children = [item_node(it, it["name"] or "Ohne Titel") for it in file_items]
            node = {"id": f"f:{f['id']}", "label": name, "icon": "description",
                    "iconColor": "grey-7", "children": children}  # fmt: skip
        siblings.append(node)
        data.targets[node["id"]] = ("file", rel, None)
        parents = [f"d:{p}" for p in _ancestors(parent)]
        for it in file_items:
            node_id = f"i:{it['id']}"
            data.item_nodes[it["id"]] = node_id
            if node["id"] == node_id:  # single-item file shown as the item itself
                data.targets[node_id] = ("file", rel, it["id"])
                data.ancestors[it["id"]] = parents
            else:
                data.targets[node_id] = ("item", rel, it["id"])
                data.ancestors[it["id"]] = [*parents, node["id"]]

    def sort(nodes: list[dict]) -> None:
        nodes.sort(key=_sort_key)
        for n in nodes:
            if "children" in n:
                sort(n["children"])

    sort(data.nodes)
    return data


def _ancestors(rel: str) -> list[str]:
    parts = rel.split("/") if rel else []
    return ["/".join(parts[: i + 1]) for i in range(len(parts))]
