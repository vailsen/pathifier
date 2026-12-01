import shutil
import subprocess
from pathlib import Path

import pytest
from nicegui import ElementFilter
from nicegui.testing import User

from app import prefs
from app.auth import users
from app.db import Database, get_db
from app.ingest.types import ACTIVITY_TYPES
from app.library import organise
from app.ui.components.stats import StatsView
from tests.test_api import library, logged_in, scan  # noqa: F401  (fixture)

ROOT = Path(__file__).parent


def test_type_palette_in_sync(db: Database) -> None:
    """Colours in the DB (migration 0007) equal the Python list; the chart order is complete."""
    with db.connect() as conn:
        rows = {r["key"]: (r["color"], r["chart_order"]) for r in conn.execute(
            "SELECT key, color, chart_order FROM activity_types")}  # fmt: skip
    assert {k: c.upper() for k, (c, _) in rows.items()} == {
        t.key: t.color.upper() for t in ACTIVITY_TYPES
    }
    assert sorted(o for _, o in rows.values()) == list(range(1, len(ACTIVITY_TYPES) + 1))
    assert rows["other"][1] == len(ACTIVITY_TYPES)  # "Sonstiges" always last


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_shared_filter_predicate() -> None:
    result = subprocess.run(
        ["node", str(ROOT / "js" / "data_test.mjs")], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_replay_timeline() -> None:
    """Simulation (detail) and race (group): the replay clock in pathifier_sim.js."""
    result = subprocess.run(
        ["node", str(ROOT / "js" / "sim_test.mjs")], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_explorer_tiles() -> None:
    """Explorer tiles on the map (pathifier_explore.js): grid traversal, max square/cluster."""
    result = subprocess.run(
        ["node", str(ROOT / "js" / "explore_test.mjs")], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_training_load() -> None:
    """Training load helpers (pathifier_load.js): effect, TRIMP, weeks, acute/chronic, hours."""
    result = subprocess.run(
        ["node", str(ROOT / "js" / "load_test.mjs")], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_photo_batches_layout() -> None:
    """Photo batches on the detail map (pathifier_photos.js): a short column + a collector."""
    result = subprocess.run(
        ["node", str(ROOT / "js" / "photos_test.mjs")], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"


async def test_stats_page(user: User, library: Path) -> None:  # noqa: F811
    await logged_in(user)
    await scan()
    admin = users.list_users(get_db())[0]
    organise.save_smart_folder(get_db(), admin.id, "Alpentouren", {"types": ["hiking"]})
    user.find("nav-stats").click()
    await user.should_see("stats", retries=30)
    with user:
        [view] = list(ElementFilter(kind=StatsView))
    assert view.props["cacheKey"] == f"u{admin.id}"  # the map's IndexedDB copy is reused
    assert view.props["smartFolders"] == [
        {"id": 1, "name": "Alpentouren", "filter": {"types": ["hiking"]}}
    ]
    # the fitness card's default home loop: a star in its menu, kept per user
    assert view.props["defaultLoop"] is None
    user.find(kind=StatsView).trigger("default-loop", {"id": 7})
    with get_db().connect() as conn:
        assert prefs.default_loop(conn, admin.id) == 7
    user.find(kind=StatsView).trigger("default-loop", {"id": None})  # star off again
    with get_db().connect() as conn:
        assert prefs.default_loop(conn, admin.id) is None

    # a record or calendar day opens the tour's details
    with get_db().connect() as conn:
        item_id = conn.execute("SELECT id FROM items WHERE name = 'Rundweg & Gipfel'").fetchone()[0]
    user.find(kind=StatsView).trigger("open", {"id": item_id})
    await user.should_see("detail-title")
    user.find("nav-map").click()
    await user.should_see("Bibliothek", retries=30)


async def test_overview_types_carry_chart_order(user: User, library: Path) -> None:  # noqa: F811
    await logged_in(user)
    r = await user.http_client.get("/api/overview", headers={"Accept-Encoding": "identity"})
    types = {t["key"]: t for t in r.json()["types"]}
    assert types["cycling"]["ord"] == 1 and types["other"]["ord"] == 11  # always last
    assert (types["strength"]["ord"], types["fitness"]["ord"]) == (9, 10)
    assert types["hiking"]["color"].upper() == "#EB6834"
