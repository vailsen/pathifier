"""Virtual, read-only tree of the Garmin activities: grouped by time, type or series.

Groups are built completely; the activities inside a leaf group are only added when the group
is expanded (thousands of activities must not travel over the websocket at once).
"""

import sqlite3
from dataclasses import dataclass
from datetime import datetime

from app.config import local_tz
from app.i18n import group_name, tr
from app.ingest.types import map_activity_type
from app.integrations.garmin_summary import HAS_TRACK_SQL
from app.library.styles import Resolver, load_links, load_styles, load_visibility

# (groups of similar tours have their own section under the tabs - no "series" mode here)
MODES = {"time": "Zeit", "type": "Typ"}
MONTHS = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September",
          "Oktober", "November", "Dezember"]  # fmt: skip
PLACEHOLDER = "|…"


@dataclass(frozen=True)
class Activity:
    item_id: int | None  # None: no track (only Garmin's summary, see ``garmin_summary``)
    file_id: int | None
    name: str
    start: float | None
    type_key: str
    type_name: str
    icon: str
    color: str
    series_id: int | None
    hidden: bool
    twin: bool = False  # a copy of it is in the library (which is shown and counted instead)
    activity_id: int | None = None  # Garmin's id (set for those without a track)

    @property
    def node_id(self) -> str:
        return f"gi:{self.item_id}" if self.item_id is not None else f"ga:{self.activity_id}"

    @property
    def year(self) -> int | None:
        return datetime.fromtimestamp(self.start, local_tz()).year if self.start else None

    @property
    def month(self) -> int | None:
        return datetime.fromtimestamp(self.start, local_tz()).month if self.start else None


@dataclass(frozen=True)
class Series:
    id: int
    name: str
    hidden: bool
    count: int


class GarminTree:
    def __init__(self, conn: sqlite3.Connection, owner_id: int) -> None:
        self.owner_id = owner_id
        resolver = Resolver(
            load_styles(conn, {owner_id}),
            load_visibility(conn, owner_id),
            load_links(conn, {owner_id}),
        )
        # activities shared directly (marked in the tree)
        self.shared = {
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT item_id FROM garmin_shares WHERE owner_id = ?", (owner_id,)
            )
        }
        rows = conn.execute(
            "SELECT i.id, i.file_id, f.rel_path, i.name, i.start_time, t.key, t.name AS tname, "
            "t.icon, t.color, (SELECT m.series_id FROM merged_members m WHERE m.item_id = i.id "
            " LIMIT 1) AS series_id "
            "FROM items i JOIN files f ON f.id = i.file_id "
            "LEFT JOIN type_overrides o ON o.item_id = i.id "
            "LEFT JOIN activity_types t ON t.id = COALESCE(o.type_id, i.type_id) "
            "WHERE i.owner_id = ? AND f.source = 'garmin' AND i.kind = 'track' "
            "ORDER BY i.start_time DESC",
            (owner_id,),
        ).fetchall()
        # Garmin item id -> its library twin (the copy that is shown and counted)
        self.twins: dict[int, int] = {
            r[0]: r[1]
            for r in conn.execute(
                "SELECT duplicate_of, id FROM items WHERE owner_id = ? "
                "AND duplicate_of IS NOT NULL",
                (owner_id,),
            )
        }
        self.activities = [
            Activity(
                r["id"],
                r["file_id"],
                r["name"] or tr("Aktivität"),
                r["start_time"],
                r["key"] or "other",
                r["tname"] or tr("Sonstiges"),
                r["icon"] or "route",
                r["color"] or "#6B7280",
                r["series_id"],
                resolver.hidden(owner_id, r["rel_path"], r["file_id"], r["id"]),
                r["id"] in self.twins,
            )
            for r in rows
        ]
        self.by_id = {a.item_id: a for a in self.activities}
        # activities without a track: in the tree (and the statistics), never on the map
        types = {
            r["key"]: r for r in conn.execute("SELECT key, name, icon, color FROM activity_types")
        }
        self.no_track: list[Activity] = []
        for r in conn.execute(
            "SELECT g.activity_id, g.name, g.start_time, g.type_key FROM garmin_activities g "
            f"WHERE g.user_id = ? AND g.start_time IS NOT NULL AND NOT {HAS_TRACK_SQL} "
            "ORDER BY g.start_time DESC",
            (owner_id,),
        ):
            t = types.get(map_activity_type(r["type_key"])) or types.get("other")
            self.no_track.append(Activity(
                None, None, r["name"] or tr("Aktivität"), r["start_time"],
                t["key"] if t else "other", tr(t["name"] if t else "Sonstiges"),
                t["icon"] if t else "route", t["color"] if t else "#6B7280", None, False,
                activity_id=r["activity_id"],
            ))  # fmt: skip
        self.links: dict[int, list[str]] = load_links(conn, {owner_id})  # library folders
        # groups may also hold library tours: here only those with Garmin activities, counted
        # by their Garmin activities
        garmin_counts: dict[int, int] = {}
        for a in self.activities:
            if a.series_id is not None:
                garmin_counts[a.series_id] = garmin_counts.get(a.series_id, 0) + 1
        self.series = {
            r["id"]: Series(
                r["id"], group_name(r["name"]), bool(r["hidden"]), garmin_counts[r["id"]]
            )
            for r in sorted(
                conn.execute(
                    "SELECT id, name, hidden FROM series WHERE owner_id = ? "
                    "AND merged_into IS NULL",
                    (owner_id,),
                ).fetchall(),
                key=lambda r: -garmin_counts.get(r["id"], 0),
            )
            if r["id"] in garmin_counts
        }

    # ------------------------------------------------------------ grouping

    def _leaf_group(self, a: Activity, mode: str) -> str | None:
        if mode == "time":
            return f"g:m:{a.year}-{a.month:02d}" if a.year else "g:m:none"
        if mode == "type":
            return f"g:ty:{a.type_key}:{a.year or 'none'}"
        return f"g:s:{a.series_id}" if a.series_id else None

    def ancestors(self, item_id: int, mode: str) -> list[str]:
        """Group node ids from the root down to the activity's leaf group."""
        a = self.by_id.get(item_id)
        leaf = self._leaf_group(a, mode) if a else None
        if a is None or leaf is None:
            return []
        if mode == "time":
            return [f"g:y:{a.year or 'none'}", leaf]
        if mode == "type":
            return [f"g:t:{a.type_key}", leaf]
        return [leaf]

    @property
    def everything(self) -> list[Activity]:
        """With a track and without, newest first."""
        return sorted(self.activities + self.no_track, key=lambda a: -(a.start or 0))

    def members(self, group_id: str, mode: str) -> list[Activity]:
        return [a for a in self.everything if self._leaf_group(a, mode) == group_id]

    def nodes(self, mode: str) -> list[dict]:
        def group(gid: str, label: str, count: int, icon: str, color: str = "#6E685E",
                  lazy: bool = False, hidden: bool = False) -> dict:  # fmt: skip
            node = {"id": gid, "label": f"{label} ({count})", "icon": icon, "iconColor": color,
                    "hidden": hidden, "children": []}  # fmt: skip
            if lazy:  # expandable before its activities are loaded
                node["children"] = [{"id": gid + PLACEHOLDER, "label": "…", "icon": "more_horiz",
                                     "iconColor": "#8A847A"}]  # fmt: skip
            return node

        out: list[dict] = []
        if mode == "time":
            years: dict[object, dict[str, int]] = {}
            for a in self.everything:
                leaf = self._leaf_group(a, mode)
                assert leaf
                years.setdefault(a.year or "none", {}).setdefault(leaf, 0)
                years[a.year or "none"][leaf] += 1
            for year, months in years.items():
                y = group(f"g:y:{year}", str(year) if year != "none" else tr("Ohne Datum"),
                          sum(months.values()), "calendar_today")  # fmt: skip
                for gid, n in months.items():
                    label = tr(MONTHS[int(gid[-2:]) - 1]) if gid != "g:m:none" else tr("Ohne Datum")
                    y["children"].append(group(gid, label, n, "date_range", lazy=True))
                out.append(y)
        elif mode == "type":
            types: dict[str, tuple[Activity, dict[str, int]]] = {}
            for a in self.everything:
                leaf = self._leaf_group(a, mode)
                assert leaf
                entry = types.setdefault(a.type_key, (a, {}))
                entry[1][leaf] = entry[1].get(leaf, 0) + 1
            for key, (sample, years_) in sorted(types.items(), key=lambda kv: kv[1][0].type_name):
                t = group(f"g:t:{key}", sample.type_name, sum(years_.values()), sample.icon,
                          sample.color)  # fmt: skip
                for gid, n in years_.items():
                    year = gid.rsplit(":", 1)[1]
                    label = tr("Ohne Datum") if year == "none" else year
                    t["children"].append(group(gid, label, n, "calendar_today", lazy=True))
                out.append(t)
        else:
            for s in self.series.values():
                gid = f"g:s:{s.id}"
                out.append(group(gid, s.name, s.count, "repeat", "#2F6B4F", lazy=True,
                                 hidden=s.hidden))  # fmt: skip
        return out

    def keep_hidden_only(self) -> None:
        """Only the hidden activities (hidden themselves or by their group): to find them
        again in a collapsed tree."""
        self.activities = [a for a in self.activities if self.is_hidden(a)]
        self.no_track = []  # cannot be hidden
        self.by_id = {a.item_id: a for a in self.activities}
        counts: dict[int, int] = {}
        for a in self.activities:
            if a.series_id is not None:
                counts[a.series_id] = counts.get(a.series_id, 0) + 1
        self.series = {
            sid: Series(s.id, s.name, s.hidden, counts[sid])
            for sid, s in self.series.items()
            if sid in counts
        }

    @property
    def hidden_count(self) -> int:
        return sum(self.is_hidden(a) for a in self.activities)

    def is_hidden(self, a: Activity) -> bool:
        return a.hidden or bool(a.series_id and self.series[a.series_id].hidden)

    def leaf_nodes(self, group_id: str, mode: str) -> list[dict]:
        nodes = []
        for a in self.members(group_id, mode):
            day = (
                datetime.fromtimestamp(a.start, local_tz()).strftime(tr("%d.%m. "))
                if a.start
                else ""
            )
            if a.item_id is None:  # no track: details only, nothing to hide, link or share
                nodes.append({"id": a.node_id, "label": day + a.name, "icon": a.icon,
                              "iconColor": a.color, "nomap": True})  # fmt: skip
                continue
            linked = ", ".join(f or tr("Bibliothek") for f in sorted(self.links.get(a.item_id, [])))
            nodes.append({"id": a.node_id, "label": day + a.name, "icon": a.icon,
                          "iconColor": a.color, "hidden": self.is_hidden(a),
                          "twin": a.twin, "linked": linked,
                          "shared": a.item_id in self.shared})  # fmt: skip
        return nodes
