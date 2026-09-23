"""Activity types and POI icons: raw values from GPX/KML/Locus/Garmin -> Pathifier keys.

Icons are Material Symbols names (the icon set is still an open question in ROADMAP.md).
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class ActivityType:
    key: str
    name: str
    icon: str
    color: str


# seeded into activity_types by migration 0002; keep in sync
ACTIVITY_TYPES = [
    ActivityType("hiking", "Wandern", "hiking", "#C2410C"),
    ActivityType("walking", "Spazieren", "directions_walk", "#B45309"),
    ActivityType("running", "Laufen", "directions_run", "#DC2626"),
    ActivityType("trail_running", "Traillauf", "directions_run", "#9F1239"),
    ActivityType("cycling", "Rad", "directions_bike", "#1D4ED8"),
    ActivityType("mtb", "Mountainbike", "pedal_bike", "#0F766E"),
    ActivityType("ski", "Ski", "downhill_skiing", "#0369A1"),
    ActivityType("water", "Wasser", "kayaking", "#0E7490"),
    ActivityType("other", "Sonstiges", "route", "#475569"),
]
TYPE_KEYS = {t.key for t in ACTIVITY_TYPES}

_TYPE_ALIASES = {
    "hiking": ["hike", "wandern", "wanderung", "mountaineering", "bergsteigen", "trekking"],
    "walking": ["walk", "spazieren", "spaziergang", "gehen", "nordic_walking"],
    "running": ["run", "laufen", "joggen", "jogging", "street_running", "track_running"],
    "trail_running": ["trailrunning", "trail_run", "traillauf"],
    "cycling": [
        "bike",
        "biking",
        "ride",
        "road_biking",
        "road_cycling",
        "rennrad",
        "radfahren",
        "rad",
        "e_bike",
        "ebike",
        "e_biking",
        "gravel_cycling",
        "commuting",
        "commute",
    ],
    "mtb": ["mountain_biking", "mountainbike", "mountain_bike", "mtb_ride", "downhill_biking"],
    "ski": [
        "skiing",
        "alpine_skiing",
        "backcountry_skiing",
        "ski_touring",
        "skitour",
        "cross_country_skiing",
        "langlauf",
        "snowboarding",
        "snowshoeing",
    ],
    "water": [
        "kayaking",
        "paddling",
        "canoeing",
        "swimming",
        "sup",
        "stand_up_paddleboarding",
        "rowing",
        "open_water_swimming",
    ],
}
_TYPE_LOOKUP = {alias: key for key, aliases in _TYPE_ALIASES.items() for alias in [key, *aliases]}


def _norm(raw: str) -> str:
    return raw.strip().lower().replace("-", "_").replace(" ", "_")


def map_activity_type(raw: str | None) -> str:
    if not raw:
        return "other"
    return _TYPE_LOOKUP.get(_norm(raw), "other")


# first keyword found in sym / Locus icon path / Garmin symbol name wins
_POI_ICONS = [
    (("hut", "huette", "hütte", "lodging", "hotel", "shelter", "alpine"), "cabin"),
    (("parking", "parkplatz"), "local_parking"),
    (("summit", "peak", "gipfel", "mountain"), "landscape"),
    (("water", "drinking", "brunnen", "spring", "quelle"), "water_drop"),
    (("view", "scenic", "aussicht"), "visibility"),
    (("camp", "zelt", "tent"), "holiday_village"),
    (("restaurant", "food", "gasthof", "cafe", "bar", "pub", "beer", "biergarten"), "restaurant"),
    (("bus", "tram"), "directions_bus"),
    (("train", "rail", "bahn", "station"), "train"),
    (("church", "chapel", "kirche", "kapelle"), "church"),
    (("info", "information"), "info"),
    (("bike", "bicycle", "rad"), "pedal_bike"),
    (("photo", "camera", "foto"), "photo_camera"),
    (("danger", "warning", "achtung"), "warning"),
]
DEFAULT_POI_ICON = "place"


def map_poi_icon(raw: str | None) -> str:
    if not raw:
        return DEFAULT_POI_ICON
    value = raw.lower()
    for keywords, icon in _POI_ICONS:
        if any(k in value for k in keywords):
            return icon
    return DEFAULT_POI_ICON
