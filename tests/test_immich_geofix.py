"""Correcting photo locations set by hand ("Fotoorte korrigieren"): dry run, apply, undo."""

from pathlib import Path

import pytest
from nicegui.testing import User

from app.db import get_db
from app.integrations import immich_geofix as geofix
from app.integrations.immich_sync import get_immich_service
from tests.immich_fake import FakeImmich
from tests.test_api import library, logged_in, scan  # noqa: F401  (fixture)
from tests.test_immich import connect_admin, fake, fake_immich, ts  # noqa: F401  (fixtures)

SPOT = (47.55, 11.01)  # where the camera photos were put by hand (~5 km from the track)


def test_select_rules() -> None:
    tour = {"id": 1, "start": 1000.0, "end": 5000.0, "lat_min": 47.5, "lat_max": 47.6,
            "lon_min": 11.0, "lon_max": 11.0}  # fmt: skip
    other = {**tour, "id": 2, "start": 4000.0, "end": 9000.0}  # overlaps 4000..5000
    spot = {"lat": 47.55, "lon": 11.01}
    photos = [
        {"id": 10, "taken_at": 1500.0, **spot},  # tour 1, with 15: a bunch
        {"id": 15, "taken_at": 2500.0, **spot},
        {"id": 11, "taken_at": 999.0, **spot},  # just before the tour: no margin
        {"id": 12, "taken_at": 4500.0, **spot},  # during both tours: ambiguous
        {"id": 13, "taken_at": 1600.0, "lat": 48.5, "lon": 12.5},  # far from the tour
        {"id": 16, "taken_at": 1700.0, "lat": 47.56, "lon": 11.01},  # tour 1, alone at its spot
        {"id": 14, "taken_at": 7000.0, **spot},  # tour 2: alone at the spot
        {"id": 17, "taken_at": 6000.0, "lat": 47.57, "lon": 11.0},  # tour 2: a bunch of two
        {"id": 18, "taken_at": 6500.0, "lat": 47.57, "lon": 11.0},
        {"id": 19, "taken_at": 3000.0, "lat": 47.58, "lon": 11.0},  # 30 s apart (a pause): too
        {"id": 20, "taken_at": 3030.0, "lat": 47.58, "lon": 11.0},
    ]
    chosen = geofix.select([tour, other], photos)
    ids = {k: [p["id"] for p in v] for k, v in chosen.items()}
    assert ids == {1: [10, 15, 19, 20], 2: [17, 18]}


async def test_dry_run_apply_and_undo(
    fake_immich: FakeImmich,  # noqa: F811
    user: User,
    library: Path,  # noqa: F811
) -> None:
    fake = fake_immich  # noqa: F811
    # the fixture track: 08:00 at 47.500, pause at 47.502 until 08:12, 09:00 at 47.600
    bunch = [fake.add(ts(f"2024-06-01T{t}"), *SPOT, name=f"DSC_{t}.jpg")
             for t in ("08:05:00", "08:30:00", "08:50:00")]  # fmt: skip
    phone = fake.add(ts("2024-06-01T08:40:00"), 47.55, 11.0)  # own GPS: never touched
    before = fake.add(ts("2024-06-01T07:00:00"), *SPOT)  # same spot, but before the tour
    far = [fake.add(ts("2024-06-01T08:20:00"), 48.9, 12.9),  # shared, but nowhere near
           fake.add(ts("2024-06-01T08:21:00"), 48.9, 12.9)]  # fmt: skip
    await logged_in(user)
    await scan()
    admin = await connect_admin(fake)
    service = get_immich_service()

    tours = await geofix.dry_run(service, admin)
    [tour] = tours
    assert tour.name == "Rundweg & Gipfel" and tour.spots == [SPOT] and len(tour.track) >= 2
    by_time = sorted(tour.photos, key=lambda p: p.taken_at)
    assert [p.asset_id for p in by_time] == [a.id for a in bunch]
    assert by_time[0].new_lat == pytest.approx(47.502)  # during the pause
    assert by_time[1].new_lat == pytest.approx(47.502 + 0.098 * 18 / 48, abs=1e-6)
    assert all(p.new_lon == pytest.approx(11.0) and p.moved_m > 1000 for p in by_time)
    assert fake.updates == []  # a dry run writes nothing

    # meanwhile the user moved one of them in Immich by hand: that one is left alone
    fake.touch(bunch[2], lat=47.4, lon=11.2)
    res = await geofix.apply(service, admin, [(tour.item_id, p) for p in by_time])
    assert (res.done, res.skipped, res.failed) == (2, 1, 0)
    assert [(u[0], u[1]) for u in fake.updates] == [
        (bunch[0].id, by_time[0].new_lat), (bunch[1].id, by_time[1].new_lat),
    ]  # fmt: skip
    assert (bunch[2].lat, phone.lat, before.lat, far[0].lat) == (47.4, 47.55, SPOT[0], 48.9)
    with get_db().connect() as conn:  # the local index follows at once
        lat = conn.execute(
            "SELECT lat FROM immich_assets WHERE asset_id = ?", (bunch[0].id,)
        ).fetchone()[0]
    assert lat == by_time[0].new_lat
    [run] = geofix.history(admin)
    assert (run.photos, run.tours, run.undone) == (2, 1, False)
    # corrected photos are no longer found
    assert await geofix.dry_run(service, admin) == []

    # undo puts them back where they were
    res = await geofix.undo(service, admin, run.batch)
    assert res.done == 2
    assert (bunch[0].lat, bunch[0].lon, bunch[1].lat) == (*SPOT, SPOT[0])
    assert geofix.history(admin)[0].undone
    assert len(await geofix.dry_run(service, admin)) == 1  # ... and would be found again


async def test_key_without_update_permission(
    fake_immich: FakeImmich,  # noqa: F811
    user: User,
    library: Path,  # noqa: F811
) -> None:
    fake = fake_immich  # noqa: F811
    for t in ("08:05:00", "08:30:00"):
        fake.add(ts(f"2024-06-01T{t}"), *SPOT)
    await logged_in(user)
    await scan()
    admin = await connect_admin(fake)
    [tour] = await geofix.dry_run(get_immich_service(), admin)
    fake.readonly = True
    res = await geofix.apply(get_immich_service(), admin, [(tour.item_id, p) for p in tour.photos])
    assert res.done == 0 and "asset.update" in res.message
    assert fake.updates == [] and geofix.history(admin) == []


async def test_account_page_flow(
    fake_immich: FakeImmich,  # noqa: F811
    user: User,
    library: Path,  # noqa: F811
) -> None:
    """Dry run lists, nothing changes before "Speichern"; then undo from the history."""
    fake = fake_immich  # noqa: F811
    bunch = [fake.add(ts(f"2024-06-01T{t}"), *SPOT) for t in ("08:05:00", "08:30:00")]
    await logged_in(user)
    await scan()
    await connect_admin(fake)
    await user.open("/account")
    await user.should_see("Fotoorte korrigieren")
    user.find(marker="geofix-dry-run").click()
    await user.should_see(marker="geofix-summary", retries=50)
    await user.should_see("2 Fotos in 1 Touren würden verschoben")
    assert fake.updates == []
    user.find(marker="geofix-apply").click()
    await user.should_see("Orte in Immich ändern?")
    assert fake.updates == []  # still only asked
    user.find(marker="geofix-apply-ok").click()
    await user.should_see("2 Fotos gespeichert.", retries=50)
    assert {u[0] for u in fake.updates} == {a.id for a in bunch}
    assert all(a.lat != SPOT[0] for a in bunch)
    user.find(marker="geofix-undo").click()
    user.find(marker="geofix-undo-ok").click()
    await user.should_see("2 Fotos zurückgesetzt.", retries=50)
    assert all((a.lat, a.lon) == SPOT for a in bunch)
    await user.should_see("zurückgesetzt")


async def test_pause_burst_close_to_the_track(
    fake_immich: FakeImmich,  # noqa: F811
    user: User,
    library: Path,  # noqa: F811
) -> None:
    """Seconds apart during the pause and only ~20 m off: the watch still knows better."""
    fake = fake_immich  # noqa: F811
    burst = [fake.add(ts(f"2024-06-01T{t}"), 47.5022, 11.0) for t in ("08:06:00", "08:06:40")]
    await logged_in(user)
    await scan()
    admin = await connect_admin(fake)
    [tour] = await geofix.dry_run(get_immich_service(), admin)
    assert sorted(p.asset_id for p in tour.photos) == sorted(a.id for a in burst)
    assert all(p.new_lat == pytest.approx(47.502) and 15 < p.moved_m < 30 for p in tour.photos)
