"""A track's timed points ([[time, lat, lon], ...]) for placing photos on it at the moment
they were taken. Read once from the track file (in the process pool - FIT parsing is slow) and
cached on disk by content (``cache/timed/<sha256>-<idx>.npy``), so a changed file is read again.
"""

import asyncio
import io
import os
import sqlite3
import threading
from pathlib import Path

import numpy as np

from app.api.items import item_file_path
from app.config import get_settings
from app.ingest.export import timed_points
from app.library.service import get_library_service


def points_path(item: sqlite3.Row) -> Path:
    return get_settings().cache_dir / "timed" / f"{item['sha256']}-{item['idx_in_file']}.npy"


def cached_points(item: sqlite3.Row) -> np.ndarray | None:
    """The cached points; None if not cached yet (an empty array: the track has no times)."""
    try:
        return np.load(points_path(item), allow_pickle=False)
    except (OSError, ValueError):
        return None


def cache_points(item: sqlite3.Row, pts: np.ndarray | None) -> None:
    path = points_path(item)
    path.parent.mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    np.save(buf, pts if pts is not None else np.empty((0, 3)), allow_pickle=False)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_bytes(buf.getvalue())
    tmp.replace(path)


async def load_points(item: sqlite3.Row) -> np.ndarray:
    """The track's timed points (empty without times): from the cache, else read in the pool."""
    loop = asyncio.get_running_loop()
    pts = await loop.run_in_executor(None, cached_points, item)
    if pts is None:
        pts = await loop.run_in_executor(
            get_library_service().pool, timed_points, str(item_file_path(item)),
            item["idx_in_file"],
        )  # fmt: skip
        await loop.run_in_executor(None, cache_points, item, pts)
        if pts is None:
            pts = np.empty((0, 3))
    return pts


def position_at(pts: np.ndarray, taken: float) -> tuple[float, float]:
    """(lon, lat) of the tour at a moment (before the start / after the end: the ends)."""
    t = pts[:, 0]
    taken = min(max(taken, float(t[0])), float(t[-1]))
    return float(np.interp(taken, t, pts[:, 2])), float(np.interp(taken, t, pts[:, 1]))
