"""Group dialog: very similar tours side by side, and segments (A → B) compared over time.

Two ways in:
- a group (series): its tours with their metrics; hide or show per tour;
  mark a stretch on the map and the table shows only that stretch; save it as a favourite;
- a saved segment: every recorded tour of the user that passes it, from the whole library.

The table sorts in the browser (raw numbers per column, formatted text in the cell).
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from nicegui import background_tasks, run, ui

from app import prefs
from app.auth.users import User
from app.db import get_db
from app.i18n import late, tpl, tr
from app.library import groups
from app.library.organise import Forbidden, update_series
from app.library.service import get_library_service
from app.ui import format as fmt
from app.ui.components.map import GroupChart, GroupMap, SegmentProfile, user_map_config

OnOpen = Callable[[int], Awaitable[None] | None]


@dataclass
class _Col:
    name: str
    label: str
    text: Callable[[dict], str]
    value: Callable[[dict], float | str | None]
    align: str = "right"


TOUR_COLS = [
    _Col("start", "Datum", lambda r: fmt.date(r["start"]), lambda r: r["start"], "left"),
    _Col("distance_m", "Distanz", lambda r: fmt.km(r["distance_m"]), lambda r: r["distance_m"]),
    _Col("moving_s", "in Bewegung", lambda r: fmt.duration(r["moving_s"]), lambda r: r["moving_s"]),
    _Col(
        "speed_kmh",
        "Ø Tempo",
        lambda r: fmt.tempo(r["speed_kmh"], r["_pace"]),
        lambda r: _tempo_value(r["speed_kmh"], r["_pace"]),
    ),
    _Col("ascent_m", "Aufstieg", lambda r: fmt.meters(r["ascent_m"]), lambda r: r["ascent_m"]),
    _Col("hr_avg", "Ø Puls", lambda r: fmt.number(r["hr_avg"], "bpm"), lambda r: r["hr_avg"]),
    _Col(
        "power_avg",
        "Ø Leistung",
        lambda r: fmt.number(r["power_avg"], "W"),
        lambda r: r["power_avg"],
    ),
]
SEGMENT_COLS = [
    _Col("start", "Datum", lambda r: fmt.date(r["start"]), lambda r: r["start"], "left"),
    _Col(
        "elapsed_s", "Zeit", lambda r: fmt.clock(r.get("elapsed_s")), lambda r: r.get("elapsed_s")
    ),
    _Col(
        "behind_s", "Δ Bestzeit", lambda r: _behind(r.get("behind_s")), lambda r: r.get("behind_s")
    ),
    _Col(
        "seg_speed",
        "Ø Tempo",
        lambda r: fmt.tempo(r.get("seg_speed"), r["_pace"]),
        lambda r: _tempo_value(r.get("seg_speed"), r["_pace"]),
    ),
    _Col(
        "seg_ascent",
        "Anstieg",
        lambda r: fmt.meters(r.get("seg_ascent")),
        lambda r: r.get("seg_ascent"),
    ),
    _Col(
        "seg_hr", "Ø Puls", lambda r: fmt.number(r.get("seg_hr"), "bpm"), lambda r: r.get("seg_hr")
    ),
    _Col(
        "seg_power",
        "Ø Leistung",
        lambda r: fmt.number(r.get("seg_power"), "W"),
        lambda r: r.get("seg_power"),
    ),
]

_NAME_CELL = """
<q-td :props="props" class="pf-group-name">
  <span class="pf-swatch" :style="{ background: props.row.color }"></span>
  <span :class="{ 'pf-muted': props.row.hidden }">{{ props.row.name }}</span>
  <q-icon v-if="props.row.src === 'garmin'" name="watch" size="14px" class="q-ml-xs pf-muted" />
  <q-badge v-if="props.row.best" color="primary" class="q-ml-xs">Bestzeit</q-badge>
</q-td>"""
_OPEN_CELL = """
<q-td :props="props" auto-width>
  <q-btn flat round dense size="sm" icon="open_in_full"
         @click.stop="(e) => e.view.pfEmit(e, 'open', props.row.id)">
    <q-tooltip>Details</q-tooltip></q-btn>
</q-td>"""
_ACTIONS_CELL = """
<q-td :props="props" auto-width>
  <q-btn flat round dense size="sm" :icon="props.row.hidden ? 'visibility_off' : 'visibility'"
         @click.stop="(e) => e.view.pfEmit(e, 'toggle', props.row.id)">
    <q-tooltip>{{ props.row.hidden ? 'Einblenden' : 'Ausblenden' }}</q-tooltip></q-btn>
  <q-btn flat round dense size="sm" icon="open_in_full"
         @click.stop="(e) => e.view.pfEmit(e, 'open', props.row.id)">
    <q-tooltip>Details</q-tooltip></q-btn>
</q-td>"""


def _tempo_value(kmh: float | None, pace: bool) -> float | None:
    """Sort value: km/h, or seconds per km for pace (so ascending is faster either way up)."""
    if not kmh:
        return None
    return round(3600 / kmh, 1) if pace else kmh


def _day(ts: float) -> int:
    return int(ts // 86400)


def _behind(seconds: float | None) -> str:
    if seconds is None:
        return "–"
    return tr("Bestzeit") if seconds < 0.5 else "+" + fmt.clock(seconds)


@dataclass
class _State:
    rows: list[dict] = field(default_factory=list)
    efforts: dict[int, dict] = field(default_factory=dict)
    segment: dict | None = None  # {"a": [lat, lon], "b": [lat, lon]}
    ref_m: float = 0.0
    picking: str | None = None
    focus: int | None = None
    saved_id: int | None = None
    days: tuple[int, int] | None = None  # date range (days since 1970), None: all


class GroupDialog:
    def __init__(
        self,
        user: User,
        *,
        series_id: int | None = None,
        segment: groups.Segment | None = None,
        items: list[int] | None = None,
        title: str = "",
        focus: int | None = None,
        on_open: OnOpen,
        on_changed: Callable[[], None],
    ) -> None:
        self.user = user
        # a plain list of tours (e.g. one bar of the statistics): no segments, no group actions
        self.item_ids = items
        self.list_title = title
        self.db = get_db()
        self.series_id = series_id
        self.on_open = on_open
        self.on_changed = on_changed
        self.state = _State(focus=focus)
        self.known: list[dict] | None = None  # saved segments the tours ride (map hint)
        self.pace = False
        if segment is not None:
            self.state.segment = {"a": list(segment.a), "b": list(segment.b)}
            self.state.ref_m = segment.distance_m
            self.state.saved_id = segment.id
        self.saved = segment

    # ------------------------------------------------------------ building

    async def open(self) -> None:
        with self.db.connect() as conn:
            group = groups.get_group(conn, self.user.id, self.series_id) if self.series_id else None
        if self.series_id and group is None:
            ui.notify(tr("Diese Gruppe gibt es nicht mehr."), type="warning")
            return
        if group:
            self.series_id = group.id  # a merged part opens the group it was merged into
        # at the page root: the button that opened it may sit in a list that gets rebuilt
        with (
            ui.context.client.layout,
            ui.dialog().props(':maximized="window.innerWidth < 800"') as self.dialog,
            ui.card().classes("w-full max-w-6xl p-0 gap-0"),
        ):
            with ui.row().classes("w-full items-center no-wrap gap-2 px-4 pt-3 pb-2"):
                icon = "repeat" if group else "bar_chart" if self.item_ids is not None else "flag"
                ui.icon(icon, size="sm").classes("text-primary")
                saved = self.saved.name if self.saved else self.list_title
                title = group.name if group else saved
                self.title = ui.input(value=title).props("borderless dense")
                if self.item_ids is not None:
                    self.title.props("readonly")
                self.title.props(remove="outlined")
                self.title.props("input-class='text-xl font-semibold'").classes("flex-1")
                self.title.on("blur", self.rename).on("keydown.enter", self.rename)
                self.title.mark("group-title")
                if group:
                    self.hide_btn = (
                        ui.button(
                            icon="visibility_off" if not group.hidden else "visibility",
                            on_click=self.toggle_group,
                        )
                        .props("flat round")
                        .classes("text-grey-8")
                        .mark("group-hide")
                    )
                    self.hide_btn.tooltip(tr("Ganze Gruppe auf der Karte aus-/einblenden"))
                    self.group_hidden = group.hidden
                elif self.saved:
                    ui.button(icon="delete", on_click=self.delete_segment).props(
                        "flat round"
                    ).classes("text-grey-8").tooltip(tr("Abschnitt löschen")).mark("segment-delete")
                ui.button(icon="close", on_click=self.dialog.close).props("flat round").classes(
                    "text-grey-8"
                )
            with ui.column().classes("w-full gap-3 px-4 pb-5"):
                with ui.row().classes("w-full items-center no-wrap gap-2 -mt-2"):
                    self.summary = (
                        ui.label().classes("text-sm pf-muted flex-1").mark("group-summary")
                    )
                    # tempo as km/h or min/km, remembered per activity type (running: min/km)
                    self.pace_toggle = ui.toggle(
                        {False: "km/h", True: "min/km"}, value=False, on_change=self.set_pace
                    ).props("dense no-caps unelevated size=sm toggle-color=primary")
                    self.pace_toggle.mark("pace-toggle")
                self.map = GroupMap(
                    map_config=user_map_config(self.user.id), cache_key=f"u{self.user.id}"
                )
                self.map.on("pick", self.on_pick).on(
                    "select", lambda e: self.set_focus(e.args["id"])
                ).on("segment", lambda e: self.on_known(e.args["id"]))
                self.segment_bar = ui.row().classes("w-full items-center gap-2")
                # time range for the chart, table and map: applied when the handle is let go
                with ui.row().classes("w-full items-center no-wrap gap-3") as self.date_row:
                    ui.label(tr("Zeitraum")).classes("text-sm font-medium")
                    self.date_slider = ui.range(min=0, max=1, step=1, value={"min": 0, "max": 1})
                    self.date_slider.props("dense").classes("flex-1 pf-range")
                    self.date_slider.on("change", self.set_dates).mark("group-dates")
                    self.date_label = ui.label().classes("text-sm pf-muted whitespace-nowrap")
                self.date_row.set_visibility(False)
                self._date_bounds: tuple[int, int] | None = None
                # the stretch's elevation and incline, on the focused tour (only with a segment)
                self.profile = SegmentProfile().classes("w-full").mark("segment-profile")
                # map and profile show each other's hovered position (browser events only)
                self.map._props["channel"] = self.profile._props["channel"] = f"seg{self.map.id}"
                self.profile.set_visibility(False)
                self.chart = GroupChart().classes("w-full").mark("group-chart")
                self.chart.on("select", lambda e: self.set_focus(e.args["id"]))
                self._sorted_for: str | None = None
                self.table = (
                    ui.table(
                        columns=[],
                        rows=[],
                        row_key="id",
                        selection="multiple",
                        on_select=lambda _: self.render_segment_bar(),
                    )
                    .props(
                        "flat dense binary-state-sort :rows-per-page-options='[0]' hide-pagination "
                        ":table-row-class-fn=\"row => row.focus ? 'pf-row-focus' : ''\""
                    )
                    .classes("w-full pf-group-table")
                    .mark("group-table")
                )
                self.table.on("rowClick", lambda e: self.set_focus(e.args[1]["id"]))
                self.table.on("toggle", lambda e: self.toggle_member(e.args))
                self.table.on("open", lambda e: self.open_item(e.args))
                if group:
                    with ui.row().classes("w-full justify-end gap-2"):
                        # only when tours of the group are hidden (eye in the table)
                        self.show_all_btn = (
                            ui.button(
                                tr("Alle Touren einblenden"),
                                icon="visibility",
                                on_click=self.show_all,
                            )
                            .props("flat no-caps")
                            .mark("group-show-all")
                        )
                        self.show_all_btn.set_visibility(False)
        self.dialog.on("hide", self.dialog.delete)
        self.dialog.open()
        await self.load()

    def _main_type(self) -> str | None:
        counts: dict[str, int] = {}
        for r in self.state.rows:
            counts[r.get("type_key") or "other"] = counts.get(r.get("type_key") or "other", 0) + 1
        return max(counts, key=lambda k: counts[k]) if counts else None

    def set_pace(self, e) -> None:
        if bool(e.value) == self.pace:
            return
        self.pace = bool(e.value)
        with self.db.transaction() as conn:
            prefs.set_pace(conn, self.user.id, self._main_type(), self.pace)
        self.render()

    async def load(self) -> None:
        s = self.state
        if self.item_ids is not None:
            with self.db.connect() as conn:
                s.rows = groups.collection(conn, self.user.id, self.item_ids)
            if s.focus not in {r["id"] for r in s.rows}:
                s.focus = s.rows[0]["id"] if s.rows else None
        elif self.series_id:
            with self.db.connect() as conn:
                s.rows = groups.members(conn, self.user.id, self.series_id)
            if s.focus not in {r["id"] for r in s.rows}:
                s.focus = s.rows[0]["id"] if s.rows else None
            if s.segment and s.segment.get("b"):
                await self.compute(among=[r["id"] for r in s.rows])
        elif s.segment:
            await self.compute(among=None)  # saved segment: the whole library
        with self.db.connect() as conn:
            self.pace = self._main_type() in prefs.pace_types(conn, self.user.id)
        self.pace_toggle.set_value(self.pace)
        self.render()
        if self.item_ids is None:  # not for a plain list of tours (no segments there)
            background_tasks.create(self.load_known(), name="known segments")

    async def load_known(self) -> None:
        """The saved segments the shown tours ride from A to B (cached efforts, so cheap after
        the first time): shown lightly on the map, a click activates one."""
        ids = [r["id"] for r in self.state.rows]
        try:
            self.known = await groups.segments_on(
                self.db, get_library_service().pool, self.user.id, ids
            )
        except Exception:  # only a hint: the dialog works without it
            return
        if self.map.is_deleted:  # closed meanwhile
            return
        self.render_known()
        self.render_segment_bar()  # the list of saved segments: only those ridden A -> B

    def render_known(self) -> None:
        self.map.show_known([
            {"id": k["id"], "name": k["name"], "label": fmt.km(k["distance_m"]),
             "a": k["a"], "b": k["b"], "via": list(k["passes"])}
            for k in self.known or [] if k["id"] != self.state.saved_id
        ])  # fmt: skip

    async def on_known(self, segment_id: int) -> None:
        if self.series_id:  # in a group: evaluate it on the group's tours
            await self.apply_saved(segment_id)
            return
        self.dialog.close()  # a saved segment: open the other one (deleted when hidden)
        with ui.context.client.layout:
            await open_segment(self.user, segment_id, focus=self.state.focus,
                               on_open=self.on_open, on_changed=self.on_changed)  # fmt: skip

    async def compute(self, among: list[int] | None) -> None:
        s = self.state
        assert s.segment and s.segment.get("a") and s.segment.get("b")
        self.summary.text = tr("Abschnitt wird ausgewertet …")
        try:
            found = await groups.efforts(
                self.db,
                get_library_service().pool,
                self.user.id,
                tuple(s.segment["a"]),
                tuple(s.segment["b"]),
                s.ref_m,
                among=among,
                cache=s.saved_id,
            )
        except Exception as e:  # unreadable files must not break the dialog
            ui.notify(tr("Auswertung fehlgeschlagen: {0}", e), type="negative")
            found = []
        s.efforts = {e["id"]: e for e in found}
        if among is not None and found and s.focus not in s.efforts:
            s.focus = found[0]["id"]
        if among is None:  # saved segment: the tours on it are the rows
            with self.db.connect() as conn:
                hidden = {
                    r["id"]: r["hidden"]
                    for r in groups.visibility(conn, self.user.id, list(s.efforts))
                }
            s.rows = [{**e, "hidden": hidden.get(e["id"], False)} for e in found]
            if s.focus not in s.efforts:
                s.focus = found[0]["id"] if found else None

    # ------------------------------------------------------------ rendering

    def render(self) -> None:
        s = self.state
        seg_on = bool(s.segment and s.segment.get("b"))
        # the profile on the focused tour - or the first one that rides it
        on_it = s.focus if s.focus in s.efforts else next(iter(s.efforts), None)
        self.profile.set_visibility(seg_on and on_it is not None)
        if seg_on and on_it is not None:
            assert s.segment
            self.profile.show(on_it, list(s.segment["a"]), list(s.segment["b"]))
        cols = SEGMENT_COLS if seg_on else TOUR_COLS
        # with a segment: only the tours that ride it from A to B (not the way back)
        rows = [r for r in s.rows if r["id"] in s.efforts] if seg_on else s.rows
        self._update_dates(rows)
        if s.days is not None:
            lo, hi = s.days
            rows = [r for r in rows if r.get("start") and lo <= _day(r["start"]) <= hi]
        best = min((e["elapsed_s"] for e in s.efforts.values()), default=None) if seg_on else None
        table_rows = []
        for r in rows:
            row = dict(r)
            e = s.efforts.get(r["id"]) if seg_on else None
            if seg_on:
                row["start"] = (e or {}).get("start", r.get("start"))
                row["elapsed_s"] = e["elapsed_s"] if e else None
                row["behind_s"] = e["elapsed_s"] - best if e and best is not None else None
                row["seg_speed"] = e["speed_kmh"] if e else None
                row["seg_ascent"] = e["ascent_m"] if e else None
                row["seg_hr"] = e["hr_avg"] if e else None
                row["seg_power"] = e["power_avg"] if e else None
                row["best"] = bool(e) and row["behind_s"] is not None and row["behind_s"] < 0.5
            row["focus"] = r["id"] == s.focus
            row["_pace"] = self.pace
            # the km/h value itself: the column below replaces it by its sort value (s/km
            # with pace), the chart converts on its own
            row["_kmh"] = row.get("seg_speed") if seg_on else row.get("speed_kmh")
            for c in cols:
                row[f"{c.name}_txt"] = c.text(row)
                row[c.name] = c.value(row)
            table_rows.append(row)
        # columns without any value (no heart rate, no power meter) are left out
        shown = [
            c
            for c in cols
            if c.name in ("start", "elapsed_s", "behind_s", "distance_m")
            or any(row.get(c.name) is not None for row in table_rows)
        ]
        columns = [
            {"name": "name", "label": "Tour", "field": "name", "align": "left", "sortable": True}
        ]
        columns[0:0] = [
            {
                "name": shown[0].name,
                "label": tr(shown[0].label),
                "field": shown[0].name,
                "align": "left",
                "sortable": True,
            }
        ]
        for c in shown[1:]:
            columns.append(
                {
                    "name": c.name,
                    "label": tr(c.label),
                    "field": c.name,
                    "align": c.align,
                    "sortable": True,
                }
            )
        if self.series_id or self.item_ids is not None:
            columns.append({"name": "actions", "label": "", "field": "id", "align": "right"})
        self.table.columns = columns
        self.table.rows = table_rows
        mode = "segment" if seg_on else f"tours-{self.pace}"
        if self._sorted_for != mode:  # default order per mode; the user's own sorting stays
            self._sorted_for = mode
            self.table._props["pagination"] = (
                {"sortBy": "elapsed_s", "descending": False, "rowsPerPage": 0}  # fastest first
                if seg_on
                # fastest first: km/h descending, or seconds per km ascending
                else {"sortBy": "speed_kmh", "descending": not self.pace, "rowsPerPage": 0}
                if self.series_id
                else {"sortBy": "start", "descending": True, "rowsPerPage": 0}  # newest first
            )
        self.chart.show(
            [
                {"id": r["id"], "start": r["start"], "name": r["name"], "color": r["color"],
                 "time": r["elapsed_s" if seg_on else "moving_s"],
                 "speed": r["_kmh"],
                 "hr": r["seg_hr" if seg_on else "hr_avg"],
                 "power": r["seg_power" if seg_on else "power_avg"]}
                for r in table_rows
                if not r["hidden"]  # hidden in the table: no point in the chart either
            ],
            tr("Zeit") if seg_on else tr("Zeit in Bewegung"),
            s.focus,
            self.pace,
            self.item_ids is None,  # a plain list: different routes, no "best"
        )  # fmt: skip
        # nulls sort last in both directions
        self.table._props[":sort-method"] = (
            "(rows, by, desc) => [...rows].sort((a, b) => { const x = a[by], y = b[by];"
            " if (x == null && y == null) return 0; if (x == null) return 1;"
            " if (y == null) return -1;"
            " const r = typeof x === 'string' ? x.localeCompare(y) : x - y;"
            " return desc ? -r : r; })"
        )
        self.table.add_slot("body-cell-name", tpl(_NAME_CELL))
        for c in shown:
            self.table.add_slot(
                f"body-cell-{c.name}",
                f'<q-td :props="props" :class="{{ \'pf-best\': props.row.best && '
                f"'{c.name}' === 'elapsed_s' }}\">{{{{ props.row.{c.name}_txt }}}}</q-td>",
            )
        if self.series_id:
            self.table.add_slot("body-cell-actions", tpl(_ACTIONS_CELL))
        elif self.item_ids is not None:
            self.table.add_slot("body-cell-actions", tpl(_OPEN_CELL))
        self.table.update()

        ids = [r["id"] for r in rows]
        self.map.show(
            ids,
            {r["id"]: r["color"] for r in rows},
            [r["id"] for r in rows if r["hidden"]],
            s.focus,
            s.segment,
            s.picking,
        )
        n = len(rows)
        if seg_on:
            done = len(s.efforts)
            where = tr("in dieser Gruppe") if self.series_id else tr("in der Bibliothek")
            self.summary.text = (
                tr(
                    "Abschnitt {0} · {1} von {2} Touren {3} fahren ihn von A nach B",
                    fmt.km(s.ref_m),
                    done,
                    len(s.rows),
                    where,
                )
                if self.series_id
                else tr("Abschnitt {0} · {1} Touren {2}", fmt.km(s.ref_m), done, where)
            )
        elif self.item_ids is not None:
            km = sum(r["distance_m"] or 0 for r in rows)
            self.summary.text = f"{n} {'Tour' if n == 1 else tr('Touren')} · {fmt.km(km)}"
        else:
            self.summary.text = tr("{0} ähnliche Touren · gleiche Strecke, gleiche Richtung", n)
        self.render_segment_bar()
        self.render_known()

    def _update_dates(self, rows: list[dict]) -> None:
        """Slider bounds from the tours' days; a new set of tours starts with the whole range."""
        days = [_day(r["start"]) for r in rows if r.get("start")]
        bounds = (min(days), max(days)) if days else None
        if bounds != self._date_bounds:
            self._date_bounds = bounds
            self.state.days = None
            if bounds:
                self.date_slider.min, self.date_slider.max = bounds
                self.date_slider.set_value({"min": bounds[0], "max": bounds[1]})
                self.date_slider.update()
        self.date_row.set_visibility(bool(bounds) and bounds[1] - bounds[0] >= 7)
        if bounds:
            lo, hi = self.state.days or bounds
            self.date_label.text = f"{fmt.date(lo * 86400)} – {fmt.date(hi * 86400)}"
        if hasattr(self, "show_all_btn"):
            self.show_all_btn.set_visibility(any(r["hidden"] for r in self.state.rows))

    def set_dates(self, e) -> None:
        value = e.args if isinstance(e.args, dict) else self.date_slider.value
        if not self._date_bounds or not value:
            return
        lo, hi = int(value["min"]), int(value["max"])
        self.state.days = None if (lo, hi) == self._date_bounds else (lo, hi)
        self.render()

    def _race_entries(self) -> list[dict]:
        rows = {r["id"]: r for r in self.table.rows}
        return [
            {"id": r["id"], "color": rows[r["id"]]["color"],
             "name": f"{fmt.date(rows[r['id']]['start'])} {rows[r['id']]['name']}"}
            for r in self.table.selected or [] if r.get("id") in rows
        ]  # fmt: skip

    def start_race(self) -> None:
        entries = self._race_entries()
        if len(entries) < 2:
            ui.notify(tr("Für ein Rennen mindestens zwei Touren in der Tabelle auswählen."))
            return
        self.map.run_method("startRace", entries)

    def render_segment_bar(self) -> None:
        s = self.state
        self.segment_bar.clear()
        with self.segment_bar:
            if not s.picking:
                n = len(self._race_entries())
                race = ui.button(tr("Rennen ({0})", n) if n else tr("Rennen"), icon="sports_score",
                                 on_click=self.start_race)  # fmt: skip
                race.props("outline dense no-caps").mark("group-race")
                race.tooltip(
                    tr("Gewählte Touren (Häkchen in der Tabelle) gleichzeitig starten lassen")
                    + (tr(" – nur auf dem gewählten Abschnitt") if s.segment and s.segment.get("b")
                       else "")
                )  # fmt: skip
                if n < 2:
                    race.props("disable")
            if s.picking:
                ui.label(
                    tr("Tippe auf der Karte auf den Anfang (A)")
                    if s.picking == "a"
                    else tr("… und jetzt auf das Ende (B)")
                ).classes("text-sm")
                ui.button(tr("Abbrechen"), on_click=self.cancel_pick).props("flat dense no-caps")
                return
            if not self.series_id:
                return  # a saved segment: A and B are fixed
            ui.button(tr("Abschnitt wählen"), icon="straighten", on_click=self.start_pick).props(
                "outline dense no-caps"
            ).mark("segment-pick").tooltip(
                tr(
                    "Anfang und Ende einer Stelle (z. B. eines Anstiegs) auf der Karte antippen – "
                    "die Tabelle zeigt dann nur diesen Abschnitt"
                )
            )
            with self.db.connect() as conn:
                saved = groups.segments_for_group(conn, self.user.id, self.series_id)
            if self.known is not None:  # evaluated: only those the tours ride from A to B
                ridden = {k["id"] for k in self.known} | {s.saved_id}
                saved = [seg for seg in saved if seg.id in ridden]
            if saved:
                options = {seg.id: seg.name for seg in saved}
                ui.select(
                    options,
                    value=s.saved_id,
                    label=tr("Gespeicherte Abschnitte"),
                    on_change=lambda e: self.apply_saved(e.value),
                ).props("dense outlined clearable").classes("w-56").mark("segment-saved")
            if s.segment and s.segment.get("b"):
                if s.saved_id is None:
                    ui.button(
                        tr("Als Favorit speichern"), icon="star", on_click=self.save_dialog
                    ).props("flat dense no-caps").mark("segment-save")
                ui.button(tr("Ganze Touren"), icon="close", on_click=self.clear_segment).props(
                    "flat dense no-caps"
                ).mark("segment-clear")

    # ------------------------------------------------------------ actions

    def set_focus(self, item_id: int) -> None:
        if self.state.picking:
            return
        self.state.focus = item_id
        self.render()

    def start_pick(self) -> None:
        self.state.picking, self.state.segment, self.state.efforts = "a", None, {}
        self.state.saved_id = None
        self.render()

    def cancel_pick(self) -> None:
        self.state.picking = None
        self.state.segment = None
        self.render()

    async def on_pick(self, e) -> None:
        s = self.state
        point = [e.args["lat"], e.args["lon"]]
        if e.args.get("which") == "a" or s.segment is None:
            s.segment, s.picking = {"a": point}, "b"
            self.render()
            return
        s.segment["b"], s.picking = point, None
        with self.db.connect() as conn:
            s.ref_m = groups.segment_length(conn, s.focus or 0, s.segment["a"], point)
        if s.ref_m < 50:
            ui.notify(
                tr("Der Abschnitt ist zu kurz – bitte weiter auseinander tippen."), type="warning"
            )
            s.segment, s.picking = None, None
            self.render()
            return
        await self.compute(among=[r["id"] for r in s.rows])
        self.render()

    async def apply_saved(self, segment_id: int | None) -> None:
        s = self.state
        if segment_id is None:
            self.clear_segment()
            return
        with self.db.connect() as conn:
            seg = groups.get_segment(conn, self.user.id, segment_id)
        if seg is None:
            return
        s.segment, s.ref_m, s.saved_id = (
            {"a": list(seg.a), "b": list(seg.b)},
            seg.distance_m,
            seg.id,
        )
        await self.compute(among=[r["id"] for r in s.rows])
        self.render()

    def clear_segment(self) -> None:
        self.state.segment, self.state.efforts, self.state.saved_id = None, {}, None
        self.render()

    def save_dialog(self) -> None:
        with ui.dialog() as dialog, ui.card().classes("w-full max-w-sm p-5 gap-4"):
            ui.label(tr("Abschnitt als Favorit speichern")).classes("text-lg font-medium")
            name = ui.input("Name", placeholder=tr("z. B. Kirchberg-Anstieg")).props("autofocus")
            name.classes("w-full").mark("segment-name")

            def ok() -> None:
                s = self.state
                assert s.segment
                try:
                    s.saved_id = groups.save_segment(
                        self.db,
                        self.user,
                        name.value or "",
                        tuple(s.segment["a"]),
                        tuple(s.segment["b"]),
                        s.ref_m,
                        self.series_id,
                    )
                except ValueError as err:
                    ui.notify(late(err), type="warning")
                    return
                dialog.close()
                ui.notify(
                    tr("Gespeichert – unter „Abschnitte“ in der Seitenleiste."), type="positive"
                )
                self.render()
                self.on_changed()
                # the new favourite joins the hints (and its evaluation the cache)
                background_tasks.create(self.load_known(), name="known segments")

            name.on("keydown.enter", ok)
            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(tr("Abbrechen"), on_click=dialog.close).props("flat")
                ui.button(tr("Speichern"), on_click=ok).mark("segment-save-ok")
        dialog.on("hide", dialog.delete)
        dialog.open()

    def _visibility(self, show: set[int] | None, hide: set[int]) -> None:
        try:
            groups.set_member_visibility(self.db, self.user, self.series_id or 0, show, hide)
        except Forbidden as e:
            ui.notify(late(e), type="negative")
            return
        with self.db.connect() as conn:
            fresh = {
                r["id"]: r["hidden"]
                for r in groups.members(conn, self.user.id, self.series_id or 0)
            }
        for r in self.state.rows:
            r["hidden"] = fresh.get(r["id"], r["hidden"])
        self.render()
        self.on_changed()

    def toggle_member(self, item_id: int) -> None:
        row = next((r for r in self.state.rows if r["id"] == item_id), None)
        if row is not None:
            self._visibility(
                set() if not row["hidden"] else {item_id}, {item_id} if not row["hidden"] else set()
            )

    def show_all(self) -> None:
        self._visibility(None, set())

    async def toggle_group(self) -> None:
        assert self.series_id
        self.group_hidden = not self.group_hidden
        await run.io_bound(
            update_series, self.db, self.user, self.series_id, hidden=self.group_hidden
        )
        self.hide_btn.props(f"icon={'visibility' if self.group_hidden else 'visibility_off'}")
        ui.notify(tr("Gruppe ausgeblendet.") if self.group_hidden else tr("Gruppe eingeblendet."))
        self.on_changed()

    def rename(self) -> None:
        if self.item_ids is not None:
            return
        name = (self.title.value or "").strip()
        try:
            if self.series_id:
                update_series(self.db, self.user, self.series_id, name=name)
            elif self.saved:
                groups.rename_segment(self.db, self.user, self.saved.id, name)
        except (ValueError, Forbidden) as e:
            ui.notify(late(e), type="warning")
            return
        self.on_changed()

    def delete_segment(self) -> None:
        if self.saved is None:
            return
        groups.delete_segment(self.db, self.user, self.saved.id)
        ui.notify(tr("Abschnitt gelöscht."))
        self.dialog.close()
        self.on_changed()

    async def open_item(self, item_id: int) -> None:
        """The tour's detail on top of this dialog: closing it (or "Zurück …") comes back here."""
        from app.ui.detail import open_detail  # detail links to groups as well

        async def saved() -> None:
            self.on_changed()
            if not self.dialog.is_deleted:
                await self.load()  # a new title or type shows in the table

        back = (
            tr("Zur Gruppe") if self.series_id
            else tr("Zur Liste") if self.item_ids is not None
            else tr("Zum Abschnitt")
        )  # fmt: skip
        with ui.context.client.layout:
            await open_detail(self.user, item_id, saved, back=back, from_group=self.series_id)


async def open_group(
    user: User,
    series_id: int,
    *,
    focus: int | None,
    on_open: OnOpen,
    on_changed: Callable[[], None],
) -> None:
    await GroupDialog(
        user, series_id=series_id, focus=focus, on_open=on_open, on_changed=on_changed
    ).open()


async def open_list(
    user: User, item_ids: list[int], title: str, *, on_open: OnOpen,
    on_changed: Callable[[], None],
) -> None:  # fmt: skip
    """Tours side by side without segments - e.g. one bar of the statistics chart."""
    await GroupDialog(
        user, items=item_ids, title=title, on_open=on_open, on_changed=on_changed
    ).open()


async def open_segment(
    user: User,
    segment_id: int,
    *,
    focus: int | None = None,
    on_open: OnOpen,
    on_changed: Callable[[], None],
) -> None:
    with get_db().connect() as conn:
        seg = groups.get_segment(conn, user.id, segment_id)
    if seg is None:
        ui.notify(tr("Diesen Abschnitt gibt es nicht mehr."), type="warning")
        return
    await GroupDialog(user, segment=seg, focus=focus, on_open=on_open, on_changed=on_changed).open()
