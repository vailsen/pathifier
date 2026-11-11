from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest

from app.auth import users
from app.db import Database
from app.library import groups
from app.library.organise import Forbidden
from app.library.scanner import scan_library
from app.library.series import detect_series
from tests.test_copy import root
from tests.test_phase2 import PW

GPX = """<?xml version="1.0"?>
<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1"><trk><name>{name}</name>
<type>cycling</type><trkseg>{points}</trkseg></trk></gpx>"""
N = 80  # points, 100 m apart, northwards: 7.9 km; the "climb" is points 30..50


def ride(name: str, day: int, climb_s: float, flat_s: float = 20.0, hr: int = 140,
         stop_at: int = N, lon: float = 11.5) -> str:  # fmt: skip
    t = datetime(2024, 5, day, 7, 0, tzinfo=UTC)
    pts = []
    for i in range(stop_at):
        ele = 400 + max(0, min(i, 50) - 30) * 8  # +160 m between points 30 and 50
        pts.append(
            f'<trkpt lat="{48 + i * 0.0009 + (i % 3) * 0.00001:.6f}" lon="{lon}"><ele>{ele}</ele>'
            f"<time>{t.strftime('%Y-%m-%dT%H:%M:%SZ')}</time><extensions><hr>{hr}</hr>"
            "</extensions></trkpt>"
        )
        t += timedelta(seconds=climb_s if 30 <= i < 50 else flat_s + (i % 5))
    return GPX.format(name=name, points="".join(pts))


@pytest.fixture
async def commutes(db: Database) -> users.User:
    anna = users.create_user(db, "anna", PW)
    lib = root("anna") / "Pendeln"
    lib.mkdir(parents=True)
    # getting faster on the climb over the weeks; one ride turned round before the top
    for day, climb in ((2, 60), (9, 50), (16, 45), (23, 40)):
        (lib / f"Arbeit {day}.gpx").write_text(ride(f"Arbeit {day}", day, climb))
    (lib / "Abgebrochen.gpx").write_text(ride("Abgebrochen", 30, 50, stop_at=40))
    with ThreadPoolExecutor(1) as pool:
        await scan_library(db, anna.id, root("anna"), pool, tolerance_m=10)
    with db.transaction() as conn:
        detect_series(conn, anna.id, 1)
    return anna


def _id(db: Database, name: str) -> int:
    with db.connect() as conn:
        return conn.execute("SELECT id FROM items WHERE name = ?", (name,)).fetchone()[0]


async def test_library_tours_form_a_group(db: Database, commutes: users.User) -> None:
    with db.connect() as conn:
        group = groups.group_of(conn, commutes.id, _id(db, "Arbeit 2"))
        assert group is not None and group.count == 4  # the short one is not "very similar"
        rows = groups.members(conn, commutes.id, group.id)
    assert [r["name"] for r in rows] == ["Arbeit 23", "Arbeit 16", "Arbeit 9", "Arbeit 2"]
    assert all(r["distance_m"] > 7000 and r["hr_avg"] == 140 and not r["hidden"] for r in rows)

    # "only this one": the others are hidden (per viewer), then all come back
    keep = rows[0]["id"]
    groups.set_member_visibility(db, commutes, group.id, {keep}, {r["id"] for r in rows} - {keep})
    with db.connect() as conn:
        hidden = {r["name"]: r["hidden"] for r in groups.members(conn, commutes.id, group.id)}
    assert hidden == {"Arbeit 23": False, "Arbeit 16": True, "Arbeit 9": True, "Arbeit 2": True}
    # hidden by its file (the tree's eye): "show all" shows it all the same
    from app.library.organise import Target, update_hidden

    rel = next(r["rel_path"] for r in rows if r["id"] == keep)
    with db.connect() as conn:
        file_id = conn.execute("SELECT file_id FROM items WHERE id = ?", (keep,)).fetchone()[0]
    update_hidden(db, commutes, Target(commutes.id, "file", str(file_id), rel), True)
    groups.set_member_visibility(db, commutes, group.id, None, set())
    with db.connect() as conn:
        assert not any(r["hidden"] for r in groups.members(conn, commutes.id, group.id))
    bob = users.create_user(db, "bob", PW)
    with pytest.raises(Forbidden):
        groups.set_member_visibility(db, bob, group.id, None, set())
    # a favourite (listed in the sidebar) stays one when the groups are computed again
    groups.set_group_favorite(db, commutes, group.id, True)
    groups.set_group_favorite(db, bob, group.id, False)  # not bob's: nothing happens
    with db.transaction() as conn:
        detect_series(conn, commutes.id, 1)
    with db.connect() as conn:
        assert [g.favorite for g in groups.list_groups(conn, commutes.id)] == [True]


async def test_segment_efforts_show_progress(db: Database, commutes: users.User) -> None:
    a, b = (48 + 30 * 0.0009, 11.5), (48 + 50 * 0.0009, 11.5)  # bottom and top of the climb
    with db.connect() as conn:
        ref = groups.segment_length(conn, _id(db, "Arbeit 2"), a, b)
    assert 1900 < ref < 2100
    with ThreadPoolExecutor(1) as pool:
        found = await groups.efforts(db, pool, commutes.id, a, b, ref)
    by_name = {e["name"]: e for e in found}
    assert "Abgebrochen" not in by_name  # never reached B
    times = [by_name[f"Arbeit {d}"]["elapsed_s"] for d in (2, 9, 16, 23)]
    assert times == sorted(times, reverse=True)  # faster every week
    assert times[0] == pytest.approx(20 * 60, abs=60)
    e = by_name["Arbeit 23"]
    assert e["ascent_m"] == pytest.approx(160, abs=10) and e["hr_avg"] == 140
    assert 1900 < e["distance_m"] < 2100 and e["passes"] == 1

    # only within the group (the dialog's table); the reverse direction is no effort
    with db.connect() as conn:
        group = groups.group_of(conn, commutes.id, _id(db, "Arbeit 2"))
    assert group is not None
    with ThreadPoolExecutor(1) as pool:
        some = await groups.efforts(db, pool, commutes.id, a, b, ref, among=[_id(db, "Arbeit 9")])
        back = await groups.efforts(db, pool, commutes.id, b, a, ref)
    assert [e["name"] for e in some] == ["Arbeit 9"] and back == []

    # favourites
    bob = users.create_user(db, "bob", PW)
    sid = groups.save_segment(db, commutes, "Kirchberg", a, b, ref, group.id)
    groups.rename_segment(db, commutes, sid, "Kirchberg-Anstieg")
    groups.delete_segment(db, bob, sid)  # not bob's: nothing happens
    with db.connect() as conn:
        [seg] = groups.list_segments(conn, commutes.id)
        assert groups.list_segments(conn, bob.id) == []
    assert seg.name == "Kirchberg-Anstieg" and seg.a == a and seg.series_id == group.id
    assert not seg.favorite
    groups.set_segment_favorite(db, commutes, sid, True)
    with db.connect() as conn:
        assert groups.get_segment(conn, commutes.id, sid).favorite
    with pytest.raises(ValueError):
        groups.save_segment(db, commutes, "  ", a, b, ref, None)
    # the group's list offers only segments its tours pass, wherever they were drawn
    far = groups.save_segment(db, commutes, "Woanders", (50.0, 12.0), (50.01, 12.0), 1100, None)
    near = groups.save_segment(db, commutes, "Ohne Gruppe", a, b, ref, None)
    with db.connect() as conn:
        offered = {s.id for s in groups.segments_for_group(conn, commutes.id, group.id)}
    assert offered == {sid, near} and far not in offered
    for s_id in (sid, far, near):
        groups.delete_segment(db, commutes, s_id)
    with db.connect() as conn:
        assert groups.list_segments(conn, commutes.id) == []


class _NoPool:
    """A pool that must not be used: everything comes from the cache."""

    _max_workers = 1

    def submit(self, *args, **kwargs):
        raise AssertionError("parsed again")


async def test_saved_segment_efforts_are_cached(db: Database, commutes: users.User) -> None:
    a, b = (48 + 30 * 0.0009, 11.5), (48 + 50 * 0.0009, 11.5)
    with db.connect() as conn:
        ref = groups.segment_length(conn, _id(db, "Arbeit 2"), a, b)
    sid = groups.save_segment(db, commutes, "Kirchberg", a, b, ref, None)
    with ThreadPoolExecutor(1) as pool:
        first = await groups.efforts(db, pool, commutes.id, a, b, ref, cache=sid)
    assert len(first) == 4
    with db.connect() as conn:
        cached = conn.execute(
            "SELECT COUNT(*), COUNT(effort) FROM segment_efforts WHERE segment_id = ?", (sid,)
        ).fetchone()
    assert cached[1] == 4 and cached[0] >= 4  # tours that do not ride it are kept as such
    # opened again: nothing is parsed, the same evaluation
    assert await groups.efforts(db, _NoPool(), commutes.id, a, b, ref, cache=sid) == first
    # a changed file is computed again (the others still come from the cache)
    with db.transaction() as conn:
        conn.execute(
            "UPDATE files SET sha256 = 'changed' WHERE id = "
            "(SELECT file_id FROM items WHERE id = ?)", (_id(db, "Arbeit 9"),),
        )  # fmt: skip
    with pytest.raises(AssertionError, match="parsed again"):
        await groups.efforts(db, _NoPool(), commutes.id, a, b, ref, cache=sid)
    with ThreadPoolExecutor(1) as pool:
        assert await groups.efforts(db, pool, commutes.id, a, b, ref, cache=sid) == first

    # the tours' detail and group maps: which saved segments they ride, in that direction only
    back = groups.save_segment(db, commutes, "Abfahrt", b, a, ref, None)
    nine = _id(db, "Arbeit 9")
    with ThreadPoolExecutor(1) as pool:  # the way back: computed once (and cached) as none
        known = await groups.segments_on(db, pool, commutes.id, [nine])
    assert [k["id"] for k in known] == [sid] and list(known[0]["passes"]) == [nine]
    assert known[0]["passes"][nine]["elapsed_s"] == next(
        e["elapsed_s"] for e in first if e["id"] == nine
    )
    assert await groups.segments_on(db, _NoPool(), commutes.id, [nine]) == known
    groups.delete_segment(db, commutes, sid)
    groups.delete_segment(db, commutes, back)
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM segment_efforts").fetchone()[0] == 0


def test_sparse_recording_matches_between_points() -> None:
    """Smart recording stores a point only every ~150 m: A and B lie between points."""
    from app.ingest.models import track_from_points
    from app.library.segments import best_effort

    t0 = 1_717_228_800.0
    pts = [(48 + i * 0.00135, 11.5, 400.0 + i, t0 + i * 30.0, 140.0, float("nan"),
            float("nan")) for i in range(40)]  # fmt: skip
    track = track_from_points("x", None, None, [pts])
    assert track is not None
    a = (48 + 10.5 * 0.00135, 11.5)  # half way between two recorded points
    b = (48 + 30.5 * 0.00135, 11.5)
    effort = best_effort(track, a, b, 3000)
    assert effort is not None and abs(effort.elapsed_s - 600) < 1  # 20 steps of 30 s
    assert abs(effort.distance_m - 20 * 150) < 5
    assert best_effort(track, b, a, 3000) is None  # the other direction is no effort


async def test_merge_groups_by_hand(db: Database, commutes: users.User) -> None:
    from app.library.organise import merge_series, unmerge_series

    lib = root("anna") / "Pendeln"
    for day in (3, 10, 17):  # a variant 400 m further east: a group of its own
        (lib / f"Variante {day}.gpx").write_text(ride(f"Variante {day}", day, 50, lon=11.505))

    async def rescan() -> None:
        with ThreadPoolExecutor(1) as pool:
            await scan_library(db, commutes.id, root("anna"), pool, tolerance_m=10)
        with db.transaction() as conn:
            detect_series(conn, commutes.id, 2)

    await rescan()
    with db.connect() as conn:
        main = groups.group_of(conn, commutes.id, _id(db, "Arbeit 2"))
        variant = groups.group_of(conn, commutes.id, _id(db, "Variante 3"))
        assert main and variant and main.id != variant.id
        assert [g.count for g in groups.list_groups(conn, commutes.id)] == [4, 3]
    bob = users.create_user(db, "bob", PW)
    with pytest.raises(Forbidden):
        merge_series(db, bob, variant.id, main.id)

    with db.transaction() as conn:
        conn.execute("UPDATE series SET name = 'Hauptweg' WHERE id = ?", (main.id,))
    merge_series(db, commutes, main.id, variant.id)  # started from "Hauptweg": its name stays
    with pytest.raises(ValueError):  # already one group
        merge_series(db, commutes, variant.id, main.id)
    with db.connect() as conn:
        [merged] = groups.list_groups(conn, commutes.id)
        assert (merged.id, merged.name, merged.count, merged.parts) == (main.id, "Hauptweg", 7, 1)
        assert groups.group_of(conn, commutes.id, _id(db, "Variante 3")).id == main.id
        assert groups.get_group(conn, commutes.id, variant.id).id == main.id  # part -> group
        assert len(groups.members(conn, commutes.id, main.id)) == 7

    # a new ride on the variant joins the merged group, no new group appears
    (lib / "Variante 24.gpx").write_text(ride("Variante 24", 24, 50, lon=11.505))
    await rescan()
    with db.connect() as conn:
        [merged] = groups.list_groups(conn, commutes.id)
        assert merged.count == 8 and merged.parts == 1

    unmerge_series(db, commutes, main.id)
    with db.connect() as conn:
        assert [g.count for g in groups.list_groups(conn, commutes.id)] == [4, 4]
