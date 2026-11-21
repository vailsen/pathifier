from pathlib import Path

from nicegui import ui

from app import maps, prefs
from app.config import get_settings
from app.db import get_db

JS_DIR = Path(__file__).resolve().parents[2] / "static" / "js"


class OverviewMap(ui.element, component=JS_DIR / "pathifier_map.js"):
    """MapLibre overview incl. filters and result list (all client-side).

    Events: ``select`` ({id}), ``open`` ({id}), ``loaded`` ({total}),
    ``save-filter`` ({filter}) when the user wants to keep the current filter as smart folder.
    """

    def __init__(
        self, *, map_config: dict, cache_key: str, photos_url: str = "", geocoder: str = "photon",
        user_id: int | None = None,
    ) -> None:  # fmt: skip
        super().__init__()
        self.user_id = user_id
        self.sources_changed: list = []  # callbacks (the trees fade switched-off sections)
        if user_id is not None:
            # display settings and switched-off sections live on the server (all devices)
            with get_db().connect() as conn:
                self._props["viewPrefs"] = prefs.map_view(conn, user_id)
                self._props["hiddenSources"] = prefs.hidden_sources(conn, user_id)
                # layer "Einkehr": the user's preferred places stand out
                self._props["stopWords"] = prefs.stop_words(conn, user_id)
            self.on("view-prefs", self._save_view)
            self.on("sources", self._on_sources)
        self._props["geocoder"] = geocoder  # photon | nominatim | off
        self._props["mapConfig"] = map_config
        self._props["cacheKey"] = cache_key
        self._props["photosUrl"] = photos_url  # empty: no Immich, no photo layer toggle
        from app.routing.service import get_routing_service

        self._props["planning"] = get_routing_service().enabled()

    def _save_view(self, e) -> None:
        if self.user_id is None:
            return
        with get_db().transaction() as conn:
            prefs.set_map_view(conn, self.user_id, e.args)

    def _on_sources(self, e) -> None:
        source, hidden = e.args.get("source"), bool(e.args.get("hidden"))
        if source in prefs.SOURCES:
            self.set_source_hidden(source, hidden)

    def source_hidden(self, source: str) -> bool:
        return source in (self._props.get("hiddenSources") or [])

    def set_source_hidden(self, source: str, hidden: bool) -> None:
        """Switch a whole section (library / Garmin) off or on, for this user everywhere."""
        if self.user_id is None:
            return
        with get_db().transaction() as conn:
            self._props["hiddenSources"] = prefs.set_source_hidden(
                conn, self.user_id, source, hidden
            )
        self.update()
        for callback in self.sources_changed:
            callback()

    def fly_to(self, item_id: int) -> None:
        self.run_method("select", item_id)

    def fit_items(self, item_ids: list[int]) -> None:
        """Fit the map to these items (only ids go over the websocket; geometry is local)."""
        if item_ids:
            self.run_method("fitItems", item_ids)

    def focus(self, item_ids: list[int], label: str) -> None:
        """Only these on the map until "Alle zeigen" (ids only over the websocket)."""
        if item_ids:
            self.run_method("focusOn", item_ids, label)

    def focus_group(self, group_id: int, label: str) -> None:
        self.run_method("focusGroup", group_id, label)

    def refresh(self) -> None:
        self.run_method("refresh")

    def reload_photos(self) -> None:
        """The Immich index changed; the browser revalidates the layer (a 304 if unchanged)."""
        self.run_method("reloadPhotos")

    def apply_filter(self, filter_: dict) -> None:
        """Apply a saved filter (smart folder); the map does the rest client-side."""
        self.run_method("setFilterState", filter_)


class DetailView(ui.element, component=JS_DIR / "pathifier_detail.js"):
    """Full-resolution map + linked charts for one item.

    Events: ``thumbnail`` (screenshot stored), ``photo`` ({id}: a photo marker was clicked),
    ``segment`` ({id}: a known saved segment was clicked).
    """

    def __init__(
        self, *, item_id: int, map_config: dict, color: str, needs_thumbnail: bool,
        photos: list[dict] | None = None, title: str = "",
    ) -> None:  # fmt: skip
        super().__init__()
        self._props["title"] = title  # name and date: shown in the simulation video
        self._props["photos"] = photos or []
        self._props["itemId"] = item_id
        self._props["mapConfig"] = map_config
        self._props["color"] = color
        self._props["needsThumbnail"] = needs_thumbnail

    def show_known(self, known: list[dict]) -> None:
        """Saved segments this tour rides: [{id, name, label, start, elapsed_s}]."""
        self._props["known"] = known
        self.update()


class GroupMap(ui.element, component=JS_DIR / "pathifier_group.js"):
    """Tours of a group (or on a segment) with one in focus and the segment A → B.

    Geometries come from the browser's overview cache; here only ids and state.
    Events: ``pick`` ({which: "a"|"b", lat, lon}) in pick mode, ``select`` ({id}),
    ``segment`` ({id}): a known saved segment was clicked.
    """

    def __init__(self, *, map_config: dict, cache_key: str) -> None:
        super().__init__()
        self._props["mapConfig"] = map_config
        self._props["cacheKey"] = cache_key

    def show(
        self,
        ids: list[int],
        colors: dict[int, str],
        hidden: list[int],
        focus: int | None,
        segment: dict | None,
        picking: str | None,
    ) -> None:
        self._props.update(
            ids=ids, colors={str(k): v for k, v in colors.items()}, hiddenIds=hidden,
            focus=focus, segment=segment, picking=picking,
        )  # fmt: skip
        self.update()

    def show_known(self, known: list[dict]) -> None:
        """Saved segments the tours ride: [{id, name, label, a, b, via}] - ids, no geometry."""
        self._props["known"] = known
        self.update()


class GroupChart(ui.element, component=JS_DIR / "pathifier_groupchart.js"):
    """Progress chart of a group/segment: date vs time, tempo, heart rate or power.
    Events: ``select`` ({id}) when a point is clicked."""

    def __init__(self) -> None:
        super().__init__()
        self._props["points"] = []

    def show(
        self, points: list[dict], time_label: str, focus: int | None, pace: bool = False,
        compare: bool = True,
    ) -> None:  # fmt: skip
        self._props.update(points=points, timeLabel=time_label, focus=focus, pace=pace,
                           compare=compare)  # fmt: skip
        self.update()


class SegmentProfile(ui.element, component=JS_DIR / "pathifier_segprofile.js"):
    """Elevation profile of a segment A -> B on one tour, coloured by incline. Only the tour's
    id and A/B go over the websocket; the streams come over HTTP."""

    def show(self, item_id: int | None, a: list | None, b: list | None) -> None:
        if (self._props.get("itemId"), self._props.get("a"), self._props.get("b")) == (
            item_id,
            a,
            b,
        ):
            return
        self._props.update(itemId=item_id, a=a, b=b)
        self.update()


def user_map_config(user_id: int) -> dict:
    """The map config (basemap + DEM) for this user's map source."""
    with get_db().connect() as conn:
        source = maps.get_source(conn, user_id)
        theme = prefs.map_theme(conn, user_id)
    return maps.map_config(get_settings(), source, theme)


def user_geocoder(user_id: int) -> str:
    """photon | nominatim | off for this user's place search."""
    with get_db().connect() as conn:
        return prefs.geocoder(conn, user_id, get_settings())


class VrView(ui.element, component=JS_DIR / "pathifier_vr.js"):
    """Tours on a terrain model in 3D, and in VR/MR via WebXR (e.g. Meta Quest browser).

    Only ids, names and colours go over the websocket; streams and tiles load over HTTP.
    Events: ``back``.
    """

    def __init__(
        self, *, items: list[dict], map_config: dict, heading: str, sim_id: int | None = None
    ) -> None:
        super().__init__()
        self._props["items"] = items  # [{id, name, color, date}]
        self._props["mapConfig"] = map_config
        self._props["heading"] = heading
        self._props["simId"] = sim_id


class RegionMap(ui.element, component=JS_DIR / "pathifier_regions.js"):
    """Admin: BRouter's rd5 tiles on a map (route planner). Event ``toggle`` ({name})."""

    def __init__(self, *, map_config: dict, readonly: bool = False) -> None:
        super().__init__()
        self._props["mapConfig"] = map_config
        self._props["readonly"] = readonly

    def show(self, available: dict[str, int | None], tiles: list[dict]) -> None:
        """``available``: name -> size on brouter.de; ``tiles``: [{name, state}]."""
        self._props["available"] = available
        self._props["tiles"] = tiles
        self.update()


class Planner(ui.element, component=JS_DIR / "pathifier_planner.js"):
    """Route planner (/plan). Everything runs in the browser over /api/route and /api/plans.
    Events: ``close``, ``saved`` ({id})."""

    def __init__(
        self, *, map_config: dict, plan_id: int | None = None,
        start: tuple[float, float] | None = None, end: tuple[float, float] | None = None,
        loop: bool = False, profile: str | None = None, user_id: int | None = None,
        geocoder: str = "photon",
    ) -> None:  # fmt: skip
        super().__init__()
        self._props["mapConfig"] = map_config
        # the overview map underneath (plan mode): own tours, their filter, explorer tiles
        self._props["cacheKey"] = f"u{user_id}" if user_id is not None else "anon"
        self._props["geocoder"] = geocoder
        if user_id is not None:
            with get_db().connect() as conn:
                self._props["viewPrefs"] = prefs.map_view(conn, user_id)
                self._props["hiddenSources"] = prefs.hidden_sources(conn, user_id)
                self._props["stopWords"] = prefs.stop_words(conn, user_id)
        self._props["planId0"] = plan_id
        self._props["start"] = list(start) if start else None
        self._props["end"] = list(end) if end else None
        self._props["loopStart"] = loop
        self._props["profile0"] = profile
        self._props["template"] = None  # {points, loop, profile} from a tour
