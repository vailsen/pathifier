"""Round-trip generator runs as background jobs (docs/ROUTING.md §7.2): at most one per user,
at most ``max_jobs`` at once, progress by polling, cancellable."""

import asyncio
import itertools
import logging
import time
from dataclasses import dataclass, field
from functools import lru_cache

from nicegui import background_tasks

from app.i18n import tr
from app.jobs import jobs
from app.routing import codec, profiles
from app.routing.generator import Generator, GeneratorError, GenRequest, wants_climbing
from app.routing.personal import get_personal
from app.routing.service import FAR_LIMIT_M, RoutingService, get_routing_service

log = logging.getLogger(__name__)

KEEP_S = 600  # finished runs stay pollable this long
AVOID_WEIGHT = {1: 8.0, 2: 30.0}  # polyline cost weight for "neu" (+1) / "nur neu" (+2)


class JobLimit(RuntimeError):
    pass


@dataclass
class GenJob:
    id: int
    owner_id: int
    progress: float = 0.0
    message: str = "Start …"
    results: list[dict] | None = None
    error: str | None = None
    done: bool = False
    finished_at: float | None = None
    cancel: asyncio.Event = field(default_factory=asyncio.Event)
    options: dict | None = None  # profile options the search changed (adopting takes them)
    ascent_range: tuple[int, int] | None = None  # climbing of loops ~ as long as wished here

    def as_dict(self) -> dict:
        return {"id": self.id, "progress": round(self.progress, 2), "message": self.message,
                "done": self.done, "error": self.error, "results": self.results,
                "options": self.options,
                "ascent_range": list(self.ascent_range) if self.ascent_range else None}  # fmt: skip


class GeneratorJobs:
    def __init__(self, service: RoutingService) -> None:
        self.service = service
        self.jobs: dict[int, GenJob] = {}
        self._ids = itertools.count(1)

    def _prune(self) -> None:
        now = time.time()
        for k in [
            k for k, j in self.jobs.items() if j.done and now - (j.finished_at or 0) > KEEP_S
        ]:
            del self.jobs[k]

    def running(self) -> list[GenJob]:
        return [j for j in self.jobs.values() if not j.done]

    def start(self, owner_id: int, profile: str, options: dict, req: GenRequest) -> GenJob:
        self._prune()
        mine = [j for j in self.running() if j.owner_id == owner_id]
        for j in mine:  # a new search replaces the user's running one
            j.cancel.set()
        others = [j for j in self.running() if j.owner_id != owner_id]
        if len(others) >= self.service.config().max_jobs:
            raise JobLimit(tr("Gerade laufen zu viele Vorschläge. Bitte gleich noch einmal."))
        prof = profiles.get(profile)
        job = GenJob(next(self._ids), owner_id)
        # wished climbing vs. a profile told to avoid climbs: BRouter would route around every
        # hill between the via points. The search routes neutral, adopting switches it too.
        avoids = profiles.clean_options(prof, options).get("consider_elevation") not in (None, "0")
        if wants_climbing(req) and avoids:
            job.options = {"consider_elevation": "0"}
            options = {**options, **job.options}
        self.jobs[job.id] = job
        background_tasks.create(self._run(job, profile, options, req), name=f"generate-{job.id}")
        return job

    def _as_legs(self, r, req: GenRequest, profile: str, options: dict) -> dict:
        """The suggestion as the legs the planner will show after "Übernehmen" (seeded into
        the leg cache); its length and climbing are those of these legs."""
        points = [req.start, *r.via, req.end or req.start]
        legs = codec.split_legs(r.coords, r.sections, points, r.time_s, r.cost, FAR_LIMIT_M)
        self.service.seed_legs(profile, options, points, legs)
        out = r.as_dict()
        out["length_m"] = round(sum(leg["dist_m"] for leg in legs))
        out["ascent_m"] = round(sum(leg["ascent_m"] for leg in legs))
        return out

    def get(self, owner_id: int, job_id: int) -> GenJob | None:
        job = self.jobs.get(job_id)
        return job if job is not None and job.owner_id == owner_id else None

    async def _run(self, job: GenJob, profile: str, options: dict, req: GenRequest) -> None:
        def progress(f: float, msg: str) -> None:
            job.progress, job.message = f, msg

        try:
            with jobs.track("generate", tr("Rundtour vorschlagen"), job.owner_id) as tracked:
                mine = await get_personal().get(job.owner_id)
                params: dict[str, str] = {}
                if req.novelty > 0:
                    r = req.length_m / 2
                    d = r / 111320
                    bbox = (req.start[0] - 2 * d, req.start[1] - d, req.start[0] + 2 * d,
                            req.start[1] + d)  # fmt: skip
                    lines = mine.hot_polylines(bbox)
                    if lines:
                        w = AVOID_WEIGHT[min(2, req.novelty)]
                        params["polylines"] = "|".join(
                            ",".join(f"{lon:.5f},{lat:.5f}" for lon, lat in line) + f",{w:g}"
                            for line in lines
                        )

                async def route_fn(points):
                    return await self.service.route_points(profile, options, points,
                                                           params=dict(params))  # fmt: skip

                gen = Generator(req, route_fn, mine.grid, mine.explored, progress=progress,
                                cancel=job.cancel)  # fmt: skip
                results = await gen.run()
                job.results = [self._as_legs(r, req, profile, options) for r in results]
                job.ascent_range = gen.ascent_range
                tracked.message = tr("{0} Vorschläge, {1} Anfragen", len(results), gen.used)
                if job.cancel.is_set():
                    job.message = tr("Abgebrochen")
                elif not results:
                    job.error = tr(
                        "Keine passende Runde gefunden. Andere Länge oder Richtung probieren."
                    )
                else:
                    job.message = tr("Fertig")
        except GeneratorError as e:
            job.error = str(e)
        except Exception as e:  # the planner must get an answer
            log.exception("Generator failed")
            job.error = tr("Fehler: {0}", e)
        finally:
            job.progress = 1.0
            job.done = True
            job.finished_at = time.time()


@lru_cache(maxsize=1)
def get_generator_jobs() -> GeneratorJobs:
    return GeneratorJobs(get_routing_service())
