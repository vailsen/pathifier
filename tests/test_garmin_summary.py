"""Garmin's summaries of all activities, also those without a track (``garmin_summary``)."""

import json

from app.api.activities import activities_layer
from app.auth import users
from app.db import Database
from app.integrations import garmin_summary as gs
from app.integrations.garmin_sync import GarminService
from app.library.garmin_tree import GarminTree
from tests.test_garmin import (  # noqa: F401  (fixtures)
    FakeServer,
    anna,
    connect,
    server,
    services,
    synth,
)

STRENGTH = {
    "calories": 412, "averageHR": 118, "maxHR": 161, "activityTrainingLoad": 54.3,
    "aerobicTrainingEffect": 2.1, "anaerobicTrainingEffect": 1.4,
    "trainingEffectLabel": "ANAEROBIC_CAPACITY", "moderateIntensityMinutes": 20,
    "vigorousIntensityMinutes": 15, "hrTimeInZone_1": 600, "hrTimeInZone_2": 900,
    "hrTimeInZone_3": 1200, "hrTimeInZone_4": 300, "hrTimeInZone_5": 0, "activeSets": 12,
    "totalReps": 120, "elapsedDuration": 3000.0, "movingDuration": 2400.0,
    "summarizedExerciseSets": [
        {"category": "BENCH_PRESS", "sets": 4, "reps": 40, "volume": 2400000.0},
        {"category": "SQUAT", "sets": 4, "reps": 32, "volume": None},
    ],
}  # fmt: skip


def test_parse_is_defensive() -> None:
    cols = gs.parse(STRENGTH)
    assert (cols["calories"], cols["avg_hr"], cols["training_load"], cols["te_label"]) == (
        412, 118, 54.3, "ANAEROBIC_CAPACITY")  # fmt: skip
    assert json.loads(cols["hr_zones"]) == [600, 900, 1200, 300, 0]
    assert (cols["sets"], cols["reps"], cols["moving_s"]) == (12, 120, 2400)
    # odd or missing values: None, never an error
    odd = gs.parse({"calories": "viel", "averageHR": -1, "hrTimeInZone_3": None})
    assert all(v is None for v in odd.values())
    assert gs.parse(None) == dict.fromkeys(gs.COLUMNS)
    assert gs.effect_name("ANAEROBIC_CAPACITY") == "Anaerob"
    assert gs.effect_name("SOMETHING_NEW") == "Something New" and gs.effect_name(None) is None
    sets = gs.exercise_sets(json.dumps(STRENGTH))
    assert sets[0] == {"category": "BENCH_PRESS", "sets": 4, "reps": 40, "volume_kg": 2400}
    assert sets[1]["volume_kg"] is None and gs.exercise_sets("kaputt") == []


async def test_summaries_and_activities_without_track(
    db: Database,
    anna: users.User,  # noqa: F811
    services,  # noqa: F811
    server: FakeServer,  # noqa: F811
) -> None:
    garmin, _ = services
    first = min(server.starts.values())
    with_track = sorted(server.fits)[0]
    server.summaries[with_track] = {"calories": 650, "averageHR": 140, "hrTimeInZone_2": 1800}
    # a strength session and a manual entry: Garmin has no file with positions for them
    server.no_file[9001] = (first + 5 * 86400 + 3600, "strength_training", "Krafttraining")
    server.summaries[9001] = STRENGTH
    server.no_file[9002] = (first + 6 * 86400, "yoga", "Yoga")
    await connect(garmin, anna)
    await garmin.sync(anna.id)

    with db.connect() as conn:
        row = conn.execute("SELECT * FROM garmin_activities WHERE activity_id = 9001").fetchone()
        rev = gs.revision(conn, anna.id)
        rows = {r[0]: dict(zip(gs.FIELDS, r, strict=True)) for r in gs.rows(conn, anna.id)}
    assert (row["calories"], row["sets"], row["te_label"]) == (412, 12, "ANAEROBIC_CAPACITY")
    assert json.loads(row["summary"])["summarizedExerciseSets"][0]["category"] == "BENCH_PRESS"
    assert rev > 0
    # without a track: no item, typed by Garmin's type; with one: the map's item
    assert rows[9001]["item"] is None and rows[9001]["type"] == "strength"
    assert rows[9002]["item"] is None and rows[9002]["type"] == "fitness"
    assert rows[9001]["zones"] == [600, 900, 1200, 300, 0] and rows[9001]["kcal"] == 412
    assert rows[with_track]["item"] and rows[with_track]["kcal"] == 650
    assert len(rows) == len(server.fits) + 2

    # nothing new at Garmin: the revision (the payload's ETag) stays
    await garmin.sync(anna.id)
    with db.connect() as conn:
        assert gs.revision(conn, anna.id) == rev
    etag, raw = activities_layer(anna.id)
    assert raw is not None and activities_layer(anna.id, etag) == (etag, None)
    server.summaries[9002] = {"calories": 90}  # changed in Garmin Connect
    await garmin.sync(anna.id, full=True)
    assert activities_layer(anna.id, etag)[1] is not None

    # the Garmin tree lists them (no map: "ga:" nodes), grouped with the others
    with db.connect() as conn:
        tree = GarminTree(conn, anna.id)
    assert {a.activity_id for a in tree.no_track} == {9001, 9002}
    by_type = {n["id"]: n for n in tree.nodes("type")}
    assert by_type["g:t:strength"]["label"] == "Kraft (1)"
    leaf = by_type["g:t:strength"]["children"][0]["id"]
    [node] = tree.leaf_nodes(leaf, "type")
    assert node["id"] == "ga:9001" and node["nomap"]
    month_ids = [g["id"] for y in tree.nodes("time") for g in y["children"]]
    leaves = [n["id"] for g in month_ids for n in tree.leaf_nodes(g, "time")]
    assert "ga:9001" in leaves and "ga:9002" in leaves
    assert len(leaves) == len(server.fits) + 2


async def test_activity_with_a_library_copy_has_a_track(
    db: Database,
    anna: users.User,  # noqa: F811
    services,  # noqa: F811
    server: FakeServer,  # noqa: F811
) -> None:
    """No FIT from Garmin, but the same tour is in the library: not counted twice."""
    garmin, library = services
    await library.scan(anna.id)
    with db.connect() as conn:
        start = conn.execute(
            "SELECT start_time FROM items WHERE owner_id = ? AND kind = 'track' "
            "AND start_time IS NOT NULL LIMIT 1",
            (anna.id,),
        ).fetchone()[0]
    server.no_file[9003] = (start + 30, "hiking", "Wanderung (nur in der Bibliothek)")
    await connect(garmin, anna)
    await garmin.sync(anna.id)
    with db.connect() as conn:
        rows = {r[0]: r for r in gs.rows(conn, anna.id)}
        tree = GarminTree(conn, anna.id)
    assert rows[9003][1] == 0  # has a track (the library's): the map's item counts
    assert 9003 not in {a.activity_id for a in tree.no_track}


def test_garmin_service_keeps_summary_on_details(db: Database) -> None:
    """Details of one activity (refetch) bring no summary: the stored one stays."""
    from app.integrations.garmin import Activity

    owner = users.create_user(db, "owner", "password-1234")
    service = GarminService.__new__(GarminService)
    service.db = db
    service._save_metadata(owner.id, [Activity(5, "Lauf", "running", 1000.0, raw=STRENGTH)])
    service._save_metadata(owner.id, [Activity(5, "Lauf (neu)", "running", 1000.0)])
    with db.connect() as conn:
        row = conn.execute("SELECT name, calories, summary FROM garmin_activities").fetchone()
    assert row["name"] == "Lauf (neu)" and row["calories"] == 412 and row["summary"]


async def test_fitness_on_home_loops(
    db: Database,
    anna: users.User,  # noqa: F811
    services,  # noqa: F811
    server: FakeServer,  # noqa: F811
    monkeypatch,
) -> None:
    """Groups of similar tours with heart rate: metres per heartbeat per tour, oldest first;
    hidden groups and other users' groups stay out."""
    from app.library import loops

    garmin, _ = services
    await connect(garmin, anna)
    await garmin.sync(anna.id)
    monkeypatch.setattr(loops, "MIN_TOURS", 2)  # the synthetic commutes: 3 rides per direction
    with db.connect() as conn:
        groups = loops.loop_fitness(conn, anna.id)
        assert groups, "the synthetic commutes form groups with heart rate"
        g = groups[0]
        starts = [p[0] for p in g["points"]]
        assert starts == sorted(starts) and len(starts) >= 2
        assert all(0.3 < p[1] < 5 for p in g["points"])  # plausible metres per beat (by bike)
        item = conn.execute(
            "SELECT distance_m, COALESCE(moving_s, duration_s), hr_avg FROM items WHERE id = ?",
            (g["points"][0][2],),
        ).fetchone()
        assert g["points"][0][1] == round(item[0] / item[1] * 60 / item[2], 3)
        conn.execute("UPDATE series SET hidden = 1 WHERE id = ?", (g["id"],))
        assert g["id"] not in {x["id"] for x in loops.loop_fitness(conn, anna.id)}
        bob = users.create_user(db, "bob", "password-1234")
        assert loops.loop_fitness(conn, bob.id) == []
