"""Route planner R1: leg codec, leg API, saved routes (CRUD, GPX, FIT course, library copy)."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from nicegui.testing import User

from app.config import get_settings
from app.db import get_db
from app.routing import brouter, codec, plans
from app.routing.service import get_routing_service
from tests.brouter_fake import FakeBRouter
from tests.test_api import library, logged_in  # noqa: F401  (fixture)

ROOT = Path(__file__).parent
VECTORS = ROOT / "fixtures" / "plan_codec.json"
A, B, C = [11.40, 47.26], [11.45, 47.28], [11.42, 47.30]


# ------------------------------------------------------------------ codec


def test_codec_roundtrip_and_shared_vectors() -> None:
    vectors = json.loads(VECTORS.read_text())
    for v in vectors["coords"]:
        enc = codec.encode_coords([tuple(c) for c in v["coords"]])
        assert enc == v["encoded"]
        back = codec.decode_coords(enc)
        for (lon, lat, ele), want in zip(back, v["coords"], strict=True):
            assert lon == pytest.approx(want[0], abs=1e-5) and lat == pytest.approx(
                want[1], abs=1e-5
            )
            assert (ele is None) == (len(want) < 3 or want[2] is None)


def test_classify() -> None:
    assert codec.classify({"highway": "track", "tracktype": "grade2"}) == (
        codec.S_GRAVEL, codec.W_TRACK, 0)  # fmt: skip
    assert codec.classify({"highway": "tertiary"})[:2] == (codec.S_PAVED, codec.W_ROAD)
    assert codec.classify({"highway": "path", "surface": "ground"})[:2] == (
        codec.S_NATURAL, codec.W_PATH)  # fmt: skip
    assert codec.classify({"highway": "cycleway", "route_bicycle_rcn": "yes"}) == (
        codec.S_UNKNOWN, codec.W_CYCLEWAY, codec.F_CYCLE_ROUTE)  # fmt: skip
    assert codec.classify({"highway": "path", "route_hiking_lwn": "yes"})[2] == codec.F_HIKING_ROUTE


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_js_plangeo() -> None:
    r = subprocess.run(["node", str(ROOT / "js" / "plan_test.mjs")], capture_output=True,
                       text=True, timeout=60)  # fmt: skip
    assert r.returncode == 0, r.stderr + r.stdout


def test_js_height_map_search() -> None:
    r = subprocess.run(["node", str(ROOT / "js" / "hills_test.mjs")], capture_output=True,
                       text=True, timeout=60)  # fmt: skip
    assert r.returncode == 0, r.stderr + r.stdout


# ------------------------------------------------------------------ fixtures


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeBRouter:
    f = FakeBRouter()
    monkeypatch.setattr(brouter, "_transport", f.transport)
    return f


def enable() -> None:
    get_routing_service()._update(enabled=1, brouter_url="http://brouter:17777")


async def ready(user: User) -> None:
    await logged_in(user)
    enable()


# ------------------------------------------------------------------ legs API


async def test_legs_need_login_and_unlock(fake: FakeBRouter, user: User) -> None:
    body = {"profile": "hike", "legs": [[A, B]]}
    assert (await user.http_client.post("/api/route/legs", json=body)).status_code == 401
    await logged_in(user)
    assert (await user.http_client.post("/api/route/legs", json=body)).status_code == 404
    assert (await user.http_client.get("/api/route/profiles")).status_code == 404
    enable()
    assert (await user.http_client.post("/api/route/legs", json=body)).status_code == 200


async def test_legs_route_cache_and_errors(fake: FakeBRouter, user: User) -> None:
    await ready(user)
    http = user.http_client
    body = {"profile": "bike", "options": {"avoid_unsafe": "1"},
            "legs": [[A, B], [B, C, True], [C, [120.0, 47.0]]]}  # fmt: skip
    r = await http.post("/api/route/legs", json=body)
    assert r.status_code == 200
    legs = r.json()["legs"]
    assert legs[0]["ok"] and legs[0]["ele"] and legs[0]["dist_m"] > 3000
    coords = codec.decode_coords(legs[0])
    assert coords[0][:2] == pytest.approx(tuple(A)) and coords[-1][:2] == pytest.approx(tuple(B))
    assert legs[0]["sections"][0][0] == 0
    assert legs[0]["ascent_m"] + legs[0]["descent_m"] > 0
    assert legs[1]["straight"] and legs[1]["ele"] is None
    assert legs[2] == {"ok": False, "error": "unmapped", "index": 1,
                       "message": "Außerhalb der geladenen Regionen (E120_N45)"}  # fmt: skip
    assert fake.requests[0]["profile:avoid_unsafe"] == "1"
    n = len(fake.requests)
    await http.post("/api/route/legs", json=body)  # leg 1 from the cache, the failure again
    assert len(fake.requests) == n + 1
    # the choice is remembered
    prof = (await http.get("/api/route/profiles")).json()
    assert prof["profile"] == "bike"
    bike = next(p for p in prof["profiles"] if p["key"] == "bike")
    assert bike["options"]["avoid_unsafe"] == "1" and len(prof["profiles"]) == 8
    bad = await http.post("/api/route/legs", json={"profile": "ski", "legs": [[A, B]]})
    assert bad.status_code == 400
    assert (
        await http.post("/api/route/legs", json={"profile": "hike", "legs": []})
    ).status_code == 400


# ------------------------------------------------------------------ saved routes


async def test_plan_crud_gpx_course_library(fake: FakeBRouter, user: User) -> None:
    await ready(user)
    http = user.http_client
    body = {"name": "Feierabendrunde", "profile": "hike", "loop": True,
            "waypoints": [{"lon": A[0], "lat": A[1]},
                          {"lon": B[0], "lat": B[1], "name": "Hütte",
                           "stop": {"kind": "hut", "hours": "Sa,Su 10:00-18:00",
                                    "web": "javascript:x"}},
                          {"lon": C[0], "lat": C[1], "straight": True}]}  # fmt: skip
    r = await http.post("/api/plans", json=body)
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["name"] == "Feierabendrunde" and p["loop"] and p["length_m"] > 5000
    assert p["ascent_m"] > 0 and p["waypoints"][1]["name"] == "Hütte"  # a loop climbs
    assert p["waypoints"][2]["straight"]
    # a place to stop on the way: kept (OSM text), links only http(s)
    assert p["waypoints"][1]["stop"] == {"kind": "hut", "hours": "Sa,Su 10:00-18:00", "web": None}
    path = plans.gpx_path(get_settings(), "admin", p["id"])
    gpx = path.read_text()
    assert "<wpt" in gpx and "Hütte" in gpx and "<type>hiking</type>" in gpx and "<ele>" in gpx
    assert "<sym>Restaurant</sym>" in gpx

    lst = await http.get("/api/plans")
    assert [x["id"] for x in lst.json()["plans"]] == [p["id"]]
    etag = lst.headers["etag"]
    assert (await http.get("/api/plans", headers={"If-None-Match": etag})).status_code == 304
    ov = (await http.get("/api/plans/overview")).json()["plans"]
    assert ov[0]["id"] == p["id"] and len(ov[0]["lon"]) >= 2

    body["waypoints"].pop()
    body["loop"] = False
    r = await http.put(f"/api/plans/{p['id']}", json=body)
    assert r.status_code == 200 and not r.json()["loop"]
    assert r.json()["length_m"] < p["length_m"]
    assert (await http.get("/api/plans", headers={"If-None-Match": etag})).status_code == 200
    r = await http.patch(f"/api/plans/{p['id']}", json={"name": "Neu", "favorite": True})
    assert r.json()["name"] == "Neu" and r.json()["favorite"]

    g = await http.get(f"/api/plans/{p['id']}/gpx")
    assert g.status_code == 200 and b"<trkpt" in g.content
    fit = await http.get(f"/api/plans/{p['id']}/course")
    assert fit.status_code == 200 and fit.content[8:12] == b".FIT"

    lib = get_settings().users_dir / "admin" / "library"
    (lib / "Pläne").mkdir(parents=True, exist_ok=True)
    r = await http.post(f"/api/plans/{p['id']}/library", json={"folder": "Pläne"})
    assert r.status_code == 200 and (lib / r.json()["path"]).exists()
    r2 = await http.post(f"/api/plans/{p['id']}/library", json={"folder": "Pläne"})
    assert r2.json()["path"] != r.json()["path"]
    assert (await http.post(f"/api/plans/{p['id']}/library",
                            json={"folder": "../x"})).status_code in (400, 404)  # fmt: skip

    # switched off: still readable/exportable, not editable
    get_routing_service()._update(enabled=0)
    assert (await http.get(f"/api/plans/{p['id']}/gpx")).status_code == 200
    assert (await http.put(f"/api/plans/{p['id']}", json=body)).status_code == 404
    assert (await http.delete(f"/api/plans/{p['id']}")).status_code == 204
    assert not path.exists()
    assert (await http.get(f"/api/plans/{p['id']}")).status_code == 404


async def test_plans_are_private_and_validated(fake: FakeBRouter, user: User) -> None:
    from app.auth import users

    await ready(user)
    http = user.http_client
    bob = users.create_user(get_db(), "bob", "bob-password-1")
    with get_db().transaction() as conn:
        conn.execute(
            "INSERT INTO plans (owner_id, name, profile, waypoints_json, created_at, updated_at) "
            "VALUES (?, 'Bobs', 'hike', '[]', 0, 0)",
            (bob.id,),
        )
        bobs = conn.execute("SELECT id FROM plans").fetchone()[0]
    assert (await http.get(f"/api/plans/{bobs}")).status_code == 404
    assert (await http.get(f"/api/plans/{bobs}/gpx")).status_code == 404
    assert (await http.delete(f"/api/plans/{bobs}")).status_code == 404
    r = await http.post("/api/plans", json={"profile": "hike", "waypoints": [{"lon": 1, "lat": 2}]})
    assert r.status_code == 422
    r = await http.post("/api/plans", json={"profile": "hike", "waypoints": [
        {"lon": A[0], "lat": A[1]}, {"lon": 120.0, "lat": 47.0}]})  # fmt: skip
    assert r.status_code == 422 and "Außerhalb" in r.json()["detail"]


# ------------------------------------------------------------------ pages


async def test_plan_page_gate_and_entry(fake: FakeBRouter, user: User) -> None:
    await logged_in(user)
    await user.open("/plan")
    await user.should_see("Der Routenplaner ist nicht freigeschaltet.")
    enable()
    await user.open("/plan?start=11.4,47.26&profile=bike")
    await user.should_see(marker="planner")
    await user.should_see(marker="nav-plan")
    # the overview map underneath gets the user's tour cache and settings (own tours + filter)
    props = user.find(marker="planner").elements.pop()._props
    assert props["cacheKey"].startswith("u") and "viewPrefs" in props and "hiddenSources" in props
    await user.open("/plan/999")  # not mine / missing: a new plan instead
    await user.should_see(marker="planner")


async def test_routes_tab_lists_saved_plans(fake: FakeBRouter, user: User) -> None:
    await ready(user)
    body = {"name": "Hausrunde", "profile": "bike",
            "waypoints": [{"lon": A[0], "lat": A[1]}, {"lon": B[0], "lat": B[1]}]}  # fmt: skip
    p = (await user.http_client.post("/api/plans", json=body)).json()
    await user.open("/")
    await user.should_see(marker="tab-plans")
    user.find(marker="tab-plans").click()
    await user.should_see("Hausrunde")
    await user.should_see(marker=f"plan-{p['id']}")


async def test_tour_as_template(fake: FakeBRouter, user: User, library) -> None:  # noqa: F811
    from app.ui.pages.plan import template_from_item
    from tests.test_api import scan

    await ready(user)
    await scan()
    with get_db().connect() as conn:
        item_id = conn.execute("SELECT id FROM items WHERE kind = 'track' LIMIT 1").fetchone()[0]
    from app.auth import users

    me = users.list_users(get_db())[0]
    t = template_from_item(me, item_id)
    assert t is not None and 2 <= len(t["points"]) <= 8
    bob = users.create_user(get_db(), "bob", "bob-password-1")
    assert template_from_item(bob, item_id) is None  # not visible to bob


def test_js_opening_hours() -> None:
    r = subprocess.run(["node", str(ROOT / "js" / "hours_test.mjs")], capture_output=True,
                       text=True, timeout=60)  # fmt: skip
    assert r.returncode == 0, r.stderr + r.stdout


async def test_saved_route_stays_as_saved(fake: FakeBRouter, user: User) -> None:
    """The leg cache lives in memory: after a restart (or new map data) a saved route must
    come back as it was saved, not routed again."""
    await ready(user)
    http = user.http_client
    body = {"name": "Runde", "profile": "hike", "loop": True,
            "waypoints": [{"lon": A[0], "lat": A[1]}, {"lon": B[0], "lat": B[1]},
                          {"lon": C[0], "lat": C[1]}]}  # fmt: skip
    p = (await http.post("/api/plans", json=body)).json()
    pairs = [[A, B], [B, C], [C, A]]
    first = (await http.post("/api/route/legs", json={"profile": "hike", "legs": pairs})).json()[
        "legs"
    ]
    service = get_routing_service()
    service._leg_cache.clear()  # a restart
    before = len(fake.requests)
    assert (await http.get(f"/api/plans/{p['id']}")).status_code == 200
    again = (await http.post("/api/route/legs", json={"profile": "hike", "legs": pairs})).json()[
        "legs"
    ]
    assert len(fake.requests) == before  # nothing routed again
    assert [(leg["lon"], leg["lat"]) for leg in again] == [
        (leg["lon"], leg["lat"]) for leg in first
    ]

    # saved before the legs were kept: cut from the GPX
    plans.legs_path(get_settings(), "admin", p["id"]).unlink()
    service._leg_cache.clear()
    assert (await http.get(f"/api/plans/{p['id']}")).status_code == 200
    old = (await http.post("/api/route/legs", json={"profile": "hike", "legs": pairs})).json()[
        "legs"
    ]
    assert len(fake.requests) == before
    assert all(leg["ok"] for leg in old) and len(old) == 3
    assert (await http.delete(f"/api/plans/{p['id']}")).status_code == 204
    assert not plans.legs_path(get_settings(), "admin", p["id"]).exists()


async def test_own_profile_is_uploaded_and_falls_back(fake: FakeBRouter, user: User) -> None:
    """The bike profile is our own (pathifier-trekking.brf): uploaded once as a custom profile,
    again when BRouter has cleaned it up, and stock trekking answers if uploading fails."""
    await ready(user)
    http = user.http_client
    service = get_routing_service()
    service._leg_cache.clear()
    body = {"profile": "bike", "options": {"smooth_descents": "1"}, "legs": [[A, B]]}
    leg = (await http.post("/api/route/legs", json=body)).json()["legs"][0]
    assert leg["ok"] and list(fake.uploaded) == ["custom_1"]
    assert "smooth_descents" in fake.uploaded["custom_1"]
    assert fake.requests[-1]["profile"] == "custom_1"
    assert fake.requests[-1]["profile:smooth_descents"] == "1"
    # cleaned up on the server: uploaded again, the leg still comes
    fake.profiles.discard("custom_1")
    service._leg_cache.clear()
    leg = (await http.post("/api/route/legs", json=body)).json()["legs"][0]
    assert leg["ok"] and fake.requests[-1]["profile"] == "custom_2"
    # uploads refused: the stock profile it builds on
    service._custom_ids.clear()
    service._leg_cache.clear()
    fake.refuse_uploads = True
    leg = (await http.post("/api/route/legs", json=body)).json()["legs"][0]
    assert leg["ok"] and fake.requests[-1]["profile"] == "trekking"
