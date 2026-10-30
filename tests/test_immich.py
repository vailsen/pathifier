import io
import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from fastapi import HTTPException
from nicegui.testing import User

from app.api.immich import _asset, photo_layer
from app.auth import secrets, users
from app.db import Database, get_db
from app.integrations import immich_sync
from app.integrations.immich import (
    ImmichAuthError,
    ImmichClient,
    ImmichError,
    normalize_url,
    parse_asset,
)
from app.integrations.immich_sync import ImmichService, get_immich_service, photos_for_item
from app.library import repo
from tests.immich_fake import KEY, FakeImmich
from tests.test_api import library, logged_in, scan  # noqa: F401  (fixture)

URL = "http://immich.local:2283"


def ts(text: str) -> float:
    return datetime.fromisoformat(text).replace(tzinfo=UTC).timestamp()


@pytest.fixture
def fake() -> FakeImmich:
    return FakeImmich()


@pytest.fixture
def service(db: Database, fake: FakeImmich) -> ImmichService:
    from app.config import get_settings

    svc = ImmichService(db, get_settings(), ImmichClient(fake.transport()))
    svc.request_sync = lambda *_a, **_k: None  # type: ignore[method-assign]  # tests await sync()
    return svc


@pytest.fixture
def anna(db: Database) -> users.User:
    return users.create_user(db, "anna", "password-1234")


def index(db: Database, user_id: int) -> dict[str, tuple]:
    with db.connect() as conn:
        return {
            r[0]: tuple(r[1:])
            for r in conn.execute(
                "SELECT asset_id, taken_at, lat, lon, kind FROM immich_assets WHERE user_id = ?",
                (user_id,),
            )
        }


# ------------------------------------------------------------------ pure functions


def test_normalize_url() -> None:
    assert normalize_url(" https://fotos.example.org/ ") == "https://fotos.example.org"
    assert normalize_url("http://nas:2283/api/") == "http://nas:2283"
    for bad in ("fotos.example.org", "ftp://x", "https://"):
        with pytest.raises(ImmichError):
            normalize_url(bad)


def test_parse_asset_skips_what_does_not_belong_on_a_map() -> None:
    fake = FakeImmich()
    ok = fake.add(ts("2024-06-01T08:05:00"), 47.5, 11.0, type="VIDEO", name="clip.mp4")
    asset = parse_asset(ok.json())
    assert asset and asset.kind == "video" and asset.lat == 47.5 and asset.name == "clip.mp4"
    assert asset.taken_at == ts("2024-06-01T08:05:00")
    no_gps = parse_asset(fake.add(ts("2024-06-01T08:06:00"), None, None).json())
    assert no_gps and no_gps.lat is None and no_gps.lon is None
    null_island = parse_asset(fake.add(ts("2024-06-01T08:06:00"), 0.0, 0.0).json())
    assert null_island and null_island.lat is None
    for changes in ({"trashed": True}, {"visibility": "hidden"}, {"visibility": "locked"}):
        a = fake.add(ts("2024-06-01T08:07:00"), 47.5, 11.0)
        for k, v in changes.items():
            setattr(a, k, v)
        assert parse_asset(a.json()) is None
    assert parse_asset({"id": "../../etc/passwd", "fileCreatedAt": "2024-06-01T08:00:00Z"}) is None
    assert parse_asset({**ok.json(), "fileCreatedAt": "kaputt"}) is None


def test_photo_without_time_zone_is_local_time() -> None:
    """The camera wrote 15:59:44 without a zone; Immich took it as UTC (shows 17:59:44 +02:00
    in summer). It was German time: 13:59:44 UTC."""
    raw = {
        "id": "4f5c8b0e-1a2b-4c3d-8e9f-0a1b2c3d4e5f", "type": "IMAGE",
        "fileCreatedAt": "2026-07-12T15:59:44.000Z", "localDateTime": "2026-07-12T15:59:44.000Z",
        "exifInfo": {"dateTimeOriginal": "2026-07-12T15:59:44.000Z", "timeZone": None},
    }  # fmt: skip
    assert parse_asset(raw).taken_at == ts("2026-07-12T13:59:44")
    winter = {**raw, "localDateTime": "2026-01-12T15:59:44.000Z",
              "exifInfo": {"dateTimeOriginal": "2026-01-12T15:59:44.000Z"}}  # fmt: skip
    assert parse_asset(winter).taken_at == ts("2026-01-12T14:59:44")  # CET: 1 h
    # with a zone (phones), or without an EXIF time at all: Immich's moment stays
    zoned = {**raw, "fileCreatedAt": "2026-07-12T13:59:44.000Z", "exifInfo": {
        "dateTimeOriginal": "2026-07-12T13:59:44.000Z", "timeZone": "Europe/Berlin"}}  # fmt: skip
    assert parse_asset(zoned).taken_at == ts("2026-07-12T13:59:44")
    no_exif_time = {**raw, "exifInfo": {"timeZone": None}}
    assert parse_asset(no_exif_time).taken_at == ts("2026-07-12T15:59:44")
    video = {**raw, "type": "VIDEO"}
    assert parse_asset(video).taken_at == ts("2026-07-12T15:59:44")


# ------------------------------------------------------------------ connect + sync


async def test_connect_rejects_wrong_key(db: Database, anna, service: ImmichService) -> None:
    with pytest.raises(ImmichAuthError):
        await service.connect(anna.id, URL, "wrong")
    assert secrets.load(db, anna.id, "immich") is None
    assert not service.status(anna.id).connected


async def test_unreachable_server(db: Database, anna) -> None:
    from app.config import get_settings

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    svc = ImmichService(db, get_settings(), ImmichClient(httpx.MockTransport(refuse)))
    with pytest.raises(ImmichError, match="nicht erreichbar"):
        await svc.test(URL, KEY)


async def test_connect_and_sync(db: Database, anna, fake: FakeImmich, service) -> None:
    fake.page_size = 2  # paging
    a = fake.add(ts("2024-06-01T08:05:00"), 47.5, 11.0)
    b = fake.add(ts("2024-06-01T08:30:00"), None, None)
    c = fake.add(ts("2023-01-01T12:00:00"), 48.1, 11.5)
    hidden = fake.add(ts("2024-06-01T08:05:01"), 47.5, 11.0, visibility="hidden")

    account = await service.connect(anna.id, URL + "/api/", KEY)
    assert account == "Anna (anna@example.org)"
    with db.connect() as conn:
        stored = conn.execute("SELECT ciphertext FROM credentials").fetchone()[0]
    assert KEY not in stored and secrets.load(db, anna.id, "immich") == KEY
    assert service.status(anna.id).url == URL

    await service.sync(anna.id)
    status = service.status(anna.id)
    assert status.state == "idle", status.message
    assert (status.photos, status.located) == (3, 2)
    assert set(index(db, anna.id)) == {a.id, b.id, c.id}
    assert "updatedAfter" not in fake.searches[0] and len(fake.searches) == 2  # 2 pages
    rev = service.revision(anna.id)

    # incremental: only changes since the last one; trashed and hidden ones leave the index
    fake.searches.clear()
    new = fake.add(ts("2024-06-01T08:40:00"), 47.51, 11.01)
    fake.touch(a, lat=47.6)
    fake.touch(c, trashed=True)
    await service.sync(anna.id)
    assert fake.searches and all("updatedAfter" in s for s in fake.searches)
    assert set(index(db, anna.id)) == {a.id, b.id, new.id}
    assert index(db, anna.id)[a.id][1] == 47.6
    assert service.revision(anna.id) > rev

    # nothing new: the layer revision stays
    rev = service.revision(anna.id)
    await service.sync(anna.id)
    assert service.revision(anna.id) == rev

    # permanently deleted in Immich: only a full sync notices
    del fake.assets[b.id]
    await service.sync(anna.id)
    assert b.id in index(db, anna.id)
    await service.sync(anna.id, full=True)
    assert set(index(db, anna.id)) == {a.id, new.id}
    assert hidden.id not in index(db, anna.id)

    # a revoked key shows up as an auth error; disconnect forgets key and index
    fake.key = "rotated"
    await service.sync(anna.id)
    assert service.status(anna.id).state == "auth_error"
    service.disconnect(anna.id)
    assert not service.status(anna.id).connected and index(db, anna.id) == {}
    assert secrets.load(db, anna.id, "immich") is None


async def test_link_url_for_the_browser(db: Database, anna, fake: FakeImmich) -> None:
    """The server talks to the (LAN) url; links in the browser use the public address."""
    from dataclasses import replace

    from app.config import get_settings

    def make(**env: str | None) -> ImmichService:
        svc = ImmichService(db, replace(get_settings(), **env), ImmichClient(fake.transport()))
        svc.request_sync = lambda *_a, **_k: None  # type: ignore[method-assign]
        return svc

    plain = make(immich_url=None, immich_public_url=None)
    await plain.connect(anna.id, URL, KEY)
    assert plain.status(anna.id).link_url == URL
    # PATHIFIER_IMMICH_PUBLIC_URL for links; the server keeps the LAN address
    other = make(immich_url="http://elsewhere:2283", immich_public_url="https://fotos.example.org")
    assert other.status(anna.id).link_url == "https://fotos.example.org"
    assert other.credentials(anna.id)[0] == URL
    # the user's own link address wins; empty resets
    assert other.set_public_url(anna.id, " https://mine.example/ ") == "https://mine.example"
    assert other.status(anna.id).link_url == "https://mine.example"
    with pytest.raises(ImmichError):
        other.set_public_url(anna.id, "mine.example")
    assert other.set_public_url(anna.id, "") is None
    assert other.status(anna.id).link_url == "https://fotos.example.org"


async def test_other_server_starts_a_fresh_index(db: Database, anna, fake, service) -> None:
    fake.add(ts("2024-06-01T08:05:00"), 47.5, 11.0)
    await service.connect(anna.id, URL, KEY)
    await service.sync(anna.id)
    assert len(index(db, anna.id)) == 1
    await service.connect(anna.id, "http://other:2283", KEY)
    assert index(db, anna.id) == {}


# ------------------------------------------------------------------ tours, layer, proxy


@pytest.fixture
def fake_immich(fake: FakeImmich, monkeypatch: pytest.MonkeyPatch) -> FakeImmich:
    """Must come before ``user``: the app creates the service on first use."""
    monkeypatch.setattr(immich_sync, "ImmichClient", lambda: ImmichClient(fake.transport()))
    return fake


async def connect_admin(fake: FakeImmich) -> int:
    admin = users.list_users(get_db())[0]
    service = get_immich_service()
    await service.connect(admin.id, URL, KEY)
    await service.sync(admin.id)
    assert service.status(admin.id).state == "idle"
    return admin.id


async def test_tour_photos_layer_and_proxy(
    fake_immich: FakeImmich,
    user: User,
    library: Path,  # noqa: F811
) -> None:
    fake = fake_immich
    # the fixture track runs 2024-06-01 08:00–09:01 UTC
    before = fake.add(ts("2024-06-01T07:55:00"), 47.5, 11.0)  # within the margin
    during = fake.add(ts("2024-06-01T08:30:00"), 47.502, 11.0, name="Gipfel.jpg")
    no_gps = fake.add(ts("2024-06-01T08:40:00"), None, None)
    fake.add(ts("2024-06-01T12:00:00"), 47.5, 11.0)  # after the tour
    fake.add(ts("2023-05-01T08:30:00"), 47.5, 11.0)  # another day

    await logged_in(user)
    await scan()
    admin_id = await connect_admin(fake)

    with get_db().connect() as conn:
        track_id = conn.execute("SELECT id FROM items WHERE name = 'Rundweg & Gipfel'").fetchone()[
            0
        ]
        item = repo.get_item(conn, track_id)
        photos = photos_for_item(conn, admin_id, item)
    assert [p.asset_id for p in photos] == [before.id, during.id, no_gps.id]

    r = await user.http_client.get("/api/immich/photos", headers={"Accept-Encoding": "br"})
    assert r.status_code == 200 and r.headers["content-encoding"] == "br"
    layer = r.json()["photos"]
    assert {(row[3]) for row in layer} == {track_id}
    by_id = {p.id: p for p in photos}
    assert {by_id[row[0]].asset_id for row in layer} == {before.id, during.id}  # located only
    again = await user.http_client.get(
        "/api/immich/photos", headers={"If-None-Match": r.headers["etag"]}
    )
    assert again.status_code == 304

    # "Alle Fotos": every located photo, with or without a tour (4 of 5 have a position)
    all_r = await user.http_client.get("/api/immich/photos/all")
    assert all_r.status_code == 200
    rows = all_r.json()["photos"]
    assert len(rows) == 4 and all(len(row) == 4 for row in rows)
    assert [row[3] for row in rows] == sorted(row[3] for row in rows)  # by time taken
    assert int(ts("2023-05-01T08:30:00")) in {row[3] for row in rows}  # no tour that day
    cached = await user.http_client.get(
        "/api/immich/photos/all", headers={"If-None-Match": all_r.headers["etag"]}
    )
    assert cached.status_code == 304

    # clicking a photo without a tour opens the photo viewer with that day's photos
    with get_db().connect() as conn:
        other = conn.execute("SELECT id FROM immich_assets WHERE taken_at = ?",
                             (ts("2023-05-01T08:30:00"),)).fetchone()[0]  # fmt: skip
        day, index = immich_sync.photos_of_day(conn, admin_id, other)
        assert [p.id for p in day] == [other] and index == 0
        assert immich_sync.photos_of_day(conn, admin_id + 999, other) == ([], 0)  # not theirs
    await user.open("/")
    await user.should_see("Bibliothek", retries=30)
    from app.ui.components.map import OverviewMap

    user.find(kind=OverviewMap).trigger("photo", {"id": other})
    await user.should_see(marker="viewer-image", retries=10)

    # thumbnails and previews come through the proxy, the key never reaches the browser
    photo = next(p for p in photos if p.asset_id == during.id)
    thumb = await user.http_client.get(f"/api/immich/thumb/{photo.id}")
    assert thumb.status_code == 200 and thumb.headers["content-type"] == "image/png"
    assert "max-age" in thumb.headers["cache-control"] and KEY not in str(thumb.headers)
    preview = await user.http_client.get(f"/api/immich/preview/{photo.id}")
    assert len(preview.content) > len(thumb.content)
    # map markers: a tiny square WebP, made once and then served from the server's cache
    mini = await user.http_client.get(f"/api/immich/mini/{photo.id}")
    assert mini.status_code == 200 and mini.headers["content-type"] == "image/webp"
    assert len(mini.content) < len(thumb.content) and "max-age" in mini.headers["cache-control"]
    from PIL import Image

    from app.api.immich import MINI_PX, mini_path

    with Image.open(io.BytesIO(mini.content)) as img:
        assert img.size == (MINI_PX, MINI_PX)
    cached = mini_path(admin_id, photo.id)
    assert cached.read_bytes() == mini.content
    original = await user.http_client.get(f"/api/immich/original/{photo.id}")
    assert original.status_code == 200
    assert original.headers["content-disposition"] == "attachment; filename*=UTF-8''Gipfel.jpg"

    # deleted in Immich meanwhile -> 404; unknown ids -> 404
    del fake.assets[during.id]
    assert (await user.http_client.get(f"/api/immich/thumb/{photo.id}")).status_code == 404
    assert (await user.http_client.get("/api/immich/thumb/999999")).status_code == 404
    assert (await user.http_client.get("/api/immich/mini/999999")).status_code == 404


async def test_smart_search_finds_tours(
    fake_immich: FakeImmich,
    user: User,
    library: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Immich's content search (CLIP) -> the tours during which matching photos were taken."""
    from app.api import immich as immich_api

    fake = fake_immich
    # the fixture track runs 2024-06-01 08:00–09:01 UTC
    snow = fake.add(ts("2024-06-01T08:30:00"), 47.502, 11.0, tags=("schnee", "gipfel"))
    fake.add(ts("2024-06-01T08:40:00"), 47.503, 11.0, tags=("wiese",))  # same tour, no snow
    fake.add(ts("2023-01-05T10:00:00"), 47.5, 11.0, tags=("schnee",))  # snow, but no tour
    # at tour time, but 100 km away (e.g. someone else's shared tour at that time): not this tour
    fake.add(ts("2024-06-01T08:35:00"), 48.4, 12.1, tags=("schnee",))
    # wine without GPS (camera): placed on the track at the time it was taken
    wine = fake.add(ts("2024-06-01T08:20:00"), None, None, tags=("wein",))
    await logged_in(user)
    r = await user.http_client.get("/api/immich/search", params={"q": "Schnee"})
    assert r.status_code == 404  # not connected yet
    await scan()
    await connect_admin(fake)
    with get_db().connect() as conn:
        track_id = conn.execute("SELECT id FROM items WHERE name = 'Rundweg & Gipfel'").fetchone()[
            0
        ]
        snow_local = conn.execute(
            "SELECT id FROM immich_assets WHERE asset_id = ?", (snow.id,)
        ).fetchone()[0]

    # CLIP ranks everything: a page holds the best SEARCH_SIZE photos
    monkeypatch.setattr(immich_api, "SEARCH_SIZE", 2)
    r = await user.http_client.get("/api/immich/search", params={"q": "Schnee"})
    assert r.status_code == 200
    data = r.json()
    assert data["tours"] == [track_id] and data["total"] == 2 and data["more"] is True
    # best first (the fake ranks newer first): the far one has no tour, but is on the map
    [far, near] = data["photos"]
    assert far[2] == 48.4 and far[4] == []
    [photo_id, _lon, lat, _taken, tours] = near
    assert photo_id == snow_local and tours == [track_id] and lat == 47.502
    assert fake.searches[-1] == {"smart": {"query": "Schnee", "page": 1, "size": 2,
                                           "withExif": False}}  # fmt: skip
    assert KEY not in r.text and snow.id not in r.text  # no Immich ids or key in the browser
    # the next page: the snow without a tour (a photo on the map all the same)
    r = await user.http_client.get("/api/immich/search", params={"q": "Schnee", "page": 2})
    data = r.json()
    assert data["photos"][0][3] == ts("2023-01-05T10:00:00") and data["photos"][0][4] == []
    assert fake.searches[-1]["smart"]["page"] == 2

    # without GPS: on the track at its time (the fixture runs from 47.50 up to the summit) -
    # first "pending" (reading the track takes a while), placed by a second request ...
    r = await user.http_client.get("/api/immich/search", params={"q": "Wein", "size": 1})
    data = r.json()
    [[wine_local, lon, lat, _, tours]] = data["photos"]
    assert tours == [track_id] and lon is None and data["pending"] == [wine_local]
    assert wine.id not in r.text
    r = await user.http_client.get("/api/immich/search/place", params={"ids": str(wine_local)})
    [[pid, lon, lat]] = r.json()["placed"]
    assert pid == wine_local and lon is not None and 47.49 < lat < 47.52
    # ... and right away next time (the track's times are cached)
    r = await user.http_client.get("/api/immich/search", params={"q": "Wein", "size": 1})
    data = r.json()
    assert data["pending"] == [] and data["photos"][0][1:3] == [lon, lat]
    # only own photos without GPS are placed
    assert (
        await user.http_client.get("/api/immich/search/place", params={"ids": str(snow_local)})
    ).json() == {"placed": []}
    assert (
        await user.http_client.get("/api/immich/search/place", params={"ids": "x"})
    ).status_code == 400

    # the best hit only; too short a query; Immich without machine learning
    monkeypatch.setattr(immich_api, "SEARCH_SIZE", 1)
    r = await user.http_client.get("/api/immich/search", params={"q": "Wiese"})
    assert r.json()["tours"] == [track_id]
    assert (await user.http_client.get("/api/immich/search", params={"q": "x"})).json() == {
        "tours": [],
        "photos": [],
        "pending": [],
        "total": 0,
        "unlocated": 0,
        "more": False,
    }
    fake.smart_disabled = True
    r = await user.http_client.get("/api/immich/search", params={"q": "Schnee"})
    assert r.status_code == 502 and "Machine Learning" in r.json()["detail"]


async def test_proxy_only_serves_own_photos(
    fake_immich: FakeImmich,
    user: User,
    library: Path,  # noqa: F811
) -> None:
    fake_immich.add(ts("2024-06-01T08:30:00"), 47.5, 11.0)
    await logged_in(user)
    await scan()
    await connect_admin(fake_immich)
    with get_db().connect() as conn:
        photo_id = conn.execute("SELECT id FROM immich_assets").fetchone()[0]
    assert (await user.http_client.get(f"/api/immich/thumb/{photo_id}")).status_code == 200

    # bob must not reach admin's photo through the proxy, even with his own Immich
    bob = users.create_user(get_db(), "bob", "bob-password-1")
    with pytest.raises(HTTPException) as e:
        _asset(bob.id, photo_id)
    assert e.value.status_code == 404
    await get_immich_service().connect(bob.id, URL, KEY)
    with pytest.raises(HTTPException) as e:
        _asset(bob.id, photo_id)
    assert e.value.status_code == 404
    # nor see admin's tour photos (his layer matches only his own index)
    assert json.loads(photo_layer(bob.id)[1] or b"{}")["photos"] == []


async def test_video_streams_with_ranges(
    fake_immich: FakeImmich,
    user: User,
    library: Path,  # noqa: F811
) -> None:
    from tests.immich_fake import VIDEO

    clip = fake_immich.add(ts("2024-06-01T08:30:00"), 47.5, 11.0, type="VIDEO")
    fake_immich.add(ts("2024-06-01T08:31:00"), 47.5, 11.0)  # a photo: no video route
    await logged_in(user)
    await scan()
    await connect_admin(fake_immich)
    with get_db().connect() as conn:
        ids = dict(conn.execute("SELECT kind, id FROM immich_assets").fetchall())
    r = await user.http_client.get(f"/api/immich/video/{ids['video']}")
    assert r.status_code == 200 and r.content == VIDEO and r.headers["content-type"] == "video/mp4"
    assert r.headers["accept-ranges"] == "bytes" and clip.id not in r.text
    # seeking: the browser asks for a range, Immich answers 206 and we pass it on
    r = await user.http_client.get(f"/api/immich/video/{ids['video']}",
                                   headers={"Range": "bytes=100-199"})  # fmt: skip
    assert r.status_code == 206 and r.content == VIDEO[100:200]
    assert r.headers["content-range"] == f"bytes 100-199/{len(VIDEO)}"
    assert fake_immich.ranges == [(100, 199)]
    assert (await user.http_client.get(f"/api/immich/video/{ids['image']}")).status_code == 404
    assert (await user.http_client.get("/api/immich/video/999999")).status_code == 404
