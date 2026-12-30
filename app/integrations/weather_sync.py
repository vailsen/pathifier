"""Fills ``item_weather`` in the background: recorded tours without weather (or whose time or
place changed) get theirs from Open-Meteo, newest first, at most ``REQUESTS_PER_RUN`` requests
per run with a pause between them. Tours at the same rounded place and days share a request.
New values bump the items' revision, so maps and the dashboard pick them up as a delta.
"""

import asyncio
import logging
import time
from collections import defaultdict
from datetime import UTC, datetime
from functools import lru_cache

from nicegui import background_tasks

from app.config import Settings, get_settings
from app.db import Database, get_db
from app.i18n import tr
from app.integrations.weather import (
    GRID,
    NO_DATA,
    Weather,
    WeatherClient,
    WeatherError,
    WeatherRateLimited,
    day_range,
    place_key,
    summarize,
)
from app.jobs import jobs
from app.library import repo
from app.library.service import LibraryService, get_library_service

log = logging.getLogger(__name__)

REQUESTS_PER_RUN = 500
REQUEST_PAUSE_S = 1.0  # Open-Meteo allows far more; we are a guest
ERA5_START = datetime(1940, 1, 1, tzinfo=UTC).timestamp()  # the archive's first year
SETTLE_S = 3600  # tours that ended within the last hour wait (the last hours are not final)


def pending(conn, now: float) -> list[dict]:
    """Recorded tours that need (new) weather, newest first."""
    rows = conn.execute(
        "SELECT i.id, i.owner_id, i.start_time AS start, "
        "COALESCE(i.end_time, i.start_time + COALESCE(i.duration_s, 0)) AS end, "
        "(i.lat_min + i.lat_max) / 2 AS lat, (i.lon_min + i.lon_max) / 2 AS lon, "
        "w.place_key AS done "
        "FROM items i LEFT JOIN item_weather w ON w.item_id = i.id "
        f"WHERE i.kind = 'track' AND i.start_time IS NOT NULL AND i.lat_min IS NOT NULL "
        f"AND {repo.RECORDED_SQL} = 1 AND i.start_time >= ? "
        # a Garmin activity with a library twin: the twin is the one that is shown
        "AND NOT EXISTS (SELECT 1 FROM items d WHERE d.duplicate_of = i.id) "
        "ORDER BY i.start_time DESC",
        (ERA5_START,),
    ).fetchall()
    out = []
    for r in rows:
        if r["end"] > now - SETTLE_S:
            continue
        key = place_key(r["lat"], r["lon"], r["start"], r["end"])
        if key != r["done"]:
            out.append({**dict(r), "key": key})
    return out


def store(conn, item_id: int, key: str, w: Weather, rev: int) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO item_weather (item_id, place_key, cat, temp_avg, temp_min, "
        "temp_max, precip, snow, wind_max, gust_max, fetched_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (item_id, key, w.cat, w.temp_avg, w.temp_min, w.temp_max, w.precip, w.snow,
         w.wind_max, w.gust_max, time.time()),
    )  # fmt: skip
    conn.execute("UPDATE items SET updated_rev = ? WHERE id = ?", (rev, item_id))


class WeatherService:
    def __init__(
        self, db: Database, settings: Settings, library: LibraryService, client: WeatherClient
    ) -> None:
        self.db = db
        self.settings = settings
        self.library = library
        self.client = client
        self._lock = asyncio.Lock()
        self._tasks: list[asyncio.Task] = []

    async def run(self) -> int:
        """One round; returns how many tours got their weather."""
        if not self.client.enabled or self._lock.locked():
            return 0
        async with self._lock:
            with jobs.track("weather", tr("Wetter zu Touren")) as job:
                done, note = await self._run()
                job.message = tr("{0} Touren{1}", done, note)
                return done

    async def _run(self) -> tuple[int, str]:
        with self.db.connect() as conn:
            todo = pending(conn, time.time())
        # one request per rounded place and day range, shared by its tours
        groups: dict[tuple, list[dict]] = defaultdict(list)
        for t in todo:
            lat, lon = round(t["lat"] / GRID), round(t["lon"] / GRID)
            groups[(lat, lon, *day_range(t["start"], t["end"]))].append(t)
        done, owners = 0, set()
        note = ""
        for n, ((_, _, first, last), tours) in enumerate(groups.items()):
            if n >= REQUESTS_PER_RUN:
                note = tr(", Rest beim nächsten Lauf")
                break
            try:
                hourly = await self.client.hourly(tours[0]["lat"], tours[0]["lon"], first, last)
            except WeatherRateLimited:
                note = tr(", Open-Meteo bremst – Rest später")
                break
            except WeatherError as e:
                log.info("Weather for %s..%s skipped: %s", first, last, e)
                note = tr(", Fehler: {0}", e)
                break  # offline or blocked: try again next run, do not mark anything
            with self.db.transaction() as conn:
                rev = repo.bump_revision(conn)
                for t in tours:
                    w = summarize(hourly, t["start"], t["end"]) if hourly else NO_DATA
                    store(conn, t["id"], t["key"], w, rev)
                    owners.add(t["owner_id"])
                    done += 1
            await asyncio.sleep(REQUEST_PAUSE_S)
        if owners:
            with self.db.connect() as conn:
                rev = repo.get_revision(conn)
            for owner in owners:  # open maps and trees pick the deltas up
                self.library.changed.emit(owner, rev)
        return done, note

    def request_run(self) -> None:
        background_tasks.create(self.run(), name="weather")

    async def _periodic(self) -> None:
        await asyncio.sleep(60)  # let the first scan finish
        while True:
            try:
                await self.run()
            except Exception:
                log.exception("Weather run failed")
            await asyncio.sleep(self.settings.weather_interval_s)

    def start(self) -> None:
        if self.client.enabled and self.settings.weather_interval_s > 0:
            self._tasks.append(background_tasks.create(self._periodic(), name="weather-periodic"))

    def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        self._tasks.clear()


@lru_cache(maxsize=1)
def get_weather_service() -> WeatherService:
    settings = get_settings()
    return WeatherService(get_db(), settings, get_library_service(), WeatherClient(settings))
