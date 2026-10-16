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


async def test_dropping_a_left_page_disarms_niceguis_own_deletion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """NiceGUI's deletion task (armed at the disconnect) must not delete the page a second
    time when the reconnect window ends - that was a KeyError in the log."""
    import asyncio

    class Page:
        has_socket_connection = False

        def __init__(self) -> None:
            self.deleted = 0
            self._delete_tasks = {"doc": asyncio.create_task(asyncio.sleep(3600))}

        def delete(self) -> None:
            self.deleted += 1

    page = Page()
    pending = page._delete_tasks["doc"]
    monkeypatch.setattr(lifecycle, "GONE_GRACE_S", 0)
    monkeypatch.setitem(Client.instances, "left", page)
    await lifecycle._drop_later("left")
    await asyncio.sleep(0)
    assert page.deleted == 1 and pending.cancelled() and page._delete_tasks == {}


def test_connection_churn_is_no_error() -> None:
    import logging

    churn = lifecycle._ConnectionChurn()

    def level(msg: str, lvl: int = logging.ERROR) -> str:
        record = logging.LogRecord("engineio.server", lvl, __file__, 1, msg, None, None)
        assert churn.filter(record)
        return record.levelname

    tail = " (further occurrences of this error will be logged with level INFO)"
    assert level("Invalid websocket upgrade" + tail) == "INFO"
    assert level("Invalid transport for session abc" + tail) == "INFO"
    assert level("'Session is disconnected' abc" + tail) == "INFO"
    assert level("http://evil is not an accepted origin.") == "ERROR"  # stays visible


async def test_drawer_asks_patiently(user: User) -> None:
    await login(user)
    await user.should_see("Bibliothek", retries=30)
    page = next(c for c in Client.instances.values() if lifecycle._owners.get(c.id))
    names = [getattr(h, "__name__", "") for h in page.connect_handlers]
    assert "_request_value" not in names and "ask" in names
