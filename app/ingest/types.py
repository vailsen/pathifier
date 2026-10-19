"""Activity types: raw values from GPX/KML/Locus/Garmin -> Pathifier keys.

Type icons are Material Icons names; POI icons are Garmin symbols (see ``symbols.py``).
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class ActivityType:
    key: str
    name: str
    icon: str
    color: str


# seeded by migration 0002, colours since 0007 (validated palette, see docs); keep in sync
ACTIVITY_TYPES = [
    ActivityType("hiking", "Wandern", "hiking", "#EB6834"),
    ActivityType("walking", "Spazieren", "directions_walk", "#EDA100"),
    ActivityType("running", "Laufen", "directions_run", "#E34948"),
    ActivityType("trail_running", "Traillauf", "directions_run", "#E87BA4"),
    ActivityType("cycling", "Rad", "directions_bike", "#2A78D6"),
    ActivityType("mtb", "Mountainbike", "pedal_bike", "#008300"),
    ActivityType("ski", "Ski", "downhill_skiing", "#1BAF7A"),
    ActivityType("water", "Wasser", "kayaking", "#1F5F99"),
    # indoor activities (mostly without a track; since migration 0026)
    ActivityType("strength", "Kraft", "fitness_center", "#5C3A21"),
    ActivityType("fitness", "Fitness", "sports_gymnastics", "#0B2A73"),
    ActivityType("other", "Sonstiges", "route", "#6B7280"),
]
TYPE_KEYS = {t.key for t in ACTIVITY_TYPES}

_TYPE_ALIASES = {
    "hiking": [
        "hike",
        "wandern",
        "wanderung",
        "mountaineering",
        "bergsteigen",
        "trekking",
        "snowshoeing",
        "snow_shoe_ws",
        "rock_climbing",
    ],
    "walking": ["walk", "spazieren", "spaziergang", "gehen", "nordic_walking"],
    "running": [
        "run",
        "laufen",
        "joggen",
        "jogging",
        "street_running",
        "track_running",
        "ultra_run",
        "virtual_run",
        "treadmill_running",
        "indoor_running",
    ],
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
        "indoor_cycling",
        "virtual_ride",
    ],
    "mtb": [
        "mountain_biking",
        "mountainbike",
        "mountain_bike",
        "mtb_ride",
        "downhill_biking",
        "e_bike_mountain",
        "enduro_mtb",
    ],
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
        "lap_swimming",
        "pool_swimming",
    ],
    "strength": ["strength_training", "krafttraining", "kraft", "weight_training"],
    "fitness": [
        "fitness_equipment",
        "indoor_cardio",
        "cardio",
        "cardio_training",
        "hiit",
        "yoga",
        "pilates",
        "elliptical",
        "stair_climbing",
        "floor_climbing",
        "indoor_rowing",
        "indoor_climbing",
        "bouldering",
        "breathwork",
        "boxing",
        "mobility",
    ],
}
_TYPE_LOOKUP = {alias: key for key, aliases in _TYPE_ALIASES.items() for alias in [key, *aliases]}


def _norm(raw: str) -> str:
    return raw.strip().lower().replace("-", "_").replace(" ", "_")


def map_activity_type(raw: str | None) -> str:
    if not raw:
        return "other"
    return _TYPE_LOOKUP.get(_norm(raw), "other")
