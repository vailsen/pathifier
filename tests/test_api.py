import json
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from nicegui.testing import User

from app.auth import users
from app.config import get_settings
from app.db import get_db
from app.library.service import get_library_service
from tests.conftest import ADMIN_USER
from tests.test_ui import login

FIXTURES = Path(__file__).parent / "fixtures"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture
def library() -> Path:
    root = get_settings().users_dir / ADMIN_USER / "library"
    (root / "Touren").mkdir(parents=True)
    shutil.copy(FIXTURES / "simple.gpx", root / "Touren" / "Runde.gpx")
    shutil.copy(FIXTURES / "ride.geojson", root / "ride.geojson")
    return root


async def scan() -> None:
    service = get_library_service()
    service._pool = ThreadPoolExecutor(1)  # no process spawning in tests
    await service.scan(users.list_users(get_db())[0].id)


async def logged_in(user: User) -> None:
    await login(user)
    # login + redirect + building the home page takes ~0.4 s; the default wait is 0.3 s
    await user.should_see("Bibliothek", retries=30)


def decode(response) -> dict:
    return json.loads(response.content)


async def test_api_requires_login(user: User) -> None:
    await user.open("/login")
    for path in ("/api/overview", "/api/items/1", "/api/items/1/thumbnail"):
        assert (await user.http_client.get(path)).status_code == 401


async def test_overview_full_delta_and_etag(user: User, library: Path) -> None:
    await logged_in(user)
    await scan()
    r = await user.http_client.get("/api/overview", headers={"Accept-Encoding": "br"})
    assert r.status_code == 200 and r.headers["content-encoding"] == "br"
    data = r.json()  # httpx decodes br/gzip transparently
    assert data["full"] and data["fields"][0] == "id"
    assert len(data["items"]) == 6
    by_name = {i[data["fields"].index("name")]: i for i in data["items"]}
    track = dict(zip(data["fields"], by_name["Rundweg & Gipfel"], strict=True))
    assert track["kind"] == "track" and track["type"] == "hiking" and track["geom"]
    assert {t["key"] for t in data["types"]} >= {"hiking", "other"}

    etag = r.headers["etag"]
    again = await user.http_client.get("/api/overview", headers={"If-None-Match": etag})
    assert again.status_code == 304

    # delta: delete one file, rename a track in another
    rev = data["rev"]
    (library / "ride.geojson").unlink()
    gpx = library / "Touren" / "Runde.gpx"
    gpx.write_text(gpx.read_text().replace("Rundweg &amp; Gipfel", "Umbenannt"))
    await scan()
    r = await user.http_client.get(
        f"/api/overview?since={rev}&scope={data['scope']}",
        headers={"Accept-Encoding": "gzip"},
    )
    assert r.headers["content-encoding"] == "gzip"
    delta = r.json()
    assert not delta["full"]
    assert len(delta["deleted"]) == 2
    assert "Umbenannt" in {i[delta["fields"].index("name")] for i in delta["items"]}


async def test_item_streams_and_ownership(user: User, library: Path) -> None:
    await logged_in(user)
    await scan()
    data = decode(
        await user.http_client.get("/api/overview", headers={"Accept-Encoding": "identity"})
    )
    ids = {i[data["fields"].index("name")]: i[0] for i in data["items"]}
    r = await user.http_client.get(
        f"/api/items/{ids['Rundweg & Gipfel']}", headers={"Accept-Encoding": "identity"}
    )
    assert r.status_code == 200
    streams = decode(r)
    assert streams["kind"] == "track" and len(streams["lat"]) == 6
    assert (
        await user.http_client.get(
            f"/api/items/{ids['Rundweg & Gipfel']}", headers={"If-None-Match": r.headers["etag"]}
        )
    ).status_code == 304
    gpx = await user.http_client.get(f"/api/export/gpx/{ids['Rundweg & Gipfel']}")
    assert gpx.status_code == 200 and gpx.text.count("<trkpt") == 6
    assert "Rundweg" in gpx.headers["content-disposition"]

    # someone else's item is invisible
    other = users.create_user(get_db(), "bob", "bob-password-1")
    with get_db().connect() as conn:
        conn.execute("UPDATE items SET owner_id = ? WHERE id = ?", (other.id, ids["Gipfel"]))
    assert (await user.http_client.get(f"/api/items/{ids['Gipfel']}")).status_code == 404
    assert (await user.http_client.get(f"/api/export/gpx/{ids['Gipfel']}")).status_code == 404


async def test_thumbnail_roundtrip(user: User, library: Path) -> None:
    await logged_in(user)
    await scan()
    data = decode(
        await user.http_client.get("/api/overview", headers={"Accept-Encoding": "identity"})
    )
    item_id = data["items"][0][0]
    url = f"/api/items/{item_id}/thumbnail"
    assert (await user.http_client.get(url)).status_code == 404
    assert (await user.http_client.post(url, content=b"<svg/>")).status_code == 415
    assert (
        await user.http_client.post(url, content=b"\x89PNG" + b"0" * 600_000)
    ).status_code == 413
    assert (await user.http_client.post(url, content=PNG)).status_code == 204
    r = await user.http_client.get(url)
    assert r.status_code == 200 and r.content == PNG and r.headers["content-type"] == "image/png"
