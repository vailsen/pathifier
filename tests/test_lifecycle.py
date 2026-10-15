"""Pages coming back from the background: the resume script is on every page; a page that is
really left can be dropped by its own user only."""

import pytest
from nicegui import Client
from nicegui.testing import User

from app import lifecycle
from app.auth import users
from app.db import get_db
from tests.test_ui import login


async def test_left_page_is_dropped_for_its_own_user_only(
    user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    dropped: list[str] = []

    async def record(client_id: str) -> None:
        dropped.append(client_id)

    monkeypatch.setattr(lifecycle, "_drop_later", record)
    await login(user)
    await user.should_see("Bibliothek", retries=30)
    await user.open("/account")
    await user.should_see("Konto")
    page = next(c for c in Client.instances.values() if lifecycle._owners.get(c.id))
    admin_id = lifecycle._owners[page.id]
    assert admin_id == users.list_users(get_db())[0].id

    # an unknown id or someone else's page: nothing happens
    r = await user.http_client.post("/api/client-gone", content=b"no-such-client")
    assert r.status_code == 204 and dropped == []
    lifecycle._owners["foreign"] = admin_id + 1000
    await user.http_client.post("/api/client-gone", content=b"foreign")
    assert dropped == []
    # its own page: dropped (after a grace period, if it did not reconnect meanwhile)
    await user.http_client.post("/api/client-gone", content=page.id.encode())
    for _ in range(20):
        if dropped:
            break
        import asyncio

        await asyncio.sleep(0.01)
    assert dropped == [page.id]


def test_resume_script_knows_the_window() -> None:
    from app.config import get_settings

    settings = get_settings()
    assert settings.reconnect_timeout_s == 6 * 3600
    js = lifecycle.RESUME_JS % {"window": settings.reconnect_timeout_s, "brief": 15}
    assert "WINDOW_S = 21600" in js and "sendBeacon" in js
