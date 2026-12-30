"""Tree nodes for the library panel (Quasar QTree format), built from the index only.

Two trees: the user's own library, and the shared section. The shared section looks the same
for everyone involved: it lists what others share with me *and* what I share with others,
each labelled "<name> · <owner>".

Node ids: ``d:<owner>:<folder>``, ``f:<file id>``, ``i:<item id>``; in the shared section with
the prefix ``s|`` (the same object may appear in both trees).
"""

import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import PurePosixPath

from app.config import local_tz
from app.i18n import late, tr
from app.ingest.symbols import glyph
from app.library.access import (
    Perm,
    Share,
    direct_items,
    outgoing_shares,
    permission,
    share_roots,
    shared_links,
    shares_for,
    under,
)
from app.library.duplicates import Duplicate, find_duplicates
from app.library.paths import PLANS_FOLDER, parent_of
from app.library.styles import Resolver, load_links, load_styles, load_visibility

FOLDER_COLOR = "#D59B2A"
POI_COLOR = "#2F6B4F"
SHARED_PREFIX = "s|"
FILE_SORTS = {
    "name": "Name",
    "date_desc": "Datum, neueste zuerst",
    "date_asc": "Datum, älteste zuerst",
    "distance": "Länge, längste zuerst",
    "ascent": "Anstieg, meiste zuerst",
}
FOLDER_SORTS = {
    "name": "Name",
    "created_desc": "Erstellt, neueste zuerst",
    "created_asc": "Erstellt, älteste zuerst",
}
_STATUS_NODES = {
    "conflict": ("sync_problem", "#C77700"),
    "error": ("error_outline", "#B3261E"),
    "pending": ("hourglass_empty", "#8A847A"),
}


@dataclass(frozen=True)
class NodeTarget:
    # 'folder' | 'file' | 'item' (in a multi-item file) | 'link' (Garmin: linked into a folder,
    # or shared directly - then ``share_root`` and ``rel_path`` '')
    kind: str
    owner_id: int
    rel_path: str  # folder path, or the path of the (item's) file
    item_id: int | None
    file_id: int | None
    perm: Perm
    share_root: bool = False  # root of a share in the shared section


@dataclass(frozen=True)
class TreeSort:
    files: str = "name"  # a key of FILE_SORTS
    folders: str = "name"  # a key of FOLDER_SORTS


@dataclass(frozen=True)
class _Metrics:
    """What a node can be sorted by (kept out of the node dicts: they go to the browser)."""

    date: float | None = None  # file: earliest start; folder: creation date
    distance: float | None = None
    ascent: float | None = None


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


def _is_folder(node: dict) -> bool:
    return bool(node.get("folder"))


def _sort(nodes: list[dict], sort: TreeSort, metrics: dict[str, _Metrics]) -> None:
    """Folders first, then files; each by the chosen key, ties and missing values by name.
    Items inside a multi-item file keep their order in the file."""

    def key(n: dict) -> tuple:
        m = metrics.get(n["id"], _Metrics())
        how = sort.folders if _is_folder(n) else sort.files
        value: float | None = None
        if how in ("date_desc", "created_desc"):
            value = -m.date if m.date is not None else None
        elif how in ("date_asc", "created_asc"):
            value = m.date
        elif how == "distance":
            value = -m.distance if m.distance else None
        elif how == "ascent":
            value = -m.ascent if m.ascent else None
        rank = 0 if n.get("special") else 1 if _is_folder(n) else 2  # saved routes on top
        return (rank, value is None, value or 0, n["label"].casefold())

    nodes.sort(key=key)
    for n in nodes:
        if "children" in n and (_is_folder(n) or n["id"] not in metrics):
            _sort(n["children"], sort, metrics)


class _Builder:
    def __init__(self, conn: sqlite3.Connection, viewer_id: int) -> None:
        self.conn = conn
        self.viewer_id = viewer_id
        self.incoming = shares_for(conn, viewer_id)
        self.outgoing = outgoing_shares(conn, viewer_id)
        owners = {viewer_id, *(s.owner_id for s in self.incoming)}
        self.resolver = Resolver(
            load_styles(conn, owners),
            load_visibility(conn, viewer_id),
            load_links(conn, {viewer_id}) | shared_links(conn, self.incoming),
            viewer=viewer_id,
            direct=direct_items(self.incoming),
        )
        self.shared_folders = {s.path for s in self.outgoing if s.kind == "folder"}
        self.shared_files = {s.file_id for s in self.outgoing if s.kind == "file"}
        self.data = TreeData(nodes=[])
        self.metrics: dict[str, _Metrics] = {}
        self._dupes: dict[int, dict[int, list[Duplicate]]] = {}
        self._rows: dict[
            int, tuple[dict[str, float | None], list[sqlite3.Row], dict[int, list[sqlite3.Row]]]
        ] = {}

    def rows(
        self, owner_id: int
    ) -> tuple[dict[str, float | None], list[sqlite3.Row], dict[int, list[sqlite3.Row]]]:
        if owner_id not in self._rows:
            folders = dict(
                self.conn.execute(
                    "SELECT rel_path, created_at FROM folders WHERE owner_id = ?", (owner_id,)
                ).fetchall()
            )
            files = self.conn.execute(
                "SELECT id, rel_path, status, error FROM files WHERE owner_id = ? "
                "AND source = 'library'",
                (owner_id,),
            ).fetchall()
            by_file: dict[int, list[sqlite3.Row]] = {}
            for it in self.conn.execute(
                "SELECT i.id, i.file_id, i.kind, i.name, i.icon, t.icon AS type_icon, t.color, "
                "i.start_time, i.distance_m, i.ascent_m, "
                "COALESCE(ro.recorded, i.recorded) AS recorded "
                "FROM items i LEFT JOIN type_overrides o ON o.item_id = i.id "
                "LEFT JOIN recorded_overrides ro ON ro.item_id = i.id "
                "LEFT JOIN activity_types t ON t.id = COALESCE(o.type_id, i.type_id) "
                "WHERE i.owner_id = ? ORDER BY i.file_id, i.idx_in_file",
                (owner_id,),
            ):
                by_file.setdefault(it["file_id"], []).append(it)
            self._rows[owner_id] = (folders, files, by_file)
        return self._rows[owner_id]

    def dupes(self, owner_id: int) -> dict[int, list[Duplicate]]:
        """Only for the viewer's own library: the notes name paths outside any share."""
        if owner_id != self.viewer_id:
            return {}
        if owner_id not in self._dupes:
            self._dupes[owner_id] = find_duplicates(self.conn, owner_id)
        return self._dupes[owner_id]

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
                # a folder with its own POI symbol shows that symbol (bold label: still a folder)
                own_style = self.resolver.styles.get(owner_id, {}).get(("folder", rel))
                icon = glyph(own_style.icon) if own_style and own_style.icon else "folder"
                color = (own_style.color if own_style and own_style.color and own_style.icon
                         else FOLDER_COLOR)  # fmt: skip
                # the saved routes' folder (planner): its own icon in the accent colour, on top
                special = own and rel == PLANS_FOLDER and not (own_style and own_style.icon)
                if special:
                    icon, color = "alt_route", "var(--pf-accent)"
                node = {
                    "id": f"{id_prefix}d:{owner_id}:{rel}",
                    "label": tr(rel) if special else PurePosixPath(rel).name,
                    "icon": icon, "iconColor": color, "children": [], "folder": True,
                    "hidden": self.resolver.folder_hidden(owner_id, rel),
                    "shared": own and rel in self.shared_folders, "drag": True, "drop": True,
                }  # fmt: skip
                if special:
                    node["special"] = True
                folder_nodes[rel] = node
                self.metrics[node["id"]] = _Metrics(date=folders.get(rel))
                self.data.targets[node["id"]] = NodeTarget(
                    "folder", owner_id, rel, None, None, self.perm(owner_id, rel)
                )
                folder(parent_of(rel)).append(node)
            return folder_nodes[rel]["children"]

        if only_file is None:
            for rel in sorted(f for f in folders if under(prefix, f) and f != prefix):
                folder(rel)

        if only_file is None:  # also in shared folders: the owner shares them with the folder
            self.add_links(owner_id, prefix, folder, folders, id_prefix)

        dupes = self.dupes(owner_id)

        def dupe_note(item_ids: list[int]) -> str | None:
            """Tooltip for duplicates: where the other copies are."""
            if not item_ids or not all(i in dupes for i in item_ids):
                return None
            others = sorted({d.rel_path for i in item_ids for d in dupes[i]})
            more = f" (+{len(others) - 2})" if len(others) > 2 else ""
            return tr("Duplikat – auch in: ") + ", ".join(others[:2]) + more

        def item_node(it: sqlite3.Row, rel: str, label: str) -> dict:
            style = self.resolver.style(owner_id, rel, it["file_id"], it["id"])
            if it["kind"] == "poi":
                icon, color = glyph(style.icon or it["icon"]), style.color or POI_COLOR
            else:
                icon, color = it["type_icon"] or "route", style.color or it["color"] or "#6B7280"
            return {
                "id": f"{id_prefix}i:{it['id']}", "label": label, "icon": icon, "iconColor": color,
                "hidden": self.resolver.hidden(owner_id, rel, it["file_id"], it["id"]),
                "plan": it["kind"] == "track" and it["recorded"] == 0,
                "dupe": dupe_note([it["id"]]),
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
                    self.data.errors[fid] = late(f["error"]) if f["error"] else tr("Fehler")
            elif len(file_items) == 1:
                node = item_node(file_items[0], rel, label)
            else:
                node = {
                    "id": fid, "label": label, "icon": "description", "iconColor": "#6E685E",
                    "hidden": self.resolver.hidden(owner_id, rel, f["id"], None),
                    "children": [item_node(it, rel, it["name"] or tr("Ohne Titel"))
                                 for it in file_items],
                }  # fmt: skip
                if rel.lower().endswith(".gpx"):  # an element can be dragged out into a folder
                    for child in node["children"]:
                        child["drag"] = True
            node["shared"] = own and f["id"] in self.shared_files
            node["drag"] = True  # a whole file (items inside multi-item files are not draggable)
            if f["status"] != "conflict":  # shown without ".gpx" etc. (the icon tells the kind)
                suffix = label_suffix if only_file is not None else ""
                node["display"] = PurePosixPath(rel).stem + suffix
            if len(file_items) > 1:  # a whole file that duplicates others
                node["dupe"] = dupe_note([it["id"] for it in file_items])
            # sorting by date: planned routes have no real date
            starts = [it["start_time"] for it in file_items
                      if it["start_time"] is not None and it["recorded"] != 0]  # fmt: skip
            self.metrics[node["id"]] = _Metrics(
                min(starts) if starts else None,
                sum(it["distance_m"] or 0 for it in file_items),
                sum(it["ascent_m"] or 0 for it in file_items),
            )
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

    def add_links(
        self, owner_id: int, prefix: str, folder, folders: dict, id_prefix: str = ""
    ) -> None:
        """Garmin activities linked into the owner's folders below ``prefix``. A folder share
        carries them along, read-only (the rest of the owner's Garmin data stays private).
        Node id ``l:<item id>:<folder>`` (with ``id_prefix`` in the shared section)."""
        rows = self.conn.execute(
            "SELECT l.folder, i.id, i.file_id, i.name, i.start_time, i.distance_m, i.ascent_m, "
            "f.rel_path, t.icon AS type_icon, t.color FROM garmin_links l "
            "JOIN items i ON i.id = l.item_id JOIN files f ON f.id = i.file_id "
            "LEFT JOIN type_overrides o ON o.item_id = i.id "
            "LEFT JOIN activity_types t ON t.id = COALESCE(o.type_id, i.type_id) "
            "WHERE l.owner_id = ? AND f.status = 'ok'",
            (owner_id,),
        ).fetchall()
        for r in rows:
            rel = r["folder"]
            if rel and rel not in folders:
                continue  # the folder is gone (deleted outside the app)
            if not under(prefix, rel):
                continue
            node_id = f"{id_prefix}l:{r['id']}:{rel}"
            style = self.resolver.style(owner_id, r["rel_path"], r["file_id"], r["id"])
            day = (
                datetime.fromtimestamp(r["start_time"], local_tz()).strftime(tr("%d.%m. "))
                if r["start_time"]
                else ""
            )
            node = {
                "id": node_id, "label": day + (r["name"] or tr("Aktivität")),
                "icon": r["type_icon"] or "route",
                "iconColor": style.color or r["color"] or "#6B7280",
                # greyed in a hidden folder (the map shows it while Garmin shows it)
                "hidden": self.resolver.hidden(owner_id, r["rel_path"], r["file_id"], r["id"])
                or self.resolver.folder_hidden(owner_id, rel),
                # dragging (move/copy the link) only in the own tree
                "link": True, "drag": not id_prefix,
            }  # fmt: skip
            folder(rel).append(node)
            self.metrics[node_id] = _Metrics(r["start_time"], r["distance_m"], r["ascent_m"])
            own = owner_id == self.viewer_id
            self.data.targets[node_id] = NodeTarget(
                "link", owner_id, rel, r["id"], r["file_id"],
                self.perm(owner_id, rel) if own else "r",  # others' Garmin data: read-only
            )  # fmt: skip
            # the map (or the Garmin tree) selects the activity: its first link is revealed
            if r["id"] not in self.data.item_nodes:
                self.data.item_nodes[r["id"]] = node_id
                self.data.ancestors[r["id"]] = self._link_ancestors(owner_id, prefix, rel,
                                                                    id_prefix)  # fmt: skip

    def add_garmin_share(self, s: Share) -> None:
        """A Garmin activity shared directly: a node of its own in the shared section, read-only
        for everyone but its owner (who can only change the share, not the activity)."""
        r = self.conn.execute(
            "SELECT i.id, i.file_id, i.name, i.start_time, i.distance_m, i.ascent_m, "
            "f.rel_path, t.icon AS type_icon, t.color FROM items i "
            "JOIN files f ON f.id = i.file_id "
            "LEFT JOIN type_overrides o ON o.item_id = i.id "
            "LEFT JOIN activity_types t ON t.id = COALESCE(o.type_id, i.type_id) "
            "WHERE i.id = ? AND f.status = 'ok'",
            (s.item_id,),
        ).fetchone()
        if r is None:
            return
        node_id = f"{SHARED_PREFIX}g:{r['id']}"
        if node_id in self.data.targets:
            return
        day = (
            datetime.fromtimestamp(r["start_time"], local_tz()).strftime(tr("%d.%m.%y "))
            if r["start_time"]
            else ""
        )
        style = self.resolver.style(s.owner_id, r["rel_path"], r["file_id"], r["id"])
        self.data.shared.append({
            "id": node_id, "label": f"{day}{r['name'] or tr('Aktivität')} · {s.owner_name}",
            "icon": r["type_icon"] or "route", "iconColor": style.color or r["color"] or "#6B7280",
            "hidden": self.resolver.hidden(s.owner_id, r["rel_path"], r["file_id"], r["id"]),
            "link": True, "drag": False,
        })  # fmt: skip
        self.metrics[node_id] = _Metrics(r["start_time"], r["distance_m"], r["ascent_m"])
        # like a link (the activity itself, never a file), but at the root of the shared section
        self.data.targets[node_id] = NodeTarget(
            "link", s.owner_id, "", r["id"], r["file_id"], s.perm, share_root=True
        )
        if r["id"] not in self.data.item_nodes:
            self.data.item_nodes[r["id"]] = node_id
            self.data.ancestors[r["id"]] = []

    def _link_ancestors(self, owner_id: int, prefix: str, rel: str, id_prefix: str) -> list[str]:
        if not id_prefix:
            return [f"d:{owner_id}:{a}" for a in _ancestors(rel)]
        # in the shared section: the share's root node, then the folders below it
        return [f"{id_prefix}d:{owner_id}:{prefix}"] + [
            f"{id_prefix}d:{owner_id}:{a}"
            for a in _ancestors(rel)
            if under(prefix, a) and a != prefix
        ]


def build_tree(conn: sqlite3.Connection, viewer_id: int, sort: TreeSort | None = None) -> TreeData:
    sort = sort or TreeSort()
    b = _Builder(conn, viewer_id)
    b.add(viewer_id, b.data.nodes)

    # shared section: what others share with me and what I share - same look for everyone
    roots: list[Share] = share_roots(b.incoming) + share_roots(b.outgoing)
    for s in roots:
        suffix = f" · {s.owner_name}"
        if s.kind == "garmin":
            b.add_garmin_share(s)
            continue
        if s.kind == "file":
            b.add(s.owner_id, b.data.shared, only_file=s.file_id, id_prefix=SHARED_PREFIX,
                  label_suffix=suffix)  # fmt: skip
            continue
        root_id = f"{SHARED_PREFIX}d:{s.owner_id}:{s.path}"
        label = (PurePosixPath(s.path).name if s.path else tr("Bibliothek")) + suffix
        root = {
            "id": root_id, "label": label, "icon": "folder_shared", "iconColor": FOLDER_COLOR,
            "folder": True,
            "children": [], "hidden": b.resolver.folder_hidden(s.owner_id, s.path),
            "drag": bool(s.path), "drop": True,
        }  # fmt: skip
        b.metrics[root_id] = _Metrics(date=b.rows(s.owner_id)[0].get(s.path))
        b.data.targets[root_id] = NodeTarget(
            "folder", s.owner_id, s.path, None, None, b.perm(s.owner_id, s.path), True
        )
        b.add(s.owner_id, root["children"], prefix=s.path, root_ancestors=[root_id],
              id_prefix=SHARED_PREFIX)  # fmt: skip
        b.data.shared.append(root)
    _sort(b.data.nodes, sort, b.metrics)
    _sort(b.data.shared, sort, b.metrics)
    _mark_sources(b.data.nodes)
    _mark_sources(b.data.shared)
    return b.data


def _mark_sources(nodes: list[dict]) -> set[str]:
    """What each node holds for the map's visibility card: planned routes ("plan"), the rest of
    the library ("lib") or both ("mix") - the tree greys a node only when all of it is off.
    Empty folders count as library."""
    found: set[str] = set()
    for n in nodes:
        if n.get("children"):
            kinds = _mark_sources(n["children"])
        else:
            kinds = {"plan" if n.get("plan") else "lib"}
        kinds = kinds or {"lib"}
        n["src"] = "mix" if len(kinds) > 1 else next(iter(kinds))
        found |= kinds
    return found


def _ancestors(rel: str) -> list[str]:
    parts = rel.split("/") if rel else []
    return ["/".join(parts[: i + 1]) for i in range(len(parts))]
