"""Planner profiles -> BRouter profiles (docs/ROUTING.md §4.5).

Each planner profile names a BRouter profile plus fixed and user-settable variables. BRouter
takes variables marked ``%name%`` in a profile straight from the request
(``profile:<name>=<value>``, verified in the R0 spike), so parameters need no generated files.
Values must be numbers: booleans are ``1``/``0`` (BRouter 1.7.10 fails on ``true``/``false``).
Only profiles that BRouter does not ship (community profiles, R1) are written into the shared
profile folder (or uploaded to a BRouter on another host).

R0 has ``hike`` and ``bike``; the others follow in R1.
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Param:
    var: str  # the BRouter variable
    label: str  # UI text (German)
    choices: tuple[tuple[str, str], ...]  # (number, label); the first is the default


@dataclass(frozen=True)
class Profile:
    key: str
    label: str
    icon: str  # Material icon
    brouter: str  # BRouter profile name (stock profiles ship with BRouter)
    type_key: str  # activity type (app/ingest/types.py): pace unit, colour
    fit_sport: str  # FIT course export
    fixed: dict[str, str] = field(default_factory=dict)
    params: tuple[Param, ...] = ()


_ELEVATION = Param("consider_elevation", "Höhenmeter", (("0", "neutral"), ("1", "meiden")))

PROFILES: dict[str, Profile] = {
    p.key: p
    for p in (
        Profile(
            "hike",
            "Wandern",
            "hiking",
            "hiking-mountain",
            "hiking",
            "hiking",
            # hiking-mountain limited to T2 (mountain hiking, R1, allows up to T4)
            fixed={"SAC_scale_limit": "2", "SAC_scale_preferred": "1"},
            params=(_ELEVATION,),
        ),
        Profile(
            "bike",
            "Rad",
            "directions_bike",
            "trekking",
            "cycling",
            "cycling",
            params=(
                Param("avoid_unsafe", "Hauptstraßen", (("0", "egal"), ("1", "meiden"))),
                Param("consider_elevation", "Höhenmeter", (("1", "meiden"), ("0", "neutral"))),
            ),
        ),
    )
}


class ProfileError(ValueError):
    pass


def get(key: str) -> Profile:
    try:
        return PROFILES[key]
    except KeyError as e:
        raise ProfileError(f"Unbekanntes Profil: {key!r}") from e


def defaults(profile: Profile) -> dict[str, str]:
    return {p.var: p.choices[0][0] for p in profile.params}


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
    """BRouter profile name and the ``profile:<var>`` query parameters for a planner profile."""
    profile = get(key)
    variables = {**clean_options(profile, options), **profile.fixed}
    return profile.brouter, {f"profile:{k}": v for k, v in sorted(variables.items())}
