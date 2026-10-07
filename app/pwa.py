"""Installable web app (PWA): manifest, service worker, icons and the head tags for every page.

The service worker only exists so browsers offer "Install app" (Chrome on Android needs one with
a fetch handler for a real WebAPK instead of a shortcut). It passes every request through to
the network: map data, tiles and the UI must never come from a stale cache.
"""

import json

from fastapi import FastAPI
from fastapi.responses import Response
from nicegui import ui

from app.ui.theme import ACCENT, BACKGROUND

MANIFEST = {
    "name": "Pathifier",
    "short_name": "Pathifier",
    "description": "All your tracks, one map",
    "lang": "de",
    "start_url": "/",
    "scope": "/",
    "display": "standalone",
    "background_color": BACKGROUND,
    "theme_color": ACCENT,
    "icons": [
        {"src": "/static/pwa/icon-192.png", "sizes": "192x192", "type": "image/png"},
        {"src": "/static/pwa/icon-512.png", "sizes": "512x512", "type": "image/png"},
        {"src": "/static/pwa/icon-maskable-512.png", "sizes": "512x512", "type": "image/png",
         "purpose": "maskable"},
    ],
}  # fmt: skip

SERVICE_WORKER = """\
// Pathifier: no offline cache on purpose - every request goes to the network.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (event) => {
  if (event.request.method !== "GET" || !event.request.url.startsWith(self.location.origin)) return;
  event.respondWith(fetch(event.request).catch(() =>
    new Response("Pathifier ist gerade nicht erreichbar.", { status: 503,
      headers: { "Content-Type": "text/plain; charset=utf-8" } })));
});
"""

HEAD = (
    f'<meta name="theme-color" content="{ACCENT}">'
    '<meta name="mobile-web-app-capable" content="yes">'
    '<meta name="apple-mobile-web-app-capable" content="yes">'
    '<meta name="apple-mobile-web-app-title" content="Pathifier">'
    '<meta name="apple-mobile-web-app-status-bar-style" content="default">'
    '<link rel="icon" type="image/png" sizes="192x192" href="/static/pwa/icon-192.png">'
    '<link rel="apple-touch-icon" href="/static/pwa/apple-touch-icon.png">'
    # behind Authelia the manifest request needs the session cookie
    '<link rel="manifest" href="/manifest.json" crossorigin="use-credentials">'
    "<script>if ('serviceWorker' in navigator) window.addEventListener('load', () =>"
    " navigator.serviceWorker.register('/sw.js').catch(() => {}));</script>"
)


def register(app: FastAPI) -> None:
    @app.get("/manifest.json", include_in_schema=False)
    async def manifest() -> Response:
        return Response(json.dumps(MANIFEST), media_type="application/manifest+json",
                        headers={"Cache-Control": "no-cache"})  # fmt: skip

    # served from the root: a worker under /static/ could only control /static/*
    @app.get("/sw.js", include_in_schema=False)
    async def service_worker() -> Response:
        headers = {"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"}
        return Response(SERVICE_WORKER, media_type="application/javascript", headers=headers)

    ui.add_head_html(HEAD, shared=True)
