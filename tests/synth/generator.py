"""Synthetic Pathifier data: library (GPX/KML + POIs) and Garmin FIT activities.

Deterministic for a given seed. Besides plain volume it deliberately contains the cases
later phases have to handle:

- files with several tracks and waypoints (file != item), planned routes without timestamps
- Locus-style POIs with ``<sym>``/``locus:icon``
- commute series: the same few routes repeated with GPS jitter (series detection)
- library GPX exports of Garmin activities with identical samples (dedup GPX <-> FIT)
- pauses (moving vs. elapsed time), GPS elevation noise (ascent smoothing)
- optional Syncthing noise: ``.stfolder``, ``*.sync-conflict-*``, ``.syncthing.*.tmp``
"""

import hashlib
import math
import multiprocessing
import random
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from app.ingest.fitwrite import (
    SPORT_CYCLING,
    SPORT_HIKING,
    SPORT_RUNNING,
    SPORT_WALKING,
    SUB_GENERIC,
    SUB_MOUNTAIN,
    SUB_ROAD,
    SUB_TRAIL,
    FitRecord,
    FitSummary,
    encode_activity,
)

EARTH_RADIUS_M = 6_371_000.0


# --------------------------------------------------------------------------- profiles


@dataclass(frozen=True)
class Profile:
    key: str  # GPX <type>
    label: str  # German, used in titles and folder names
    speed_ms: float
    duration_h: tuple[float, float]
    turn_sd: float  # heading noise per sample (radians)
    sport: int
    sub_sport: int
    cadence: tuple[int, int] | None
    power: bool
    kcal_per_h: int


PROFILES = {
    "hiking": Profile(
        "hiking", "Wandern", 1.25, (1.5, 6.5), 0.22, SPORT_HIKING, SUB_GENERIC, None, False, 380
    ),
    "walking": Profile(
        "walking", "Spaziergang", 1.3, (0.5, 2.0), 0.3, SPORT_WALKING, SUB_GENERIC, None, False, 250
    ),
    "running": Profile(
        "running", "Laufen", 3.0, (0.5, 2.0), 0.18, SPORT_RUNNING, SUB_GENERIC, (78, 92), False, 700
    ),
    "trail_running": Profile(
        "trail_running",
        "Traillauf",
        2.4,
        (0.8, 3.5),
        0.24,
        SPORT_RUNNING,
        SUB_TRAIL,
        (74, 88),
        False,
        750,
    ),
    "cycling": Profile(
        "cycling", "Rennrad", 7.5, (1.0, 5.0), 0.08, SPORT_CYCLING, SUB_ROAD, (78, 95), True, 600
    ),
    "mtb": Profile(
        "mtb",
        "Mountainbike",
        4.5,
        (1.0, 4.5),
        0.16,
        SPORT_CYCLING,
        SUB_MOUNTAIN,
        (65, 85),
        True,
        650,
    ),
    "commute": Profile(
        "cycling",
        "Pendeln",
        5.5,
        (0.3, 0.6),
        0.05,
        SPORT_CYCLING,
        SUB_GENERIC,
        (70, 85),
        False,
        450,
    ),
}
ACTIVITY_MIX = [
    ("running", 30),
    ("cycling", 20),
    ("hiking", 18),
    ("mtb", 12),
    ("walking", 10),
    ("trail_running", 10),
]
LIBRARY_MIX = [("hiking", 45), ("mtb", 20), ("cycling", 20), ("walking", 10), ("trail_running", 5)]


@dataclass(frozen=True)
class Region:
    name: str
    lat: float
    lon: float
    base_ele: float
    relief: float  # amplitude of the elevation field in metres


REGIONS = [
    Region("Allgäu", 47.52, 10.28, 900, 700),
    Region("Karwendel", 47.40, 11.45, 1100, 900),
    Region("Berchtesgaden", 47.60, 12.98, 900, 850),
    Region("Schwarzwald", 47.93, 8.10, 800, 350),
    Region("Fränkische Schweiz", 49.76, 11.33, 400, 120),
    Region("Wienerwald", 48.20, 16.10, 350, 180),
    Region("Dolomiten", 46.55, 11.85, 1800, 1000),
    Region("Engadin", 46.50, 9.85, 1900, 900),
    Region("Salzkammergut", 47.72, 13.62, 700, 700),
    Region("Harz", 51.80, 10.62, 500, 300),
]
HOME = Region("München", 48.137, 11.575, 520, 25)

PEAKS = [
    "Hochgrat",
    "Grünten",
    "Wank",
    "Herzogstand",
    "Jenner",
    "Feldberg",
    "Belchen",
    "Schneeberg",
    "Seceda",
    "Piz Nair",
    "Schafberg",
    "Brocken",
    "Rotwand",
    "Benediktenwand",
]
PLACES = [
    "Oberstdorf",
    "Mittenwald",
    "Ramsau",
    "Todtnau",
    "Pottenstein",
    "Mödling",
    "Wolkenstein",
    "Pontresina",
    "Bad Ischl",
    "Schierke",
    "Bayrischzell",
    "Lenggries",
    "Füssen",
    "Sölden",
]
POI_KINDS = [  # (Locus-like sym, German name pattern)
    ("hut", "{place}er Hütte"),
    ("parking", "Parkplatz {place}"),
    ("summit", "{peak}"),
    ("water", "Brunnen bei {place}"),
    ("viewpoint", "Aussicht {peak}"),
    ("camp", "Zeltplatz {place}"),
    ("restaurant", "Gasthof {place}"),
    ("bus_stop", "Bushalt {place}"),
]


# --------------------------------------------------------------------------- geometry


def move(lat: float, lon: float, dist_m: float, heading: float) -> tuple[float, float]:
    """Flat-earth step; fine for a few metres per sample."""
    d_lat = dist_m * math.cos(heading) / EARTH_RADIUS_M
    d_lon = dist_m * math.sin(heading) / (EARTH_RADIUS_M * math.cos(math.radians(lat)))
    return lat + math.degrees(d_lat), lon + math.degrees(d_lon)


def bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    d_north = math.radians(lat2 - lat1)
    d_east = math.radians(lon2 - lon1) * math.cos(math.radians(lat1))
    return math.atan2(d_east, d_north)


def distance(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    d_north = math.radians(lat2 - lat1)
    d_east = math.radians(lon2 - lon1) * math.cos(math.radians(lat1))
    return EARTH_RADIUS_M * math.hypot(d_north, d_east)


def terrain(region: Region, lat: float, lon: float) -> float:
    """Smooth, deterministic elevation field, so repeated routes get the same profile."""
    # ~20 units per degree: hills a few km wide, grades mostly below 25 %
    x, y = (lon - region.lon) * 20, (lat - region.lat) * 20
    h = (
        math.sin(x * 0.9 + 1.3) * math.cos(y * 0.7 - 0.4)
        + 0.5 * math.sin(x * 2.3 - y * 1.9 + 0.8)
        + 0.25 * math.cos(x * 5.1 + y * 4.7)
    )
    return region.base_ele + region.relief * 0.5 * (h + 1.2)


def jitter_point(rng: random.Random, region: Region, spread_km: float) -> tuple[float, float]:
    return move(
        region.lat, region.lon, rng.uniform(0, spread_km * 1000), rng.uniform(0, 2 * math.pi)
    )


# --------------------------------------------------------------------------- simulation


@dataclass
class Sample:
    t: float  # seconds since start
    lat: float
    lon: float
    ele: float  # true elevation
    ele_gps: float  # with GPS noise
    dist: float
    speed: float
    hr: int
    cadence: int | None
    power: int | None


@dataclass
class Track:
    samples: list[Sample]
    profile: Profile
    region: Region

    @property
    def duration(self) -> float:
        return self.samples[-1].t

    def stats(self) -> dict[str, float]:
        up = down = moving = 0.0
        for a, b in zip(self.samples, self.samples[1:], strict=False):
            diff = b.ele - a.ele
            up += max(diff, 0)
            down += max(-diff, 0)
            if b.speed > 0.3:
                moving += b.t - a.t
        return {"ascent": up, "descent": down, "moving": moving}


def simulate(
    rng: random.Random,
    profile: Profile,
    region: Region,
    start: tuple[float, float],
    duration_s: float,
    interval_s: float,
    *,
    loop: bool = True,
    target: tuple[float, float] | None = None,
) -> Track:
    lat, lon = start
    heading = rng.uniform(0, 2 * math.pi) if target is None else bearing(lat, lon, *target)
    t = dist = 0.0
    hr = 90.0
    pause_left = 0
    ele_prev = terrain(region, lat, lon)
    samples: list[Sample] = []
    steps = max(20, int(duration_s / interval_s))
    for i in range(steps):
        progress = i / steps
        if target is not None and distance(lat, lon, *target) < 25:
            break
        if target is not None:
            aim = bearing(lat, lon, *target)
            heading += 0.25 * math.atan2(math.sin(aim - heading), math.cos(aim - heading))
        elif loop and progress > 0.45:
            home = bearing(lat, lon, *start)
            pull = 0.05 + 0.3 * (progress - 0.45)
            heading += pull * math.atan2(math.sin(home - heading), math.cos(home - heading))
        heading += rng.gauss(0, profile.turn_sd)

        ele = terrain(region, lat, lon)
        grade = (ele - ele_prev) / max(1.0, profile.speed_ms * interval_s)
        ele_prev = ele
        if pause_left > 0:
            pause_left -= 1
            speed = 0.0
        else:
            if rng.random() < 0.004:  # stop at a junction, hut, traffic light
                pause_left = rng.randint(3, 60)
            speed = (
                profile.speed_ms * min(1.8, max(0.35, 1 - 4 * grade)) * rng.lognormvariate(0, 0.1)
            )
        lat, lon = move(lat, lon, speed * interval_s, heading)
        dist += speed * interval_s

        effort = 0.0 if speed == 0 else min(1.4, speed / profile.speed_ms + 6 * max(grade, 0))
        hr += (95 + 60 * effort - hr) * 0.1 + rng.gauss(0, 1.2)
        cadence = None
        if profile.cadence and speed > 0:
            cadence = rng.randint(*profile.cadence)
        power = None
        if profile.power:
            power = 0 if speed == 0 else max(0, round(160 * effort + rng.gauss(0, 20)))
        samples.append(
            Sample(
                t=t,
                lat=lat,
                lon=lon,
                ele=ele,
                ele_gps=ele + rng.gauss(0, 1.5),
                dist=dist,
                speed=speed,
                hr=round(min(195, max(55, hr))),
                cadence=cadence,
                power=power,
            )
        )
        t += interval_s
    return Track(samples, profile, region)


def rerun(rng: random.Random, base: Track, *, reverse: bool) -> Track:
    """Same route again: GPS jitter, different pace. Used for commute series."""
    pace = rng.uniform(0.85, 1.15)
    src = list(reversed(base.samples)) if reverse else base.samples
    total = base.duration
    out: list[Sample] = []
    dist = 0.0
    prev: Sample | None = None
    for s in src:
        t = (total - s.t if reverse else s.t) * pace
        lat, lon = move(s.lat, s.lon, abs(rng.gauss(0, 4)), rng.uniform(0, 2 * math.pi))
        if prev is not None:
            dist += distance(prev.lat, prev.lon, lat, lon)
        sample = replace(
            s,
            t=t,
            lat=lat,
            lon=lon,
            dist=dist,
            speed=s.speed / pace,
            ele_gps=s.ele + rng.gauss(0, 1.5),
        )
        out.append(sample)
        prev = sample
    return Track(out, base.profile, base.region)


# --------------------------------------------------------------------------- writers


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class GpxTrack:
    name: str
    track: Track
    start_ts: float | None  # None: planned route without timestamps
    desc: str = ""
    with_hr: bool = False


@dataclass
class Poi:
    name: str
    sym: str
    lat: float
    lon: float
    ele: float
    desc: str = ""


def _gpx_track(t: GpxTrack, step: int) -> Iterator[str]:
    yield f"  <trk>\n    <name>{escape(t.name)}</name>\n"
    if t.desc:
        yield f"    <desc>{escape(t.desc)}</desc>\n"
    yield f"    <type>{escape(t.track.profile.key)}</type>\n    <trkseg>\n"
    for s in t.track.samples[::step]:
        line = f'      <trkpt lat="{s.lat:.7f}" lon="{s.lon:.7f}"><ele>{s.ele_gps:.1f}</ele>'
        if t.start_ts is not None:
            line += f"<time>{iso(t.start_ts + s.t)}</time>"
            if t.with_hr:
                line += (
                    "<extensions><gpxtpx:TrackPointExtension>"
                    f"<gpxtpx:hr>{s.hr}</gpxtpx:hr>"
                    "</gpxtpx:TrackPointExtension></extensions>"
                )
        yield line + "</trkpt>\n"
    yield "    </trkseg>\n  </trk>\n"


def write_gpx(path: Path, tracks: list[GpxTrack], pois: list[Poi], creator: str) -> None:
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<gpx version="1.1" creator={quoteattr(creator)} '
        'xmlns="http://www.topografix.com/GPX/1/1" '
        'xmlns:gpxtpx="http://www.garmin.com/xmlschemas/TrackPointExtension/v1" '
        'xmlns:locus="https://www.locusmap.app">\n'
    ]
    for p in pois:
        parts.append(
            f'  <wpt lat="{p.lat:.7f}" lon="{p.lon:.7f}"><ele>{p.ele:.1f}</ele>'
            f"<name>{escape(p.name)}</name>"
            + (f"<desc>{escape(p.desc)}</desc>" if p.desc else "")
            + f"<sym>{p.sym}</sym><extensions>"
            f"<locus:icon>file:Pathifier.zip:{p.sym}.png</locus:icon></extensions></wpt>\n"
        )
    for t in tracks:
        # planned routes are sparse; recorded tracks keep every sample
        parts.extend(_gpx_track(t, step=1 if t.start_ts is not None else 6))
    parts.append("</gpx>\n")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(parts), encoding="utf-8")


def write_kml(path: Path, t: GpxTrack) -> None:
    coords = " ".join(f"{s.lon:.7f},{s.lat:.7f},{s.ele_gps:.1f}" for s in t.track.samples[::4])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>\n'
        f"<Placemark><name>{escape(t.name)}</name>"
        f"<LineString><coordinates>{coords}</coordinates></LineString></Placemark>\n"
        "</Document></kml>\n",
        encoding="utf-8",
    )


def fit_bytes(track: Track, start_ts: float, serial: int) -> bytes:
    p = track.profile
    stats = track.stats()
    moving = [s for s in track.samples if s.speed > 0]
    records = [
        FitRecord(
            unix_ts=start_ts + s.t,
            lat=s.lat,
            lon=s.lon,
            ele=s.ele_gps,
            distance_m=s.dist,
            speed_ms=s.speed,
            hr=s.hr,
            cadence=s.cadence,
            power=s.power,
        )
        for s in track.samples
    ]
    summary = FitSummary(
        sport=p.sport,
        sub_sport=p.sub_sport,
        start_ts=start_ts,
        end_ts=start_ts + track.duration,
        timer_s=track.duration,
        distance_m=track.samples[-1].dist,
        ascent_m=stats["ascent"],
        descent_m=stats["descent"],
        calories=round(p.kcal_per_h * stats["moving"] / 3600),
        avg_speed=track.samples[-1].dist / max(1.0, stats["moving"]),
        max_speed=max(s.speed for s in track.samples),
        avg_hr=round(sum(s.hr for s in moving) / len(moving)) if moving else None,
        max_hr=max(s.hr for s in track.samples),
    )
    return encode_activity(records, summary, serial)


# --------------------------------------------------------------------------- planning


@dataclass(frozen=True)
class Config:
    out: Path
    user: str = "admin"
    tracks: int = 1000
    activities: int = 5000
    pois: int = 500
    seed: int = 42
    interval_s: float = 5.0
    duplicates: float = 0.02  # share of library tracks that are exports of Garmin activities
    commute_share: float = 0.2  # share of activities that belong to commute series
    syncthing_noise: bool = True
    years: tuple[int, int] = (2015, 2025)


@dataclass
class Summary:
    library_files: int = 0
    library_tracks: int = 0
    library_pois: int = 0
    fit_files: int = 0
    duplicates: int = 0
    commutes: int = 0
    noise_files: list[str] = field(default_factory=list)


def _weighted(rng: random.Random, mix: list[tuple[str, int]]) -> str:
    return rng.choices([k for k, _ in mix], weights=[w for _, w in mix])[0]


def _random_start(
    rng: random.Random, years: tuple[int, int], weekday_commute: bool = False, evening: bool = False
) -> float:
    lo = datetime(years[0], 1, 1, tzinfo=UTC).timestamp()
    hi = datetime(years[1], 12, 31, tzinfo=UTC).timestamp()
    while True:
        ts = rng.uniform(lo, hi)
        day = datetime.fromtimestamp(ts, UTC)
        season = 0.35 + 0.65 * math.sin(math.pi * (day.month - 0.5) / 12) ** 2
        if weekday_commute and day.weekday() >= 5:
            continue
        if rng.random() < season:
            break
    midnight = datetime(day.year, day.month, day.day, tzinfo=UTC).timestamp()
    if weekday_commute:
        hour = rng.uniform(15.5, 17.0) if evening else rng.uniform(5.5, 7.0)
    else:
        hour = rng.uniform(5.0, 15.0)
    return midnight + hour * 3600


def _seed(cfg: Config, *parts: object) -> int:
    """Stable per-item seed (``hash()`` is salted per process, so it cannot be used)."""
    digest = hashlib.blake2b(repr((cfg.seed, *parts)).encode(), digest_size=8).digest()
    return int.from_bytes(digest)


# Jobs are plain tuples so they pickle cheaply into the worker processes.


def _activity_job(
    cfg: Config, idx: int, activity_id: int, start_ts: float, kind: str, duplicate_path: str | None
) -> None:
    rng = random.Random(_seed(cfg, "activity", idx))
    profile = PROFILES[kind]
    region = rng.choice(REGIONS) if rng.random() < 0.6 else HOME
    start = jitter_point(rng, region, 12 if region is not HOME else 8)
    duration = rng.uniform(*profile.duration_h) * 3600
    track = simulate(rng, profile, region, start, duration, cfg.interval_s)
    _write_activity(cfg, activity_id, track, start_ts, duplicate_path)


def _commute_job(
    cfg: Config, idx: int, activity_id: int, start_ts: float, route: int, evening: bool
) -> None:
    base = _commute_route(cfg, route)
    rng = random.Random(_seed(cfg, "commute", idx))
    _write_activity(cfg, activity_id, rerun(rng, base, reverse=evening), start_ts, None)


@lru_cache(maxsize=8)
def _commute_route(cfg: Config, route: int) -> Track:
    rng = random.Random(_seed(cfg, "commute-route", route))
    start = jitter_point(rng, HOME, 3)
    goal = move(*start, rng.uniform(6000, 11000), rng.uniform(0, 2 * math.pi))
    profile = PROFILES["commute"]
    return simulate(rng, profile, HOME, start, 3 * 3600, cfg.interval_s, loop=False, target=goal)


def _write_activity(
    cfg: Config, activity_id: int, track: Track, start_ts: float, duplicate_path: str | None
) -> None:
    garmin = cfg.out / "users" / cfg.user / "garmin"
    (garmin / f"{activity_id}.fit").write_bytes(fit_bytes(track, start_ts, serial=3_900_000_000))
    if duplicate_path:
        name = f"{track.profile.label} {datetime.fromtimestamp(start_ts, UTC):%d.%m.%Y}"
        write_gpx(
            cfg.out / duplicate_path,
            [GpxTrack(name, track, start_ts, with_hr=True)],
            [],
            creator="Garmin Connect",
        )


def _library_file_job(cfg: Config, idx: int, plan: "LibraryPlan") -> None:
    rng = random.Random(_seed(cfg, "library", idx))
    region = REGIONS[plan.region]
    profile = PROFILES[plan.kind]
    planned = rng.random() < 0.2
    day_ts = _random_start(rng, (plan.year, plan.year))
    tracks: list[GpxTrack] = []
    start = jitter_point(rng, region, 15)
    for k in range(plan.n_tracks):
        duration = rng.uniform(*profile.duration_h) * 3600
        track = simulate(
            rng, profile, region, start, duration, cfg.interval_s, loop=plan.n_tracks == 1
        )
        name = plan.title if k == 0 else _title(rng, profile)
        if plan.n_tracks > 1:
            name = f"Etappe {k + 1}: {name}"
        desc = rng.choice(
            [
                "",
                "",
                "Schöne Runde, teils matschig.",
                "Einkehr empfehlenswert!",
                "Achtung: Forstarbeiten <Mai>, Umleitung & Umweg.",
            ]
        )
        tracks.append(GpxTrack(name, track, None if planned else day_ts + k * 86400, desc))
        start = (track.samples[-1].lat, track.samples[-1].lon)
    first = tracks[0].track.samples[0]
    pois = [_poi(rng, region, (first.lat, first.lon)) for _ in range(plan.n_pois)]
    path = cfg.out / plan.rel_path
    if plan.kml:
        write_kml(path, tracks[0])
    else:
        write_gpx(path, tracks, pois, creator="Locus Map 3")


def _poi_file_job(cfg: Config, idx: int, rel_path: str, n_pois: int) -> None:
    rng = random.Random(_seed(cfg, "poi-file", idx))
    region = REGIONS[idx % len(REGIONS)]
    pois = [_poi(rng, region, (region.lat, region.lon), spread_km=25) for _ in range(n_pois)]
    write_gpx(cfg.out / rel_path, [], pois, creator="Locus Map 3")


def _poi(
    rng: random.Random, region: Region, near: tuple[float, float], spread_km: float = 3
) -> Poi:
    sym, pattern = rng.choice(POI_KINDS)
    lat, lon = move(*near, rng.uniform(0, spread_km * 1000), rng.uniform(0, 2 * math.pi))
    name = pattern.format(place=rng.choice(PLACES), peak=rng.choice(PEAKS))
    return Poi(name, sym, lat, lon, terrain(region, lat, lon))


def _title(rng: random.Random, profile: Profile) -> str:
    return rng.choice(
        [
            f"Rundweg am {rng.choice(PEAKS)}",
            f"{rng.choice(PLACES)} – {rng.choice(PLACES)}",
            f"Über den {rng.choice(PEAKS)}",
            f"{profile.label} bei {rng.choice(PLACES)}",
            f"Hausrunde {rng.choice(PLACES)}",
        ]
    )


def _safe(name: str) -> str:
    return "".join("_" if c in '/\\:*?"<>|' else c for c in name)


def _run(job: tuple) -> None:
    func, args = job
    func(*args)


def generate(cfg: Config, jobs: int | None = None) -> Summary:
    """Write the data set to ``cfg.out``. ``jobs``: worker processes (None = all cores)."""
    rng = random.Random(cfg.seed)
    summary = Summary()
    user_dir = cfg.out / "users" / cfg.user
    (user_dir / "garmin").mkdir(parents=True, exist_ok=True)
    (user_dir / "library").mkdir(parents=True, exist_ok=True)
    work: list[tuple] = []

    # Garmin activities, ids ascending with time like on Garmin Connect
    n_commutes = round(cfg.activities * cfg.commute_share)
    n_dupes = min(round(cfg.tracks * cfg.duplicates), cfg.activities - n_commutes)
    planned: list[tuple[float, str, int | None, bool]] = []
    for _ in range(cfg.activities - n_commutes):
        planned.append((_random_start(rng, cfg.years), _weighted(rng, ACTIVITY_MIX), None, False))
    for i in range(n_commutes):
        evening = i % 2 == 1
        planned.append(
            (
                _random_start(rng, cfg.years, weekday_commute=True, evening=evening),
                "commute",
                i % 3,
                evening,
            )
        )
    planned.sort(key=lambda p: p[0])
    dupe_indices = set(rng.sample([i for i, p in enumerate(planned) if p[1] != "commute"], n_dupes))
    for idx, (start_ts, kind, route, evening) in enumerate(planned):
        activity_id = 10_000_000_000 + idx * 1_337 + rng.randint(0, 999)
        if kind == "commute":
            assert route is not None
            work.append((_commute_job, (cfg, idx, activity_id, start_ts, route, evening)))
            summary.commutes += 1
            continue
        dupe = None
        if idx in dupe_indices:
            day = datetime.fromtimestamp(start_ts, UTC)
            dupe = f"users/{cfg.user}/library/Garmin-Export/{day:%Y}/activity_{activity_id}.gpx"
            summary.duplicates += 1
        work.append((_activity_job, (cfg, idx, activity_id, start_ts, kind, dupe)))
    summary.fit_files = len(planned)

    # Library files: tracks spread over files, some multi-track, a few KML
    remaining = cfg.tracks - summary.duplicates
    poi_budget = cfg.pois
    idx = 0
    used_paths: set[str] = set()
    while remaining > 0:
        n_tracks = min(remaining, rng.choice([1] * 17 + [2, 3, 4]))
        n_pois = rng.choice([0] * 6 + [1, 2, 3]) if poi_budget > 0 else 0
        n_pois = min(n_pois, poi_budget)
        kml = n_tracks == 1 and n_pois == 0 and rng.random() < 0.03
        plan = _plan_library_file(rng, cfg, idx, n_tracks, n_pois, kml, used_paths)
        work.append((_library_file_job, (cfg, idx, plan)))
        remaining -= n_tracks
        poi_budget -= n_pois
        summary.library_tracks += n_tracks
        summary.library_pois += n_pois
        summary.library_files += 1
        idx += 1
    for k in range(math.ceil(poi_budget / 60)):
        n = min(60, poi_budget)
        region = REGIONS[k % len(REGIONS)]
        rel = f"users/{cfg.user}/library/POIs/{_safe(region.name)} {k + 1}.gpx"
        work.append((_poi_file_job, (cfg, k, rel, n)))
        poi_budget -= n
        summary.library_pois += n
        summary.library_files += 1
    summary.library_tracks += summary.duplicates
    summary.library_files += summary.duplicates

    # spawn: forking a multi-threaded process (pytest, NiceGUI) may deadlock
    with ProcessPoolExecutor(
        max_workers=jobs, mp_context=multiprocessing.get_context("spawn")
    ) as pool:
        for _ in pool.map(_run, work, chunksize=16):
            pass

    if cfg.syncthing_noise:
        summary.noise_files = _syncthing_noise(cfg)
    return summary


@dataclass(frozen=True)
class LibraryPlan:
    rel_path: str
    title: str
    region: int  # index into REGIONS
    kind: str
    year: int
    n_tracks: int
    n_pois: int
    kml: bool


def _plan_library_file(
    rng: random.Random,
    cfg: Config,
    idx: int,
    n_tracks: int,
    n_pois: int,
    kml: bool,
    used: set[str],
) -> LibraryPlan:
    """Folder, title, region and type agree, like in a real hand-sorted library."""
    year = rng.randint(*cfg.years)
    region_idx = rng.randrange(len(REGIONS))
    region = REGIONS[region_idx]
    kind = _weighted(rng, LIBRARY_MIX)
    folders = [
        f"Touren/{region.name}",
        f"Touren/{region.name}/{year}",
        f"Urlaub/{year} {region.name}",
    ]
    if kind in ("cycling", "mtb"):
        folders.append(f"Rad/{year}")
    if n_tracks > 1:
        folders = ["Ideen/Mehrtagestouren", f"Urlaub/{year} {region.name}"]
    elif rng.random() < 0.1:
        folders = ["Ideen"]
    title = _title(rng, PROFILES[kind])
    name = _safe(title)
    rel = f"users/{cfg.user}/library/{rng.choice(folders)}/{name}.{'kml' if kml else 'gpx'}"
    if rel in used:
        rel = rel.replace(f"/{name}.", f"/{name} ({idx}).")
    used.add(rel)
    return LibraryPlan(rel, title, region_idx, kind, year, n_tracks, n_pois, kml)


def _syncthing_noise(cfg: Config) -> list[str]:
    lib = cfg.out / "users" / cfg.user / "library"
    (lib / ".stfolder").mkdir(exist_ok=True)
    (lib / ".stignore").write_text("// synthetic\n", encoding="utf-8")
    originals = sorted(p for p in lib.rglob("*.gpx") if "Garmin-Export" not in p.parts)
    written = [".stfolder/", ".stignore"]
    if originals:
        src = originals[0]
        conflict = src.with_name(f"{src.stem}.sync-conflict-20240612-081530-ABCDEF1{src.suffix}")
        conflict.write_bytes(src.read_bytes())
        tmp = src.with_name(f".syncthing.{src.name}.tmp")
        tmp.write_bytes(src.read_bytes()[: len(src.read_bytes()) // 2])
        written += [str(conflict.relative_to(lib)), str(tmp.relative_to(lib))]
    return written
