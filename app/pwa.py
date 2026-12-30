"""Installable web app (PWA): manifest, service worker, icons and the head tags for every page.

The service worker only exists so browsers offer "Install app" (Chrome on Android needs one with
a fetch handler for a real WebAPK instead of a shortcut). It passes every request through to
the network: map data, tiles and the UI must never come from a stale cache.
"""

import json

from fastapi import FastAPI
from fastapi.responses import Response
from nicegui import ui

from app.i18n import current, tr
from app.ui.theme import ACCENT, BACKGROUND

MANIFEST = {
    "name": "Pathifier",
    "short_name": "Pathifier",
    "description": "All your tracks, one map",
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
    new Response("__OFFLINE__", { status: 503,
      headers: { "Content-Type": "text/plain; charset=utf-8" } })));
});
"""

# The phone's back button/gesture behaves like in an app: it first closes what is open (a dialog,
# the navigation drawer, then whatever the page offers via the cancelable window event
# "pf-back", e.g. the map's filter sheet or search), and where it would leave Pathifier it asks
# for a second press ("Zum Beenden erneut zurück", 2 s) instead of closing right away. Done
# with one extra history entry (the guard), pushed again after each handled press. Touch
# devices only (desktop browsers have their own back button habits).
# Events from slot templates (tree headers, table cells): NiceGUI 4 renders each template as
# its own component, so `$parent.$emit` no longer reaches the element. `pfEmit` emits on the
# NiceGUI element that holds the slot (nearest DOM ancestor with an `ng-<id>`). Templates see no
# window globals: call it as `e.view.pfEmit(e, name, args)`.
EMIT_JS = """
window.pfEmit = (e, name, args) => {
  const host = e.target.closest('[id^="ng-"]');
  if (host) getElement(parseHtmlId(host.id))?.$emit(name, args);
};
"""

BACK_JS = """
(() => {
  if (!window.matchMedia("(pointer: coarse)").matches || !history.pushState) return;
  const KEY = "pfBack", WINDOW_MS = 2000;
  let armed = null;
  const guard = () => {
    if (!history.state?.[KEY]) history.pushState({ ...(history.state || {}), [KEY]: 1 }, "");
  };
  const closeOne = () => {
    const dialogs = document.querySelectorAll(".q-dialog .q-dialog__backdrop");
    if (dialogs.length) {
      // Quasar >= 2.35 closes on mousedown on the backdrop, older ones on click
      const b = dialogs[dialogs.length - 1];
      for (const t of ["mousedown", "mouseup", "click"]) {
        b.dispatchEvent(new MouseEvent(t, { bubbles: true }));
      }
      return true;
    }
    const close = document.querySelector(".q-drawer--mobile .pf-drawer-close");
    const drawer = close?.closest(".q-drawer");
    if (drawer && drawer.getBoundingClientRect().right > 1) { close.click(); return true; }
    return !window.dispatchEvent(new Event("pf-back", { cancelable: true }));
  };
  const toast = () => {
    const el = document.createElement("div");
    el.className = "pf-back-toast";
    el.textContent = document.documentElement.lang.startsWith("de")
      ? "Zum Beenden erneut zurück" : "Back again to exit";
    document.body.appendChild(el);
    setTimeout(() => el.remove(), WINDOW_MS);
  };
  window.addEventListener("popstate", () => {
    if (history.state?.[KEY]) return; // forward onto the guard again
    if (closeOne()) { guard(); return; }
    if (window.navigation?.canGoBack) { history.back(); return; } // an earlier Pathifier page
    if (armed) return; // the second press: leave (this entry was the first)
    toast();
    armed = setTimeout(() => { armed = null; guard(); }, WINDOW_MS);
  });
  // after the first touch/key only: Chrome's back button skips entries a page added before
  // the user ever interacted with it
  const first = () => {
    window.removeEventListener("pointerup", first, true);
    window.removeEventListener("keydown", first, true);
    guard();
  };
  window.addEventListener("pointerup", first, true);
  window.addEventListener("keydown", first, true);
})();
"""

# Map <-> planner: the leaving page stored camera + snapshot (pathifier_map.js handOver). The
# snapshot shows from the very first paint of the next page, where the map will be (before Vue
# and MapLibre are up); the map component removes it once its own copy is in place.
EARLY_HANDOFF_JS = """
(() => {
  try {
    if (!["/", "/plan"].includes(location.pathname)) return;
    const h = JSON.parse(sessionStorage.getItem("pf-map-handoff") || "null");
    if (!h || !h.img || !h.rect || Date.now() - h.t > 15000) return;
    const r = h.rect;
    const st = document.createElement("style");
    st.id = "pf-early-handoff";
    st.textContent = `html::after{content:'';position:fixed;left:${r.x}px;top:${r.y}px;`
      + `width:${r.w}px;height:${r.h}px;background:${h.dark ? "#161512" : "#eee"} `
      + `url(${h.img}) center/cover no-repeat;`
      + "z-index:5;pointer-events:none}";
    document.head.appendChild(st);
    setTimeout(() => st.remove(), 8000); // never stays
    // the header too (the page's own comes with Vue, a moment later): no white flash
    if (h.header) {
      const hd = document.createElement("div");
      hd.id = "pf-early-header";
      hd.style.cssText = "position:fixed;left:0;top:0;right:0;z-index:2100;pointer-events:none";
      // outside <body>: dark mode's tokens come from the scope class (theme.py), Quasar's
      // dark rules from "body--dark" on the wrapper
      if (h.dark) hd.className = "body--dark pf-dark-scope";
      hd.innerHTML = h.header;
      document.documentElement.appendChild(hd);
      const until = Date.now() + 8000;
      const check = () => {
        if (document.body?.querySelector(".q-header") || Date.now() > until) hd.remove();
        else requestAnimationFrame(check);
      };
      requestAnimationFrame(check);
    }
  } catch (e) { /* only a nicer transition */ }
})();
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
    f"<script>{EMIT_JS}</script>"
    f"<script>{BACK_JS}</script>"
    f"<script>{EARLY_HANDOFF_JS}</script>"
    # pinching buttons/panels must not zoom the page (the maps zoom on their own); NiceGUI
    # writes its own viewport tag, so adjust that one
    "<script>document.addEventListener('DOMContentLoaded', () => {"
    " const m = document.querySelector('meta[name=viewport]');"
    " if (m) m.content = 'width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no';"
    " });"
    # Safari's own pinch gesture (the maps use touch events and keep working)
    " document.addEventListener('gesturestart', (e) => e.preventDefault());</script>"
)


def register(app: FastAPI) -> None:
    @app.get("/manifest.json", include_in_schema=False)
    async def manifest() -> Response:
        body = json.dumps({**MANIFEST, "lang": current()})
        return Response(body, media_type="application/manifest+json",
                        headers={"Cache-Control": "no-cache"})  # fmt: skip

    # served from the root: a worker under /static/ could only control /static/*
    @app.get("/sw.js", include_in_schema=False)
    async def service_worker() -> Response:
        headers = {"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"}
        return Response(
            SERVICE_WORKER.replace("__OFFLINE__", tr("Pathifier ist gerade nicht erreichbar.")),
            media_type="application/javascript",
            headers=headers,
        )

    ui.add_head_html(HEAD, shared=True)
