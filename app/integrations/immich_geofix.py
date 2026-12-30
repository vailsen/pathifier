"""Photos placed by hand at one spot -> their place on the tour at the time they were taken.

Camera photos have no GPS. Located by hand in Immich, a whole bunch gets the exact same position
(the car park, the hut). For the user's *own* recorded tours: photos taken during the tour
(between its start and end, no margin) that share one exact position near the tour - at least
MIN_SHARED of them - each get the tour's position at the moment it was taken. However close
together they were taken (a pause, a burst) and however small the move: the watch's track is
the better position (a phone's quick fix included).

Nothing is written without the user: ``dry_run`` only reads and lists; ``apply`` writes the
confirmed photos one by one - each only if Immich still has the old position (the user may
have changed it meanwhile) - and logs old and new position (``immich_geofix``), so ``undo``
can put every run back. Ambiguous photos (during two own tours at once) are left alone.
"""

import asyncio
import logging
import math
import time
from dataclasses import dataclass, field

import numpy as np

from app.db import get_db
from app.i18n import tr
from app.integrations.immich import ImmichAuthError, ImmichError, ImmichNotFound
from app.integrations.immich_sync import ImmichService
from app.integrations.track_points import load_points, position_at
from app.jobs import jobs
from app.library import repo

log = logging.getLogger(__name__)

MIN_SHARED = 2  # photos at exactly one position: set by hand (a phone's GPS always jitters)
NEAR_DEG = 0.1  # the shared spot lies within ~10 km of the tour ("in the near area")
MIN_MOVE_M = 1.0  # already there (corrected before): nothing to write
SAME_DEG = 1e-6  # Immich still has the position we saw (~0.1 m; JSON round trips)
SKETCH_POINTS = 300


@dataclass(frozen=True)
class PhotoFix:
    photo_id: int  # local id (thumbnails); the asset id stays on the server
    asset_id: str
    kind: str
    taken_at: float
    old_lat: float
    old_lon: float
    new_lat: float
    new_lon: float
    moved_m: float


@dataclass
class TourFix:
    item_id: int
    name: str | None
    start: float
    end: float
    photos: list[PhotoFix] = field(default_factory=list)
    track: list[tuple[float, float]] = field(default_factory=list)  # (lat, lon) for a sketch

    @property
    def spots(self) -> list[tuple[float, float]]:
        """The shared positions the photos have now."""
        return sorted({(p.old_lat, p.old_lon) for p in self.photos})


def _metres(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371008.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(min(1.0, a)))


def select(tours: list[dict], photos: list[dict]) -> dict[int, list[dict]]:
    """Pure: tour id -> its photos to correct. ``tours``: {id, start, end, lat_min, lat_max,
    lon_min, lon_max}; ``photos``: {id, taken_at, lat, lon}. A photo counts if it was taken
    during exactly one tour, at a spot near that tour which at least MIN_SHARED photos *of
    that tour* share exactly (a bunch located by hand, or a burst sharing one phone fix - a
    single photo is left alone)."""
    spots: dict[tuple[int, float, float], list[dict]] = {}
    for p in photos:
        during = [t for t in tours if t["start"] <= p["taken_at"] <= t["end"]]
        if len(during) != 1:
            continue  # no tour, or ambiguous: leave it alone
        t = during[0]
        if t["lat_min"] is None:
            continue
        near = (
            t["lat_min"] - NEAR_DEG <= p["lat"] <= t["lat_max"] + NEAR_DEG
            and t["lon_min"] - 1.5 * NEAR_DEG <= p["lon"] <= t["lon_max"] + 1.5 * NEAR_DEG
        )
        if near:
            spots.setdefault((t["id"], p["lat"], p["lon"]), []).append(p)
    out: dict[int, list[dict]] = {}
    for (tour_id, _, _), group in spots.items():
        if len(group) >= MIN_SHARED:
            out.setdefault(tour_id, []).extend(group)
    return out


def _candidates(user_id: int) -> tuple[dict[int, dict], dict[int, list[dict]]]:
    with get_db().connect() as conn:
        conn.execute("BEGIN")
        try:
            photos = [
                dict(r)
                for r in conn.execute(
                    "SELECT a.id, a.asset_id, a.kind, a.taken_at, a.lat, a.lon "
                    "FROM immich_assets a JOIN (SELECT lat, lon FROM immich_assets "
                    "  WHERE user_id = ? AND lat IS NOT NULL AND lon IS NOT NULL "
                    "  GROUP BY lat, lon HAVING count(*) >= ?) s "
                    "ON s.lat = a.lat AND s.lon = a.lon WHERE a.user_id = ? ORDER BY a.taken_at",
                    (user_id, MIN_SHARED, user_id),
                )
            ]
            tours = [
                dict(r)
                for r in conn.execute(
                    "SELECT i.id, i.name, i.start_time AS start, "
                    "COALESCE(i.end_time, i.start_time + COALESCE(i.duration_s, 0)) AS end, "
                    "i.lat_min, i.lat_max, i.lon_min, i.lon_max FROM items i "
                    "WHERE i.owner_id = ? AND i.kind = 'track' AND i.start_time IS NOT NULL "
                    f"AND {repo.RECORDED_SQL} = 1 "
                    # a Garmin activity with a library twin: the twin is the tour
                    "AND NOT EXISTS (SELECT 1 FROM items d WHERE d.duplicate_of = i.id)",
                    (user_id,),
                )
            ]
        finally:
            conn.execute("ROLLBACK")
    return {t["id"]: t for t in tours}, select(tours, photos)


async def dry_run(service: ImmichService, user_id: int) -> list[TourFix]:
    """Every own tour with photos to correct and where they would go (nothing is written).
    The index is brought up to date first: the list must show what Immich has now."""
    loop = asyncio.get_running_loop()
    await service.sync(user_id, wait=True)
    with jobs.track("immich-geofix", tr("Fotoorte prüfen"), user_id) as job:
        tours, chosen = await loop.run_in_executor(None, _candidates, user_id)
        out: list[TourFix] = []
        for item_id, photos in chosen.items():
            with get_db().connect() as conn:
                item = repo.get_item(conn, item_id)
            if item is None:
                continue
            pts = await load_points(item)
            if len(pts) < 2:
                continue  # a track without times: no place for a moment
            t = tours[item_id]
            fix = TourFix(item_id, t["name"], t["start"], t["end"], track=_sketch_track(pts))
            for p in photos:
                lon, lat = position_at(pts, p["taken_at"])
                lat, lon = round(lat, 6), round(lon, 6)
                moved = _metres(p["lat"], p["lon"], lat, lon)
                if moved >= MIN_MOVE_M:
                    fix.photos.append(PhotoFix(p["id"], p["asset_id"], p["kind"], p["taken_at"],
                                               p["lat"], p["lon"], lat, lon, moved))  # fmt: skip
            if fix.photos:
                out.append(fix)
        out.sort(key=lambda f: f.start, reverse=True)
        job.message = tr("{0} Fotos in {1} Touren", sum(len(f.photos) for f in out), len(out))
    return out


def _sketch_track(pts: np.ndarray) -> list[tuple[float, float]]:
    step = max(1, math.ceil(len(pts) / SKETCH_POINTS))
    sel = pts[::step]
    return [(float(r[1]), float(r[2])) for r in sel]


@dataclass
class Result:
    done: int = 0
    skipped: int = 0  # changed in Immich meanwhile, or gone
    failed: int = 0
    message: str = ""


def _same(a: tuple[float, float] | None, lat: float, lon: float) -> bool:
    return a is not None and abs(a[0] - lat) < SAME_DEG and abs(a[1] - lon) < SAME_DEG


async def apply(
    service: ImmichService, user_id: int, fixes: list[tuple[int, PhotoFix]],
    progress=None,
) -> Result:  # fmt: skip
    """Write the confirmed (tour id, photo) pairs to Immich - each only if Immich still has the
    old position - and log them as one run."""
    creds = service.credentials(user_id)
    if creds is None:
        return Result(message=tr("Immich ist nicht verbunden."))
    url, key = creds
    batch = time.time()
    res = Result()
    with jobs.track("immich-geofix", tr("Fotoorte in Immich speichern"), user_id) as job:
        for n, (item_id, f) in enumerate(fixes):
            if progress:
                progress(n, len(fixes))
            try:
                if not _same(await service.client.location(url, key, f.asset_id),
                             f.old_lat, f.old_lon):  # fmt: skip
                    res.skipped += 1
                    continue
                await service.client.set_location(url, key, f.asset_id, f.new_lat, f.new_lon)
            except ImmichNotFound:
                res.skipped += 1
                continue
            except ImmichAuthError as e:
                res.message = str(e)
                job.ok = False
                break  # every further photo would fail the same way
            except ImmichError as e:
                log.info("Location of %s not written: %s", f.asset_id, e)
                res.failed += 1
                res.message = str(e)
                continue
            _record(user_id, batch, item_id, f)
            res.done += 1
        _changed(service, user_id, res.done)
        job.message = _summary(res)
    return res


def _record(user_id: int, batch: float, item_id: int, f: PhotoFix) -> None:
    with get_db().transaction() as conn:
        conn.execute(
            "INSERT INTO immich_geofix (user_id, batch, asset_id, item_id, taken_at, old_lat, "
            "old_lon, new_lat, new_lon) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (user_id, batch, f.asset_id, item_id, f.taken_at, f.old_lat, f.old_lon,
             f.new_lat, f.new_lon),
        )  # fmt: skip
        conn.execute(
            "UPDATE immich_assets SET lat = ?, lon = ? WHERE user_id = ? AND asset_id = ?",
            (f.new_lat, f.new_lon, user_id, f.asset_id),
        )


def _changed(service: ImmichService, user_id: int, n: int) -> None:
    """Photo layers and galleries pick the new positions up (the next sync confirms them)."""
    if not n:
        return
    with get_db().connect() as conn:
        conn.execute("UPDATE immich_state SET rev = rev + 1 WHERE user_id = ?", (user_id,))
    service.changed.emit(user_id)


def _summary(res: Result) -> str:
    parts = [tr("{0} Fotos gespeichert", res.done)]
    if res.skipped:
        parts.append(
            tr(
                "{0} übersprungen (in Immich inzwischen geändert oder gelöscht)",
                res.skipped,
            )
        )
    if res.failed:
        parts.append(tr("{0} fehlgeschlagen", res.failed))
    return ", ".join(parts)


@dataclass(frozen=True)
class Run:
    batch: float
    photos: int
    tours: int
    undone: bool


def history(user_id: int) -> list[Run]:
    with get_db().connect() as conn:
        rows = conn.execute(
            "SELECT batch, count(*), count(DISTINCT item_id), min(undone_at IS NOT NULL) "
            "FROM immich_geofix WHERE user_id = ? GROUP BY batch ORDER BY batch DESC",
            (user_id,),
        ).fetchall()
    return [Run(r[0], r[1], r[2], bool(r[3])) for r in rows]


async def undo(service: ImmichService, user_id: int, batch: float) -> Result:
    """Put the photos of one run back where they were - each only if Immich still has the
    position Pathifier wrote."""
    creds = service.credentials(user_id)
    if creds is None:
        return Result(message=tr("Immich ist nicht verbunden."))
    url, key = creds
    with get_db().connect() as conn:
        rows = conn.execute(
            "SELECT id, asset_id, old_lat, old_lon, new_lat, new_lon FROM immich_geofix "
            "WHERE user_id = ? AND batch = ? AND undone_at IS NULL",
            (user_id, batch),
        ).fetchall()
    res = Result()
    with jobs.track("immich-geofix", tr("Fotoorte zurücksetzen"), user_id) as job:
        for r in rows:
            try:
                if not _same(await service.client.location(url, key, r["asset_id"]),
                             r["new_lat"], r["new_lon"]):  # fmt: skip
                    res.skipped += 1
                    _mark_undone(r["id"])  # changed meanwhile: nothing of ours to undo
                    continue
                await service.client.set_location(
                    url, key, r["asset_id"], r["old_lat"], r["old_lon"]
                )
            except ImmichNotFound:
                res.skipped += 1
                _mark_undone(r["id"])
                continue
            except ImmichAuthError as e:
                res.message = str(e)
                job.ok = False
                break
            except ImmichError as e:
                res.failed += 1
                res.message = str(e)
                continue
            with get_db().transaction() as conn:
                conn.execute(
                    "UPDATE immich_assets SET lat = ?, lon = ? WHERE user_id = ? AND asset_id = ?",
                    (r["old_lat"], r["old_lon"], user_id, r["asset_id"]),
                )
            _mark_undone(r["id"])
            res.done += 1
        _changed(service, user_id, res.done)
        job.message = _summary(res).replace(tr("gespeichert"), tr("zurückgesetzt"))
    return res


def _mark_undone(row_id: int) -> None:
    with get_db().transaction() as conn:
        conn.execute("UPDATE immich_geofix SET undone_at = ? WHERE id = ?", (time.time(), row_id))
