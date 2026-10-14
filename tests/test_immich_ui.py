from pathlib import Path

from nicegui import ElementFilter, ui
from nicegui.testing import User

from app.auth import users
from app.db import get_db
from app.integrations.immich_sync import get_immich_service
from app.ui.components.map import DetailView, OverviewMap
from tests.immich_fake import KEY, FakeImmich
from tests.test_api import library, logged_in, scan  # noqa: F401  (fixture)
from tests.test_immich import URL, fake, fake_immich, ts  # noqa: F401  (fixtures)


async def wait_idle(user_id: int) -> None:
    import asyncio

    service = get_immich_service()
    for _ in range(100):
        s = service.status(user_id)
        if s.connected and s.state == "idle" and s.last_sync_at:
            return
        await asyncio.sleep(0.05)
    raise AssertionError(service.status(user_id))


async def test_connect_on_account_page(fake_immich: FakeImmich, user: User) -> None:  # noqa: F811
    fake_immich.add(ts("2024-06-01T08:30:00"), 47.5, 11.0)
    fake_immich.add(ts("2024-06-01T08:40:00"), None, None)
    await logged_in(user)
    await user.open("/account")
    await user.should_see("Immich")
    user.find("immich-url").type("immich.local")
    user.find("immich-key").type(KEY)
    user.find("immich-test").click()
    await user.should_see("Bitte die Adresse mit http:// oder https:// angeben.")

    user.find("immich-url").clear().type(URL)
    user.find("immich-key").clear().type("falsch")
    user.find("immich-connect").click()
    await user.should_see("Immich hat den API-Schlüssel abgelehnt", retries=20)

    user.find("immich-key").clear().type(KEY)
    user.find("immich-test").click()
    await user.should_see("✓ Verbindung klappt: Anna (anna@example.org)")
    user.find("immich-connect").click()
    await user.should_see("Verbunden als Anna (anna@example.org)")
    await wait_idle(users.list_users(get_db())[0].id)
    await user.should_see("2 Fotos und Videos, davon 1 mit Ort", retries=40)

    # links in the browser may use another (public) address than the server
    user.find("immich-link-edit").click()
    user.find("immich-link-url-input").type("fotos.example.org")
    user.find("immich-link-save").click()
    await user.should_see("Bitte die Adresse mit http:// oder https:// angeben.")
    user.find("immich-link-url-input").clear().type("https://fotos.example.org/")
    user.find("immich-link-save").click()
    await user.should_see("Links öffnen https://fotos.example.org", retries=20)

    user.find("immich-disconnect").click()
    user.find("immich-disconnect-ok").click()
    await user.should_see("immich-connect")


async def test_detail_gallery_and_viewer(
    fake_immich: FakeImmich,  # noqa: F811
    user: User,
    library: Path,  # noqa: F811
) -> None:
    fake_immich.add(ts("2024-06-01T08:10:00"), 47.501, 11.0, name="Aufstieg.jpg")
    fake_immich.add(ts("2024-06-01T08:50:00"), None, None, name="Gipfel.jpg", type="VIDEO")
    await logged_in(user)
    await scan()
    admin_id = users.list_users(get_db())[0].id
    await get_immich_service().connect(admin_id, URL, KEY)
    await wait_idle(admin_id)

    await user.open("/")  # the map offers the photo layer once Immich is connected
    with user:
        [overview] = list(ElementFilter(kind=OverviewMap))
    assert overview.props["photosUrl"] == "/api/immich/photos"

    with get_db().connect() as conn:
        track = conn.execute("SELECT id FROM items WHERE name = 'Rundweg & Gipfel'").fetchone()[0]
    user.find(kind=OverviewMap).trigger("open", {"id": track})
    await user.should_see("detail-photos")
    with user:
        thumbs = [e.props["src"] for e in ElementFilter(kind=ui.element, marker="detail-photo")]
        [detail] = list(ElementFilter(kind=DetailView))
    assert len(thumbs) == 2 and all(t.startswith("/api/immich/thumb/") for t in thumbs)
    assert len(detail.props["photos"]) == 1  # only the located one becomes a map marker

    # a marker click opens the viewer at that photo; arrows step through the tour
    detail_marker = detail.props["photos"][0]["id"]
    user.find(kind=DetailView).trigger("photo", {"id": detail_marker})
    await user.should_see("1 / 2")
    await user.should_see("Aufstieg.jpg", retries=5)
    with user:
        [image] = list(ElementFilter(kind=ui.image, marker="viewer-image"))
    assert image.source == f"/api/immich/preview/{detail_marker}"
    user.find("viewer-next").click()
    await user.should_see("2 / 2")
    # a video plays in the viewer (streamed, nothing preloaded); the strip jumps back
    with user:
        [video] = list(ElementFilter(kind=ui.video, marker="viewer-video"))
        [strip] = list(ElementFilter(marker="viewer-strip"))
    assert video.visible and not image.visible
    assert video.source.startswith("/api/immich/video/") and video.props["preload"] == "none"
    assert len(strip.default_slot.children) == 2
    user.find("viewer-thumb-0").click()
    await user.should_see("1 / 2")
    assert image.visible and not video.visible
