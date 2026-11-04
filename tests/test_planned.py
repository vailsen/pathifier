import json
import shutil
from pathlib import Path

import numpy as np
from nicegui.testing import User

from app.api.overview import FIELDS, build_payload
from app.auth import users
from app.db import Database, get_db
from app.ingest.fit import parse_fit
from app.ingest.fitwrite import CoursePoint, encode_course
from app.ingest.gpx import parse_gpx
from app.ingest.models import ParsedTrack, track_from_points
from app.ingest.pipeline import item_record
from app.ingest.stats import is_recorded
from app.library import organise
from app.library.organise import Forbidden
from app.ui.components.map import OverviewMap
from tests.test_phase2 import PW, item_id, library, scan
from tests.test_ui import login

FIXTURES = Path(__file__).parent / "fixtures"
T0 = 1_717_228_800  # 2024-06-01


def _track(speeds: list[float] | None, n: int = 60) -> ParsedTrack:
    """n points northwards, 100 m apart; times from the speeds (m/s), or none."""
    t, pts = float(T0), []
    for i in range(n):
        if speeds is not None and i:
            t += 100 / speeds[i % len(speeds)]
        pts.append((47 + i * 0.0009, 11.0, 500.0, t if speeds else float("nan"),
                    float("nan"), float("nan"), float("nan")))  # fmt: skip
    track = track_from_points("x", None, None, [pts])
    assert track is not None
    return track


def test_is_recorded() -> None:
    assert is_recorded(_track([2.1, 3.4, 1.2, 2.8, 0.9]))  # a real, uneven recording
    assert not is_recorded(_track(None))  # no times at all
    assert not is_recorded(_track([4.0]))  # planner export: constant speed
    flat = _track([2.0, 3.0])
    flat.time[:] = T0  # all points at the same moment
    assert not is_recorded(flat)
    routed = _track([2.1, 3.4, 1.2])
    routed.planned = True
    assert not is_recorded(routed)
    assert item_record(_track([4.0])).recorded == 0
    assert item_record(_track([2.1, 3.4, 1.2])).recorded == 1


def test_gpx_route_and_fit_course_are_planned() -> None:
    items = parse_gpx(FIXTURES / "simple.gpx")
    tracks = [i for i in items if isinstance(i, ParsedTrack)]
    assert [t.planned for t in tracks] == [None, True]  # <trk> decided by data, <rte> planned
    lat = np.linspace(47.0, 47.05, 30)
    course = encode_course(
        [CoursePoint(T0 + 60.0 * i, float(a), 11.0, 500.0, 100.0 * i) for i, a in enumerate(lat)],
        "Runde",
        1,
    )
    [parsed] = parse_fit(course)
    assert parsed.planned and parsed.name == "Runde" and not is_recorded(parsed)


async def test_overview_and_override(db: Database) -> None:
    anna = users.create_user(db, "anna", PW)
    bob = users.create_user(db, "bob", PW)
    await scan(db, anna)
    runde, route = item_id(db, anna.id, "Rundweg & Gipfel"), item_id(db, anna.id, "Geplante Route")

    def rows() -> dict[int, dict]:
        with db.connect() as conn:
            _, _, raw = build_payload(conn, anna.id, 0, None)
        return {r[0]: dict(zip(FIELDS, r, strict=True)) for r in json.loads(raw)["items"]}

    r = rows()
    assert r[route]["plan"] and r[route]["start"] is None
    assert not r[runde]["plan"] and r[runde]["start"] is not None
    # the user knows better: the recorded tour was only a plan
    organise.update_recorded(db, anna, runde, False)
    r = rows()
    assert r[runde]["plan"] and r[runde]["start"] is None and r[runde]["dur"] is None
    organise.update_recorded(db, anna, runde, None)  # back to the parser's decision
    assert not rows()[runde]["plan"]
    try:
        organise.update_recorded(db, bob, runde, False)
        raise AssertionError("bob may not change anna's item")
    except Forbidden:
        pass


async def test_detail_shows_kind_and_duplicates(user: User) -> None:
    from concurrent.futures import ThreadPoolExecutor

    from app.library.service import get_library_service

    lib = library("admin")
    (lib / "Kopie").mkdir()
    shutil.copy(FIXTURES / "simple.gpx", lib / "Kopie" / "Runde.gpx")
    service = get_library_service()
    service._pool = ThreadPoolExecutor(1)  # type: ignore[assignment]
    await login(user)
    await user.should_see("Bibliothek", retries=30)
    admin = users.list_users(get_db())[0]
    await service.scan(admin.id)
    with get_db().connect() as conn:
        route, runde = (
            conn.execute(
                "SELECT id FROM items WHERE name = ? ORDER BY id LIMIT 1", (n,)
            ).fetchone()[0]
            for n in ("Geplante Route", "Rundweg & Gipfel")
        )
    user.find(kind=OverviewMap).trigger("open", {"id": route})
    await user.should_see("detail-planned", retries=30)
    await user.should_see(marker="detail-close")  # opened from the map: closed, no "back"
    await user.should_not_see(marker="detail-back")
    await user.should_see("Duplikat – auch in:")
    await user.should_not_see("detail-recorded")
    user.find(kind=OverviewMap).trigger("open", {"id": runde})
    await user.should_see("detail-recorded", retries=30)
    await user.should_see("detail-kind")
