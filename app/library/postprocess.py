"""Derived data after a scan: GPX<->FIT twins and groups of similar tours (series). Runs in a
worker process (clustering thousands of routes is CPU work) with its own database connection."""

from pathlib import Path

from app.db.connection import Database
from app.library.dedup import link_duplicates
from app.library.garmin_index import refresh_garmin_titles
from app.library.series import detect_series


def postprocess(db_path: str, owner_id: int, with_series: bool) -> int:
    """Returns the number of changed items; the revision only moves if that is > 0."""
    db = Database(Path(db_path))
    with db.transaction() as conn:
        rev = conn.execute("SELECT value FROM revision WHERE id = 1").fetchone()[0] + 1
        changed = refresh_garmin_titles(conn, owner_id, rev)
        changed += link_duplicates(conn, owner_id, rev)
        if with_series:
            changed += detect_series(conn, owner_id, rev)
        if changed:
            conn.execute("UPDATE revision SET value = ? WHERE id = 1", (rev,))
    return changed
