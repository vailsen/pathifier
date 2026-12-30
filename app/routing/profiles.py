"""Planner profiles -> BRouter profiles (docs/ROUTING.md §4.5).

Each planner profile names a BRouter profile plus fixed and user-settable variables. BRouter
takes variables marked ``%name%`` in a profile straight from the request
(``profile:<name>=<value>``, verified in the R0 spike), so parameters need no generated files.
Values must be numbers: booleans are ``1``/``0`` (BRouter 1.7.10 fails on ``true``/``false``).
Only profiles that BRouter does not ship (community profiles, R1) are written into the shared
profile folder (or uploaded to a BRouter on another host).

All profiles use BRouter's stock profiles (MIT, shipped with BRouter 1.7.10).
"""

from dataclasses import dataclass, field
from pathlib import Path

from app.i18n import tr

BRF_DIR = Path(__file__).parent / "brf"


@dataclass(frozen=True)
class Param:
    var: str  # the BRouter variable
    label: str  # UI text (German)
    choices: tuple[tuple[str, str], ...]  # (number, label) in the order shown
    default: str | None = None  # the first choice unless given


@dataclass(frozen=True)
class Profile:
    key: str
    label: str
    icon: str  # Material icon
    brouter: str  # BRouter profile name (stock profiles ship with BRouter)
    type_key: str  # activity type (app/ingest/types.py): pace unit, colour
    fit_sport: str  # FIT course export (an activity type key, see app/ingest/export.py)
    speed_kmh: float  # for straight legs and fallback durations
    fixed: dict[str, str] = field(default_factory=dict)
    params: tuple[Param, ...] = ()
    # a profile of our own (app/routing/brf/<name>.brf), uploaded to BRouter as a custom
    # profile; ``brouter`` is then the stock profile it builds on (used if the upload fails)
    custom: str | None = None


_ELEVATION = Param("consider_elevation", "Höhenmeter", (("0", "neutral"), ("1", "meiden")))
_HIKING_ROUTES = Param("hiking_routes_preference", "Wanderwege",
                       (("0.2", "egal"), ("1.0", "bevorzugen")))  # fmt: skip
_WET = Param("iswet", "Nasse Wege", (("0", "egal"), ("1", "meiden")))


def _sac(default: str) -> Param:
    levels = (("1", "T1"), ("2", "T2"), ("3", "T3"), ("4", "T4"), ("5", "T5"))
    return Param("SAC_scale_limit", tr("Max. Schwierigkeit"),
                 tuple(sorted(levels, key=lambda c: c[0] != default)))  # fmt: skip


PROFILES: dict[str, Profile] = {
    p.key: p
    for p in (
        # BRouter has no plain hiking.brf: hiking-mountain with a SAC limit does both
        Profile(
            "hike",
            "Wandern",
            "hiking",
            "hiking-mountain",
            "hiking",
            "hiking",
            4.0,
            fixed={"SAC_scale_limit": "2", "SAC_scale_preferred": "1"},
            params=(_ELEVATION, _HIKING_ROUTES, _WET),
        ),
        Profile(
            "mountain",
            "Bergwandern",
            "landscape",
            "hiking-mountain",
            "hiking",
            "hiking",
            3.0,
            fixed={"SAC_scale_preferred": "2"},
            params=(_sac("4"), _ELEVATION, _HIKING_ROUTES),
        ),
        Profile(
            "run",
            "Laufen",
            "directions_run",
            "hiking-mountain",
            "running",
            "running",
            10.0,
            fixed={
                "SAC_scale_limit": "1",
                "SAC_scale_preferred": "0",
                "hiking_routes_preference": "0",
            },
            params=(_ELEVATION, _WET),
        ),
        Profile(
            "trail",
            "Trailrunning",
            "directions_run",
            "hiking-mountain",
            "trail_running",
            "trail_running",
            8.0,
            fixed={"SAC_scale_preferred": "2"},
            params=(_sac("3"), _ELEVATION),
        ),
        Profile(
            "bike",
            "Rad",
            "directions_bike",
            "trekking",
            "cycling",
            "cycling",
            18.0,
            custom="pathifier-trekking",
            params=(
                Param("avoid_unsafe", "Hauptstraßen", (("0", "egal"), ("1", "meiden"))),
                Param(
                    "stick_to_cycleroutes",
                    "Radrouten",
                    (("0", "bevorzugen"), ("1", "nur Radrouten")),
                ),
                Param("consider_elevation", "Höhenmeter", (("1", "meiden"), ("0", "neutral"))),
                # downhill on asphalt rather than on loose forest tracks (pathifier-trekking.brf)
                Param("smooth_descents", "Abfahrten", (("0", "egal"), ("1", "auf Asphalt"))),
            ),
        ),
        Profile(
            "road",
            "Rennrad",
            "pedal_bike",
            "fastbike-lowtraffic",
            "cycling",
            "cycling",
            25.0,
            params=(
                Param(
                    "consider_traffic",
                    "Verkehr meiden",
                    (("1", "sehr"), ("0.5", "etwas"), ("0", "egal")),
                ),
                Param("consider_elevation", "Höhenmeter", (("1", "meiden"), ("0", "neutral"))),
            ),
        ),
        Profile(
            "gravel",
            "Gravel",
            "terrain",
            "gravel",
            "cycling",
            "cycling",
            18.0,
            custom="pathifier-gravel",
            params=(
                # "egal" left as everywhere, but gravel bikes want gravel by default
                Param(
                    "prefer_unpaved_paths",
                    "Schotter",
                    (("0", "egal"), ("1", "bevorzugen")),
                    default="1",
                ),
                Param("prefer_cycle_routes", "Radrouten", (("0", "egal"), ("1", "bevorzugen"))),
                Param("avoid_steep_inclines", "Steile Rampen", (("0", "egal"), ("1", "meiden"))),
                Param("avoid_towns", "Orte", (("0", "egal"), ("1", "meiden"))),
                # downhill on asphalt rather than on loose gravel (pathifier-gravel.brf)
                Param("smooth_descents", "Abfahrten", (("0", "egal"), ("1", "auf Asphalt"))),
            ),
        ),
        Profile("mtb", "MTB", "pedal_bike", "mtb", "mtb", "mtb", 12.0),
    )
}


class ProfileError(ValueError):
    pass


def get(key: str) -> Profile:
    try:
        return PROFILES[key]
    except KeyError as e:
        raise ProfileError(tr("Unbekanntes Profil: {0!r}", key)) from e


def defaults(profile: Profile) -> dict[str, str]:
    return {p.var: p.default or p.choices[0][0] for p in profile.params}


def clean_options(profile: Profile, options: dict | None) -> dict[str, str]:
    """Only known variables with allowed values; the rest falls back to the defaults."""
    out = defaults(profile)
    for p in profile.params:
        value = str((options or {}).get(p.var, out[p.var])).lower()
        value = {"true": "1", "false": "0"}.get(value, value)
        if value in {v for v, _ in p.choices}:
            out[p.var] = value
    return out


def request_params(key: str, options: dict | None = None) -> tuple[str, dict[str, str]]:
    """BRouter profile name and the ``profile:<var>`` query parameters for a planner profile.
    For a profile of our own the name is that of the bundled file (the service swaps in the
    id BRouter gave it on upload)."""
    profile = get(key)
    variables = {**clean_options(profile, options), **profile.fixed}
    return profile.custom or profile.brouter, {
        f"profile:{k}": v for k, v in sorted(variables.items())
    }


CUSTOM: dict[str, str] = {p.custom: p.brouter for p in PROFILES.values() if p.custom}


def custom_text(name: str) -> str:
    """The text of a bundled profile (app/routing/brf)."""
    return (BRF_DIR / f"{name}.brf").read_text(encoding="utf-8")
