"""Library scan: disk -> index. Identity of files via path + SHA-256:

- same path, new hash: edited -> re-parse, item ids kept (by position in file)
- same hash, new path: moved -> row follows, item ids kept
- both new: new file

Hashing runs in threads, parsing in a process pool; the event loop only does bookkeeping.
"""

import asyncio
import logging
import os
import sqlite3
from collections.abc import Awaitable, Callable
from concurrent.futures import Executor
from dataclasses import dataclass, field
from pathlib import Path

from app.db import Database
from app.i18n import tr
from app.ingest.models import ParseError
from app.ingest.pipeline import (
    FileAnalysis,
    ItemRecord,
    analyze_file,
    file_format,
    sha256_file,
)
from app.library import repo
from app.library.paths import is_conflict, is_ignored

log = logging.getLogger(__name__)

BATCH_SIZE = 25


@dataclass(frozen=True)
class DiskFile:
    rel_path: str
    size: int
    mtime_ns: int
    conflict: bool


@dataclass
class DiskState:
    files: dict[str, DiskFile] = field(default_factory=dict)
    folders: set[str] = field(default_factory=set)


@dataclass
class ScanResult:
    added: int = 0
    changed: int = 0
    moved: int = 0
    removed: int = 0
    errors: int = 0
    conflicts: int = 0
    folders_changed: bool = False
    revision: int = 0

    @property
    def touched(self) -> bool:
        """Anything the tree or map shows changed."""
        return bool(
            self.added or self.changed or self.moved or self.removed or self.conflicts
            or self.folders_changed
        )  # fmt: skip


def walk_library(root: Path) -> DiskState:
    """Stat-only walk. Ignores Syncthing/hidden artifacts and symlinks."""
    state = DiskState()
    root.mkdir(parents=True, exist_ok=True)
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        rel_dir = os.path.relpath(dirpath, root)
        rel_dir = "" if rel_dir == "." else rel_dir.replace(os.sep, "/")
        dirnames[:] = sorted(
            d
            for d in dirnames
            if not is_ignored(d) and not os.path.islink(os.path.join(dirpath, d))
        )
        for d in dirnames:
            state.folders.add(f"{rel_dir}/{d}" if rel_dir else d)
        for name in filenames:
            if is_ignored(name) or file_format(name) is None:
                continue
            full = os.path.join(dirpath, name)
            try:
                st = os.lstat(full)
            except FileNotFoundError:
                continue  # vanished while scanning
            if not os.path.isfile(full) or os.path.islink(full):
                continue
            rel = f"{rel_dir}/{name}" if rel_dir else name
            state.files[rel] = DiskFile(rel, st.st_size, st.st_mtime_ns, is_conflict(name))
    return state


ProgressCallback = Callable[[int, int], Awaitable[None] | None]
Enricher = Callable[[sqlite3.Connection, str, list[ItemRecord]], None]


def _activity_id(rel_path: str) -> int | None:
    stem = Path(rel_path).stem
    return int(stem) if stem.isdigit() else None


async def scan_library(
    db: Database,
    owner_id: int,
    root: Path,
    pool: Executor,
    *,
    tolerance_m: float,
    on_progress: ProgressCallback | None = None,
    source: str = "library",
    enrich: Enricher | None = None,
) -> ScanResult:
    """Scan ``root`` as the owner's ``source`` ('library' or 'garmin'). ``enrich`` may adjust
    the parsed items of a file before they are stored (e.g. Garmin titles)."""
    loop = asyncio.get_running_loop()
    disk = await loop.run_in_executor(None, walk_library, root)
    with db.connect() as conn:
        known = repo.library_files(conn, owner_id, source)

    result = ScanResult()
    to_hash: list[DiskFile] = []
    conflicts: list[DiskFile] = []
    for f in disk.files.values():
        row = known.get(f.rel_path)
        if f.conflict:
            if row is None or row.status != "conflict":
                conflicts.append(f)
        elif (
            row is None
            or row.size != f.size
            or row.mtime_ns != f.mtime_ns
            or row.status == "pending"
        ):
            to_hash.append(f)
    missing = {p: r for p, r in known.items() if p not in disk.files}

    hashes = await asyncio.gather(
        *(loop.run_in_executor(None, _safe_hash, root / f.rel_path) for f in to_hash)
    )

    # decide what happens to each file before touching the DB
    to_parse: list[tuple[int | None, DiskFile, str]] = []  # (existing file id, file, sha)
    moves: list[tuple[repo.FileRow, DiskFile]] = []
    stat_only: list[tuple[repo.FileRow, DiskFile]] = []
    missing_by_hash: dict[str, repo.FileRow] = {}
    for row in missing.values():
        if row.sha256 and row.status != "conflict":
            missing_by_hash.setdefault(row.sha256, row)
    for f, sha in zip(to_hash, hashes, strict=True):
        if sha is None:
            continue  # vanished or unreadable, next scan will see it again
        row = known.get(f.rel_path)
        if row is not None:
            if row.sha256 == sha and row.status == "ok":
                stat_only.append((row, f))
            else:
                to_parse.append((row.id, f, sha))
                result.changed += 1
        elif sha in missing_by_hash:
            moved_row = missing_by_hash.pop(sha)
            missing.pop(moved_row.rel_path, None)
            moves.append((moved_row, f))
            result.moved += 1
        else:
            to_parse.append((None, f, sha))
            result.added += 1
    result.removed = len(missing)
    result.conflicts = len(conflicts)

    index_changes = bool(to_parse or moves or missing or conflicts)
    with db.transaction() as conn:
        # unchanged scans must not bump the revision: it is the overview's ETag
        if index_changes:
            rev = repo.bump_revision(conn, owner_id)
        else:
            rev = repo.get_revision(conn, owner_id)
        for row, f in stat_only:
            repo.update_file(conn, row.id, size=f.size, mtime_ns=f.mtime_ns)
        for row, f in moves:
            repo.update_file(conn, row.id, rel_path=f.rel_path, size=f.size, mtime_ns=f.mtime_ns)
        repo.touch_items_of_files(conn, [row.id for row, _ in moves], rev)
        for row in missing.values():
            repo.delete_file(conn, row.id)
        for f in conflicts:
            row = known.get(f.rel_path)
            if row is None:
                repo.insert_file(
                    conn, owner_id, f.rel_path, sha256=None, size=f.size, mtime_ns=f.mtime_ns,
                    status="conflict", fmt=file_format(f.rel_path), source=source,
                )  # fmt: skip
            else:
                repo.clear_items(conn, row.id)
                repo.update_file(conn, row.id, status="conflict", error=None)
        # new files become visible (as pending) immediately, parsed below
        ids: list[int] = []
        for file_id, f, sha in to_parse:
            if file_id is None:
                file_id = repo.insert_file(
                    conn, owner_id, f.rel_path, sha256=sha, size=f.size, mtime_ns=f.mtime_ns,
                    status="pending", fmt=file_format(f.rel_path), source=source,
                    garmin_activity_id=_activity_id(f.rel_path) if source == "garmin" else None,
                )  # fmt: skip
            else:
                repo.update_file(conn, file_id, status="pending")
            ids.append(file_id)
        if source == "library":
            result.folders_changed = repo.set_folders(conn, owner_id, disk.folders)
        types = repo.type_ids(conn)
    result.revision = rev

    total = len(to_parse)
    if on_progress:
        await _call(on_progress, 0, total)
    jobs = [
        (
            file_id,
            f,
            sha,
            loop.run_in_executor(pool, analyze_file, str(root / f.rel_path), tolerance_m),
        )
        for file_id, (_, f, sha) in zip(ids, to_parse, strict=True)
    ]
    done = 0
    for start in range(0, total, BATCH_SIZE):
        batch = jobs[start : start + BATCH_SIZE]
        outcomes = await asyncio.gather(*(j[3] for j in batch), return_exceptions=True)
        with db.transaction() as conn:
            rev = repo.bump_revision(conn, owner_id)
            for (file_id, f, sha, _), outcome in zip(batch, outcomes, strict=True):
                if isinstance(outcome, FileAnalysis):
                    repo.update_file(
                        conn, file_id, status="ok", error=None, format=outcome.format,
                        sha256=sha, size=f.size, mtime_ns=f.mtime_ns,
                    )  # fmt: skip
                    if enrich is not None:
                        enrich(conn, f.rel_path, outcome.items)
                    repo.replace_items(conn, owner_id, file_id, outcome.items, rev, types)
                else:
                    result.errors += 1
                    message = str(outcome) if isinstance(outcome, ParseError) else tr("Lesefehler")
                    if not isinstance(outcome, ParseError):
                        log.warning("Parsing %s failed", f.rel_path, exc_info=outcome)
                    repo.clear_items(conn, file_id)
                    repo.update_file(conn, file_id, status="error", error=message[:500])
        result.revision = rev
        done += len(batch)
        if on_progress:
            await _call(on_progress, done, total)

    return result


def _safe_hash(path: Path) -> str | None:
    try:
        return sha256_file(path)
    except OSError:
        return None


async def _call(cb: ProgressCallback, done: int, total: int) -> None:
    res = cb(done, total)
    if asyncio.iscoroutine(res):
        await res
