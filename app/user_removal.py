"""Deleting a user with everything that is theirs (admin).

The database rows go with the user (foreign keys cascade); the files do not: the library
folder, the Garmin data and the import staging under ``users/<name>/``, and the caches keyed by
their items or their id. Without this, a new account with the same name would find the old
library again. Immich keeps its photos - only the index and the key here go.

Running work of the user is waited for first (Garmin/Immich sync, library scan), so nothing
writes into the folder while it is being removed.
"""

import asyncio
import contextlib
import logging
import shutil
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path

from app.auth import users as users_repo
from app.auth.users import User, UserError
from app.config import Settings
from app.db import Database
from app.i18n import tr

log = logging.getLogger(__name__)

WAIT_S = 120  # for a running sync/scan of the user


@dataclass(frozen=True)
class Inventory:
    """What deleting would remove (shown before confirming)."""

    library_files: int
    garmin_activities: int
    disk_bytes: int
    immich: bool
    shares: int  # things of theirs others can see now


@dataclass
class Result:
    problems: list[str] = field(default_factory=list)


def user_dir(settings: Settings, user: User) -> Path:
    path = settings.users_dir / user.username
    # usernames are validated ([a-z0-9][a-z0-9._-]*), but never leave the users directory
    if path.resolve().parent != settings.users_dir.resolve():
        raise UserError(tr("Ungültiger Benutzerordner."))
    return path


def _disk_bytes(root: Path) -> int:
    total = 0
    if root.is_dir():
        for p in root.rglob("*"):
            with contextlib.suppress(OSError):
                if p.is_file() and not p.is_symlink():
                    total += p.stat().st_size
    return total


def inventory(db: Database, settings: Settings, user: User) -> Inventory:
    with db.connect() as conn:
        counts = dict(
            conn.execute(
                "SELECT source, count(*) FROM files WHERE owner_id = ? GROUP BY source",
                (user.id,),
            ).fetchall()
        )
        garmin = conn.execute(
            "SELECT count(*) FROM items i JOIN files f ON f.id = i.file_id "
            "WHERE i.owner_id = ? AND f.source = 'garmin'",
            (user.id,),
        ).fetchone()[0]
        immich = conn.execute(
            "SELECT 1 FROM credentials WHERE user_id = ? AND service = 'immich' UNION ALL "
            "SELECT 1 FROM immich_assets WHERE user_id = ? LIMIT 1",
            (user.id, user.id),
        ).fetchone()
        shares = conn.execute(
            "SELECT (SELECT count(*) FROM shares WHERE owner_id = ?) "
            "+ (SELECT count(*) FROM garmin_shares WHERE owner_id = ?)",
            (user.id, user.id),
        ).fetchone()[0]
    return Inventory(
        counts.get("library", 0), garmin, _disk_bytes(user_dir(settings, user)),
        immich is not None, shares,
    )  # fmt: skip


@contextlib.asynccontextmanager
async def _quiet(user_id: int) -> AsyncIterator[None]:
    """No Garmin/Immich sync and no library scan of the user runs meanwhile."""
    from app.integrations.garmin_sync import get_garmin_service
    from app.integrations.immich_sync import get_immich_service
    from app.library.service import get_library_service

    locks = [
        get_garmin_service()._locks.setdefault(user_id, asyncio.Lock()),
        get_immich_service()._locks.setdefault(user_id, asyncio.Lock()),
    ]
    async with contextlib.AsyncExitStack() as stack:
        try:
            async with asyncio.timeout(WAIT_S):
                for lock in locks:
                    await stack.enter_async_context(lock)
                await stack.enter_async_context(get_library_service().exclusive(user_id))
        except TimeoutError as e:
            raise UserError(
                tr("Für diesen Benutzer läuft noch ein Abgleich – bitte gleich noch einmal.")
            ) from e
        yield


def _remove_tree(root: Path, problems: list[str]) -> None:
    if not root.exists() and not root.is_symlink():
        return

    def failed(_func: object, path: str, exc: BaseException) -> None:
        problems.append(f"{path}: {exc}")

    if root.is_symlink():  # not followed: only the link goes
        root.unlink()
        return
    shutil.rmtree(root, onexc=failed)


def _clear_caches(settings: Settings, user_id: int, item_ids: set[int], keys: set[str]) -> None:
    cache = settings.cache_dir
    shutil.rmtree(cache / "immich-mini" / str(user_id), ignore_errors=True)
    thumbs = cache / "thumbs"
    if thumbs.is_dir() and item_ids:
        for p in thumbs.iterdir():  # <item id>-<key>.img
            head = p.name.split("-", 1)[0]
            if head.isdigit() and int(head) in item_ids:
                p.unlink(missing_ok=True)
    timed = cache / "timed"
    for key in keys:  # <sha256>-<idx>.npy, only those no other file shares
        (timed / f"{key}.npy").unlink(missing_ok=True)


async def remove_user(db: Database, settings: Settings, user_id: int) -> Result:
    """Delete the user and their data. Raises ``UserError`` (e.g. the last admin) before
    anything is removed."""
    from nicegui import run

    from app.integrations.garmin_sync import get_garmin_service
    from app.library.service import get_library_service

    user = users_repo.get_user(db, user_id)
    if user is None:
        raise UserError(tr("Benutzer nicht gefunden."))
    users_repo.check_deletable(db, user_id)
    folder = user_dir(settings, user)
    result = Result()
    async with _quiet(user_id):
        with db.connect() as conn:
            item_ids = {r[0] for r in conn.execute(
                "SELECT id FROM items WHERE owner_id = ?", (user_id,))}  # fmt: skip
            keys = {
                f"{r[0]}-{r[1]}"
                for r in conn.execute(
                    "SELECT f.sha256, i.idx_in_file FROM items i JOIN files f ON f.id = i.file_id "
                    "WHERE i.owner_id = ? AND f.sha256 IS NOT NULL AND NOT EXISTS ("
                    " SELECT 1 FROM files o WHERE o.sha256 = f.sha256 AND o.owner_id != ?)",
                    (user_id, user_id),
                )
            }
        users_repo.delete_user(db, user_id)  # rows cascade (index, shares, tokens, ...)
        await run.io_bound(_remove_tree, folder, result.problems)
        await run.io_bound(_clear_caches, settings, user_id, item_ids, keys)
    get_garmin_service()._logins.pop(user_id, None)
    get_library_service().status.pop(user_id, None)
    if result.problems:
        log.warning("Benutzer %s gelöscht, Reste: %s", user.username, result.problems[:5])
    else:
        log.info("Benutzer %s samt Daten gelöscht", user.username)
    return result
