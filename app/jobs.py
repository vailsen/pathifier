"""What the background work is doing, for the admin's system page: running jobs and the
last few hundred finished ones (in memory; a restart starts a fresh history), plus the
recent warnings and errors from the log."""

import itertools
import logging
import time
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

HISTORY = 300
LOG_LINES = 300


@dataclass
class Job:
    id: int
    kind: str  # scan | garmin | immich | backup
    label: str
    user_id: int | None
    started: float
    finished: float | None = None
    ok: bool | None = None
    message: str | None = None

    @property
    def duration(self) -> float:
        return (self.finished or time.time()) - self.started


class JobLog:
    def __init__(self) -> None:
        self.running: dict[int, Job] = {}
        self.history: deque[Job] = deque(maxlen=HISTORY)
        self._ids = itertools.count(1)

    def start(self, kind: str, label: str, user_id: int | None = None) -> Job:
        job = Job(next(self._ids), kind, label, user_id, time.time())
        self.running[job.id] = job
        return job

    def finish(self, job: Job, *, ok: bool = True, message: str | None = None) -> None:
        job.finished, job.ok, job.message = time.time(), ok, message
        self.running.pop(job.id, None)
        self.history.appendleft(job)

    @contextmanager
    def track(self, kind: str, label: str, user_id: int | None = None) -> Iterator[Job]:
        """Record a job; an exception marks it failed (and propagates). The body may set
        ``job.message``, or ``job.ok = False`` for failures it handles itself."""
        job = self.start(kind, label, user_id)
        try:
            yield job
        except BaseException as e:
            self.finish(job, ok=False, message=job.message or f"{type(e).__name__}: {e}")
            raise
        self.finish(job, ok=job.ok is not False, message=job.message)

    def last(self, kind: str, user_id: int | None = None) -> Job | None:
        return next((j for j in self.history if j.kind == kind and j.user_id == user_id), None)


@dataclass(frozen=True)
class LogLine:
    time: float
    level: str
    logger: str
    message: str


class RingHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.lines: deque[LogLine] = deque(maxlen=LOG_LINES)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = record.getMessage()
            if record.exc_info and record.exc_info[1] is not None:
                message += f" ({type(record.exc_info[1]).__name__}: {record.exc_info[1]})"
            self.lines.appendleft(LogLine(record.created, record.levelname, record.name, message))
        except Exception:  # logging must never raise
            self.handleError(record)


jobs = JobLog()
log_buffer = RingHandler()


def install_log_buffer() -> None:
    root = logging.getLogger()
    if log_buffer not in root.handlers:
        root.addHandler(log_buffer)
