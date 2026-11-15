"""Per-user planning data from the own tours: known-ways raster, explored tiles, own pace.

Built in a thread from the tours' overview geometry and kept in memory per user until the
library revision changes (the build takes seconds even for thousands of tours, so no disk cache
is needed - a deviation from the plan's ``cache/known/<user>.npz``). One build per user at a
time; it shows up as a job on the system page."""

import asyncio
import time
from dataclasses import dataclass, field
from functools import lru_cache

from app.db import Database, get_db
from app.ingest.geometry import decode_polyline
from app.jobs import jobs
from app.library import repo
from app.routing import known, pace, tiles
from app.routing.known import KnownGrid


@dataclass
class Personal:
    rev: int
    grid: KnownGrid
    explored: set[int]
    paces: dict[str, pace.Pace]
    built_at: float = field(default_factory=time.time)

    def analyze(self, coords) -> dict:
        """Known metres and newly entered explorer tiles along a line [(lon, lat), ...]."""
        known_m, _ = self.grid.known_length(coords)
        new = sorted(tiles.line_tiles(coords) - self.explored)
        return {"known_m": round(known_m, 1), "new_tiles": new}


def _build(owner_id: int, db: Database) -> Personal:
    with db.connect() as conn:
        rev = repo.get_revision(conn)
        rows = known.tour_rows(conn, owner_id)
        paces = pace.own_paces(conn, owner_id)
    geoms = [r["geom_overview"] for r in rows]
    grid = known.build(geoms)
    explored: set[int] = set()
    for g in geoms:
        pts = decode_polyline(g)
        tiles.line_tiles([(p[1], p[0]) for p in pts], explored)
    return Personal(rev, grid, explored, paces)


class PersonalCache:
    def __init__(self, db: Database) -> None:
        self.db = db
        self._data: dict[int, Personal] = {}
        self._locks: dict[int, asyncio.Lock] = {}

    def current_rev(self) -> int:
        with self.db.connect() as conn:
            return repo.get_revision(conn)

    async def get(self, owner_id: int) -> Personal:
        have = self._data.get(owner_id)
        rev = self.current_rev()
        if have is not None and have.rev == rev:
            return have
        lock = self._locks.setdefault(owner_id, asyncio.Lock())
        async with lock:
            have = self._data.get(owner_id)
            if have is not None and have.rev == self.current_rev():
                return have
            with jobs.track("known", "Bekannte Wege für den Planer", owner_id) as job:
                data = await asyncio.to_thread(_build, owner_id, self.db)
                job.message = (f"{data.grid.tours} Touren, {len(data.grid.keys)} Zellen, "
                               f"{len(data.explored)} Kacheln")  # fmt: skip
            self._data[owner_id] = data
            return data

    def drop(self, owner_id: int) -> None:
        self._data.pop(owner_id, None)


@lru_cache(maxsize=1)
def get_personal() -> PersonalCache:
    return PersonalCache(get_db())
