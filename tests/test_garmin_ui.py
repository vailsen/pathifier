import asyncio
from concurrent.futures import ThreadPoolExecutor

import pytest
from nicegui import ElementFilter, ui
from nicegui.testing import User

from app.auth import users
from app.db import get_db
from app.integrations import garmin_sync
from app.library.service import get_library_service
from tests.test_garmin import FakeBackend, FakeServer, server, synth  # noqa: F401  (fixtures)
from tests.test_ui import login


@pytest.fixture
def fake_garmin(server: FakeServer, monkeypatch: pytest.MonkeyPatch) -> FakeServer:  # noqa: F811
    monkeypatch.setattr(garmin_sync, "ConnectBackend", lambda: FakeBackend(server))
    return server


async def test_connect_with_mfa_and_sync(fake_garmin: FakeServer, user: User) -> None:
    # fake_garmin comes first: the user fixture starts the app (and the Garmin service)
    await user.open("/login")
    get_library_service()._pool = ThreadPoolExecutor(2)  # type: ignore[assignment]
    await login(user)
    await user.should_see("Nicht verbunden.", retries=30)
    # the connection is a setting: the panel's link leads to the account page
    user.find("garmin-connect").click()
    await user.should_see("Garmin Connect", retries=30)
    await user.should_see(marker="garmin-email")
    user.find("garmin-email").type("anna@example.org")
    user.find("garmin-password").type("falsch")
    user.find("garmin-login").click()
    await user.should_see("Garmin hat die Anmeldung abgelehnt. Bitte neu verbinden.")

    user.find("garmin-password").type("garmin-pass")
    user.find("garmin-login").click()
    await user.should_see("garmin-mfa")
    user.find("garmin-mfa").type("123456")
    user.find("garmin-mfa-ok").click()
    await user.should_see("Mit Garmin verbunden – Synchronisation läuft.")

    # the sync runs in the background; the status line and the tree follow
    admin = users.list_users(get_db())[0]
    service = garmin_sync.get_garmin_service()
    for _ in range(200):
        if service.status(admin.id).initial_done:
            break
        await asyncio.sleep(0.05)
    status = service.status(admin.id)
    assert status.state == "idle" and status.activities == len(fake_garmin.fits)
    await user.should_see(marker="garmin-disconnect", retries=30)  # the card shows the account
    await user.open("/")
    await user.should_see(f"{len(fake_garmin.fits)} Aktivitäten", retries=40)
    with user:
        [tree] = list(ElementFilter(kind=ui.tree, marker="garmin-tree", only_visible=False))
    years = [n["label"] for n in tree._props["nodes"]]
    assert years and all("(" in y for y in years)  # e.g. "2023 (5)"

    # "Nur das zeigen" right on a year: only its activities on the map; the map reports the
    # focus back and the sidebar offers "Alle zeigen" until it ends
    from app.ui.components.map import OverviewMap

    with user:
        [omap] = list(ElementFilter(kind=OverviewMap))
    calls: list = []
    real = omap.run_method
    omap.run_method = lambda name, *args: calls.append((name, args))  # type: ignore[method-assign]
    year = tree._props["nodes"][0]
    user.find(marker="garmin-tree").trigger("node_focus", {"id": year["id"]})
    [(name, (ids, label))] = calls
    assert name == "focusOn" and ids and label == "Garmin · " + year["label"].split(" (")[0]
    await user.should_not_see(marker="garmin-focus-clear")
    user.find(kind=OverviewMap).trigger("focus", {"on": True, "label": label})
    await user.should_see(marker="garmin-focus-clear")
    user.find(marker="garmin-focus-clear").click()
    assert calls[-1][0] == "clearFocus"
    user.find(kind=OverviewMap).trigger("focus", {"on": False, "label": ""})
    await user.should_not_see(marker="garmin-focus-clear")
    omap.run_method = real  # type: ignore[method-assign]

    # a hidden activity is found again with "… ausgeblendete zeigen" (all groups open)
    from app.library.organise import Target, update_hidden

    with get_db().connect() as conn:
        item_id, rel = conn.execute(
            "SELECT i.id, f.rel_path FROM items i JOIN files f ON f.id = i.file_id "
            "WHERE f.source = 'garmin' ORDER BY i.id LIMIT 1"
        ).fetchone()
    update_hidden(get_db(), admin, Target(admin.id, "item", str(item_id), rel), True)
    await user.should_see("1 ausgeblendete zeigen", retries=30)
    user.find(marker="garmin-only-hidden").click()
    await user.should_see("Alle Aktivitäten zeigen")

    def leaves(nodes: list[dict]) -> list[str]:
        return [n["id"] for n in nodes if n["id"].startswith("gi:")] + [
            x for n in nodes for x in leaves(n.get("children") or [])
        ]

    assert leaves(tree._props["nodes"]) == [f"gi:{item_id}"]
    user.find(marker="garmin-only-hidden").click()
    await user.should_see("1 ausgeblendete zeigen")
    await user.should_not_see(marker="garmin-show-hidden")
    # "Alle einblenden" while only the hidden ones are listed
    user.find(marker="garmin-only-hidden").click()
    user.find(marker="garmin-show-hidden").click()
    await user.should_see("1 Aktivitäten eingeblendet.")
    await user.should_not_see(marker="garmin-only-hidden", retries=30)

    def fake_ids() -> list[int]:
        with get_db().connect() as conn:
            return [r[0] for r in conn.execute(
                "SELECT i.id FROM items i JOIN files f ON f.id = i.file_id "
                "WHERE f.source = 'garmin' ORDER BY i.id")]  # fmt: skip

    # multi-select activities and link them into the library (no copy); unlink again
    with get_db().connect() as conn:
        solo = conn.execute(
            "SELECT i.id FROM items i JOIN files f ON f.id = i.file_id WHERE f.source = 'garmin' "
            "AND NOT EXISTS (SELECT 1 FROM items d WHERE d.duplicate_of = i.id) "
            "ORDER BY i.id LIMIT 1"
        ).fetchone()[0]
    user.find(marker="garmin-multi").click()
    user.find(marker="garmin-tree").trigger("update:ticked", [f"gi:{solo}"])
    await user.should_see("1 ausgewählt")
    user.find(marker="garmin-link").click()
    await user.should_see("In Ordner verknüpfen")
    user.find(marker="garmin-link-ok").click()
    await user.should_see("1 verknüpft.", retries=30)
    with user:
        [lib] = list(ElementFilter(kind=ui.tree, marker="library-tree", only_visible=False))
    for _ in range(40):
        if any(n["id"] == f"l:{solo}:" for n in lib._props["nodes"]):
            break
        await asyncio.sleep(0.05)
    link = next(n for n in lib._props["nodes"] if n["id"] == f"l:{solo}:")
    assert link["link"] and link["acts"] == "hsu"
    # the map selects the activity: highlighted in both trees; another one: the link drops it
    from app.ui.components.map import OverviewMap

    user.find(marker="garmin-multi").click()  # back to single selection
    user.find(kind=OverviewMap).trigger("select", {"id": solo})
    await user.should_see(marker="garmin-details")
    assert lib._props["selected"] == f"l:{solo}:"
    other = next(i for i in fake_ids() if i != solo)
    user.find(kind=OverviewMap).trigger("select", {"id": other})
    for _ in range(20):
        if lib._props.get("selected") is None:
            break
        await asyncio.sleep(0.05)
    assert lib._props.get("selected") is None
    user.find(marker="library-tree").trigger("node_action", {"id": f"l:{solo}:", "action": "u"})
    await user.should_see("Verknüpfung entfernt", retries=30)
    with get_db().connect() as conn:
        assert conn.execute("SELECT count(*) FROM garmin_links").fetchone()[0] == 0

    # shared directly with another user (read-only): marked in the Garmin tree, listed under
    # "Geteilt"; the owner changes the share from there
    bob = users.create_user(get_db(), "bob", "password-1234")
    user.find(kind=OverviewMap).trigger("select", {"id": solo})
    await user.should_see(marker="garmin-share")
    user.find(marker="garmin-share").click()
    await user.should_see("Noch nicht freigegeben.")
    user.find(marker="garmin-share-grantee").click()
    user.find("bob").click()
    await user.should_see("Freigegeben für bob.")
    with get_db().connect() as conn:
        rows = conn.execute("SELECT item_id, grantee_kind, grantee_id FROM garmin_shares")
        assert [tuple(r) for r in rows] == [(solo, "user", bob.id)]
    user.find(marker="garmin-share-done").click()
    with user:
        [shared] = list(ElementFilter(kind=ui.tree, marker="shared-tree", only_visible=False))
    for _ in range(40):
        if any(n["id"] == f"s|g:{solo}" for n in shared._props["nodes"]):
            break
        await asyncio.sleep(0.05)
    node = next(n for n in shared._props["nodes"] if n["id"] == f"s|g:{solo}")
    # nothing to unlink, rename or delete - but the share can be changed right there
    assert node["acts"] == "hsf"
    user.find(marker="garmin-share").click()
    user.find(marker="garmin-share-remove").click()
    await user.should_see("Noch nicht freigegeben.")
    with get_db().connect() as conn:
        assert conn.execute("SELECT count(*) FROM garmin_shares").fetchone()[0] == 0


async def test_activity_without_track(user: User) -> None:
    """Strength training (no positions): in the Garmin tree and the statistics, with its own
    detail view - never on the map."""
    from app.integrations.garmin import Activity
    from app.integrations.garmin_sync import get_garmin_service
    from app.ui.components.stats import StatsView
    from tests.test_garmin_summary import STRENGTH

    await login(user)
    await user.should_see("Bibliothek", retries=30)
    admin = users.list_users(get_db())[0]
    get_garmin_service()._save_metadata(
        admin.id, [Activity(9001, "Krafttraining", "strength_training", 1.7e9, 3000.0,
                            raw=STRENGTH)],
    )  # fmt: skip
    await user.open("/")
    await user.should_see(marker="garmin-tree", retries=30)
    user.find(marker="garmin-tree").trigger("update:selected", "ga:9001")
    await user.should_see(marker="activity-title")  # a click opens its details right away
    await user.should_see(marker="garmin-activity-details")  # and they can be opened again
    await user.should_see("Ohne Strecke – nicht auf der Karte, aber in der Statistik.")
    await user.should_see(marker="activity-zones")
    await user.should_see(marker="activity-sets")
    await user.should_see("Bench Press")
    await user.should_see("Anaerob")  # training effect, in German

    # the endpoint: own summaries, revalidated by ETag
    r = await user.http_client.get("/api/garmin/activities")
    data = r.json()
    row = dict(zip(data["fields"], data["rows"][0], strict=True))
    assert (row["aid"], row["item"], row["type"], row["sets"]) == (9001, None, "strength", 12)
    again = await user.http_client.get(
        "/api/garmin/activities", headers={"If-None-Match": r.headers["etag"]}
    )
    assert again.status_code == 304

    # the dashboard loads them and opens the same view
    await user.open("/stats")
    with user:
        [stats] = list(ElementFilter(kind=StatsView, only_visible=False))
    assert stats._props["activitiesUrl"] == "/api/garmin/activities"
    user.find(kind=StatsView).trigger("activity", {"aid": 9001})
    await user.should_see(marker="activity-title")


async def test_activity_details_from_the_fit(user: User, synth) -> None:  # noqa: F811
    """No values from Garmin's list (yet): the details read the activity's own FIT."""
    from app.config import get_settings
    from app.integrations.garmin import Activity
    from app.integrations.garmin_sync import garmin_dir, get_garmin_service

    await login(user)
    await user.should_see("Bibliothek", retries=30)
    admin = users.list_users(get_db())[0]
    folder = garmin_dir(get_settings(), admin.username)
    folder.mkdir(parents=True, exist_ok=True)
    fit = sorted((synth / "garmin").glob("*.fit"))[0]
    (folder / "9005.fit").write_bytes(fit.read_bytes())
    get_garmin_service()._save_metadata(
        admin.id, [Activity(9005, "Laufband", "treadmill_running", 1.6e9, 1800.0)]
    )
    from app.ui.activity_detail import open_activity

    with user:
        await open_activity(admin, 9005)
    await user.should_see(marker="activity-title")
    await user.should_see("kcal")  # from the FIT's session
    await user.should_not_see(marker="activity-no-values")
    with get_db().connect() as conn:
        assert (
            conn.execute(
                "SELECT fit_read FROM garmin_activities WHERE activity_id = 9005"
            ).fetchone()[0]
            == 1
        )
