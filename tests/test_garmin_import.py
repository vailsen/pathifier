# ruff: noqa: F811  (pytest fixtures imported from test_garmin)
import io
import json
import zipfile
from pathlib import Path

import numpy as np

from app.auth import users
from app.config import get_settings
from app.db import Database
from app.ingest.fitwrite import CoursePoint, encode_course
from app.integrations import garmin_import as gi
from app.library.garmin_tree import GarminTree
from tests.test_garmin import (  # noqa: F401  (fixtures)
    FakeServer,
    anna,
    connect,
    server,
    services,
    synth,
)


def _zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _course() -> bytes:
    lat = np.linspace(47.0, 47.05, 30)
    return encode_course(
        [CoursePoint(1_700_000_000 + 60.0 * i, float(a), 11.0, 500.0, 100.0 * i)
         for i, a in enumerate(lat)], "Runde", 1,
    )  # fmt: skip


def export(tmp: Path, fake: FakeServer, ids: list[int], *, summary: bool, wrong: set[int]) -> Path:
    """Garmin's layout: an outer ZIP with a ZIP of uploaded files and a JSON summary."""
    fits = {}
    for i in ids:
        # some files carry a number that is no activity id (upload ids and the like)
        name = f"anna@example.org_{9_000_000_000 + i if i in wrong else i}.fit"
        fits[name] = fake.fits[i]
    fits["anna@example.org_123456789012.fit"] = _course()  # a course: no activity
    fits["anna@example.org_123456789013.fit"] = b"\x0e\x10garbage"  # unreadable
    inner = _zip(fits)
    outer: dict[str, bytes] = {
        "DI_CONNECT/DI-Connect-Uploaded-Files/UploadedFiles_0-_Part1.zip": inner
    }
    if summary:
        acts = [{"activityId": i, "name": f"Pendeln {i}", "activityType": "road_biking",
                 "startTimeGmt": fake.starts[i] * 1000} for i in ids]  # fmt: skip
        outer["DI_CONNECT/DI-Connect-Fitness/anna_0_summarizedActivities.json"] = json.dumps(
            [{"summarizedActivitiesExport": acts}]
        ).encode()
    path = tmp / "garmin-export.zip"
    path.write_bytes(_zip(outer))
    return path


def store() -> Path:
    return get_settings().users_dir / "anna" / "garmin"


async def test_import_with_summary_then_sync_skips_it(
    db: Database,
    anna: users.User,
    services,
    server: FakeServer,
    tmp_path: Path,
) -> None:
    garmin, _ = services
    ids = sorted(server.fits)[:10]
    wrong = set(ids[:4])
    result = await garmin.import_export(anna.id, [export(tmp_path, server, ids, summary=True,
                                                         wrong=wrong)])  # fmt: skip
    assert result is not None
    assert (result.imported, result.known, result.no_gps, result.failed) == (10, 0, 1, 1)
    # named by the real activity id (from the summary), even where the file name was wrong
    assert sorted(int(p.stem) for p in store().glob("*.fit")) == ids
    with db.connect() as conn:
        tree = GarminTree(conn, anna.id)
    assert {a.name for a in tree.activities} == {f"Pendeln {i}" for i in ids}  # Garmin's titles
    assert garmin.status(anna.id).state == "idle" and "10 Aktivitäten importiert" in (
        garmin.status(anna.id).message or ""
    )

    # importing again changes nothing
    again = await garmin.import_export(anna.id, [tmp_path / "garmin-export.zip"])
    assert again is not None and (again.imported, again.known) == (0, 10)

    # the sync only downloads what the export did not bring
    await connect(garmin, anna)
    await garmin.sync(anna.id)
    assert set(server.downloads) == set(server.fits) - set(ids)
    assert len(list(store().glob("*.fit"))) == len(server.fits)


async def test_import_without_ids_is_adopted_by_the_sync(
    db: Database,
    anna: users.User,
    services,
    server: FakeServer,
    tmp_path: Path,
) -> None:
    garmin, _ = services
    ids = sorted(server.fits)[:5]
    src = tmp_path / "fits"
    src.mkdir()
    for n, i in enumerate(ids):  # a folder of FITs without any id in their names
        (src / f"activity-{n}.fit").write_bytes(server.fits[i])
    result = await garmin.import_export(anna.id, [src])
    assert result is not None and result.imported == 5
    assert all(p.name.startswith("import-") for p in store().glob("*.fit"))

    await connect(garmin, anna)
    await garmin.sync(anna.id)
    assert not set(server.downloads) & set(ids)  # renamed, not downloaded again
    assert sorted(int(p.stem) for p in store().glob("*.fit")) == sorted(server.fits)


def test_summary_layouts_and_names() -> None:
    data = {"x": [{"summarizedActivitiesExport": [
        {"activityId": 11111111111, "name": "Runde", "activityType": {"typeKey": "hiking"},
         "beginTimestamp": 1_700_000_000_000},
        {"activityId": "22222222222", "startTimeGmt": "2024-06-01T08:00:00Z"},
    ]}]}  # fmt: skip
    acts = {a.id: a for a in gi.summary_activities(data)}
    assert acts[11111111111].type_key == "hiking" and acts[11111111111].start_time == 1_700_000_000
    assert acts[22222222222].start_time == 1_717_228_800
    assert gi.file_id("anna@example.org_12345678901.fit") == 12345678901
    assert gi.file_id("activity-3.fit") is None
    summary = gi._Starts([(1_700_000_000.0, 42424242)])
    assert gi.target_name("x_99999999999.fit", 1_700_000_030, summary, {42424242}) == (
        42424242, "42424242.fit",
    )  # fmt: skip
    assert gi.target_name("x.fit", 1_600_000_000, summary, {42424242})[1] == (
        "import-20200913-122640.fit"
    )


async def test_import_dialog_from_drop_folder(synth: Path, user) -> None:
    from nicegui.testing import User  # noqa: F401  (type of ``user``)

    from app.db import get_db
    from tests.test_ui import login

    drop = get_settings().users_dir / "admin" / "garmin-import" / "Export"
    drop.mkdir(parents=True)
    fits = sorted((synth / "garmin").glob("*.fit"))[:3]
    for f in fits:
        (drop / f"admin_{f.stem}.fit").write_bytes(f.read_bytes())
    await login(user)
    await user.should_see("Bibliothek", retries=30)
    user.find(marker="garmin-import").click()
    await user.should_see("Garmin-Export importieren")
    user.find(marker="garmin-import-folder").click()
    await user.should_see("3 Aktivitäten importiert", retries=100)
    admin = users.list_users(get_db())[0]
    garmin_store = get_settings().users_dir / admin.username / "garmin"
    assert sorted(p.stem for p in garmin_store.glob("*.fit")) == sorted(f.stem for f in fits)
    assert (drop / f"admin_{fits[0].stem}.fit").exists()  # the user's drop folder stays as is


async def test_titles_arrive_later(
    db: Database, anna: users.User, services, server: FakeServer, tmp_path: Path
) -> None:
    """The reported bug: activities indexed before the export's titles were known stayed
    "Ohne Titel". Importing the export again fills them in; without titles: type + date."""
    garmin, _ = services
    ids = sorted(server.fits)[:4]
    src = tmp_path / "fits"
    src.mkdir()
    for i in ids:
        (src / f"{i}.fit").write_bytes(server.fits[i])
    await garmin.import_export(anna.id, [src])  # no summary: no titles yet

    def names() -> set[str]:
        with db.connect() as conn:
            return {r[0] for r in conn.execute(
                "SELECT i.name FROM items i JOIN files f ON f.id = i.file_id "
                "WHERE f.source = 'garmin'")}  # fmt: skip

    assert all(n and n[-4:].isdigit() and "." in n for n in names())  # e.g. "Rad 03.05.2024"
    result = await garmin.import_export(
        anna.id, [export(tmp_path, server, ids, summary=True, wrong=set())]
    )
    assert result is not None and result.known == 4 and result.imported == 0
    assert names() == {f"Pendeln {i}" for i in ids}
