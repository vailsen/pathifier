"""Pages coming back from the background (phone locked, the installed app switched away).

NiceGUI keeps a page on the server for ``reconnect_timeout`` after its connection dropped; a
page that reconnects within it simply continues, one that comes back later must reload. On a
phone the page is frozen in the background and only notices the dead connection a moment after
it is shown again - meanwhile taps went to a page about to reload. So, on coming back
(``RESUME_JS``, every page):

- away for long (beyond the server's window): reload at once, before anything is tapped;
- away for a while: reconnect right away (the socket may still believe it is connected) and
  lay a thin "Verbinde …" veil over the page until the connection is back, so no tap is lost;
- away briefly: nothing (the connection survives).

The long window costs server memory for pages that are not coming back. So a page that is
really left (``pagehide`` without the back/forward cache) tells the server, and its state is
dropped right away instead of after hours (``/api/client-gone``, only for its own user).

Phones drop and resume connections all the time; engine.io logs the stale requests that
follow (a poll for a session that is gone, an upgrade of a replaced socket) once as ERROR.
They are no server fault, so they go to INFO (``_ConnectionChurn``) and stay off the system
page.
"""

import asyncio
import logging

from fastapi import FastAPI, Request
from fastapi.responses import Response
from nicegui import Client, background_tasks, ui

from app.api.common import require_user
from app.config import Settings

BRIEF_S = 15  # shorter in the background: the socket is still alive
GONE_GRACE_S = 10  # a page announced as gone is dropped if it did not reconnect meanwhile

_owners: dict[str, int] = {}  # client id -> user id, for /api/client-gone

RESUME_JS = """
(() => {
  const WINDOW_S = %(window)d, BRIEF_S = %(brief)d;
  let hiddenAt = null, veil = null, veilTimer = null;
  const ready = () => window.socket && window.socket.connected && window.did_handshake;
  const unveil = () => { clearTimeout(veilTimer); veil?.remove(); veil = null; };
  const showVeil = () => {
    veil = document.createElement("div");
    veil.className = "pf-resume";
    veil.innerHTML = '<span class="pf-resume-pill">'
      + (document.documentElement.lang.startsWith('de') ? 'Verbinde …' : 'Connecting …')
      + '</span>';
    document.body.appendChild(veil);
  };
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") { hiddenAt = Date.now(); return; }
    if (hiddenAt == null || !window.socket) return;
    const away = (Date.now() - hiddenAt) / 1000;
    hiddenAt = null;
    if (away < BRIEF_S) return;
    if (away > WINDOW_S - 30) { location.reload(); return; } // the server let the page go
    // the frozen socket may still look connected: reconnect now instead of in a few seconds
    window.did_handshake = false;
    const query = window.socket.io?.opts?.query; // as NiceGUI does on its own reconnects
    if (query && window.nextMessageId != null) query.next_message_id = window.nextMessageId;
    window.socket.disconnect();
    window.socket.connect();
    veilTimer = setTimeout(showVeil, 250); // no flash when it is quick
    const t0 = Date.now();
    const wait = () => {
      if (ready() || Date.now() - t0 > 10000) return unveil(); // NiceGUI reloads if it must
      setTimeout(wait, 100);
    };
    setTimeout(wait, 100);
  });
  // really leaving (not the back/forward cache): the server may drop the page at once
  window.addEventListener("pagehide", (e) => {
    if (!e.persisted && window.clientId) navigator.sendBeacon("/api/client-gone", window.clientId);
  });
})();
"""

CSS = (
    "<style>.pf-resume{position:fixed;inset:0;z-index:10000;display:flex;align-items:flex-start;"
    "justify-content:center;padding-top:72px;background:rgba(247,245,240,.35)}"
    ".pf-resume-pill{padding:6px 16px;border-radius:999px;background:rgba(33,33,33,.85);"
    "color:#fff;font-size:.9rem}</style>"
)


def track(user_id: int) -> None:
    """Remember whose page this is (for /api/client-gone); call while building a page."""
    client = ui.context.client
    _owners[client.id] = user_id
    client.on_delete(lambda: _owners.pop(client.id, None))


async def _drop_later(client_id: str) -> None:
    await asyncio.sleep(GONE_GRACE_S)
    client = Client.instances.get(client_id)
    if client is not None and not client.has_socket_connection:
        # NiceGUI's own deletion, armed at the disconnect, would delete it a second time when
        # the reconnect window ends (KeyError in Client.delete)
        for task in client._delete_tasks.values():
            task.cancel()
        client._delete_tasks.clear()
        client.delete()


class _ConnectionChurn(logging.Filter):
    """engine.io's "logged once as ERROR" messages about stale client requests -> INFO."""

    MESSAGES = (  # KeyError texts keep their quotes
        "Invalid websocket upgrade",
        "Invalid transport",
        "'Session is disconnected'",
        "'Session not found'",
    )

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno >= logging.ERROR and str(record.msg).startswith(self.MESSAGES):
            record.levelno, record.levelname = logging.INFO, "INFO"
        return True


def quiet_connection_churn() -> None:
    logger = logging.getLogger("engineio.server")
    if not any(isinstance(f, _ConnectionChurn) for f in logger.filters):
        logger.addFilter(_ConnectionChurn())


def register(app: FastAPI, settings: Settings) -> None:
    quiet_connection_churn()
    ui.add_head_html(
        CSS + "<script>" + RESUME_JS % {"window": settings.reconnect_timeout_s, "brief": BRIEF_S}
        + "</script>",
        shared=True,
    )  # fmt: skip

    @app.post("/api/client-gone", include_in_schema=False)
    async def client_gone(request: Request) -> Response:
        user = require_user()
        client_id = (await request.body()).decode(errors="replace").strip()[:64]
        if _owners.get(client_id) == user.id:  # only the user's own pages
            background_tasks.create(_drop_later(client_id), name="drop left page")
        return Response(status_code=204)
