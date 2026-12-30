// Places to stop for a bite ("Einkehr", OSM via /api/route/stops): rows
// [lon, lat, name, kind, opening hours, website]. Shared by the overview map (layer "Einkehr")
// and the planner (suggestions with stops). OSM text only ever as text, links only http(s).
import * as maplibregl from "/static/vendor/maplibre/maplibre-gl.mjs";
import { hoursText } from "/static/js/pathifier_hours.js";
import { tr } from "/static/js/pathifier_i18n.js";

export const STOP_KINDS = {
  inn: [tr("Gasthaus"), "restaurant"], besen: [tr("Besen"), "wine_bar"], hut: [tr("Hütte"), "cottage"],
  beergarden: [tr("Biergarten"), "sports_bar"], cafe: ["Café", "local_cafe"], pub: [tr("Kneipe"), "local_bar"],
};
export const STOP_COLOR = "#B45309"; // amber: not a type colour, readable on light and dark maps
export const MIN_ZOOM = 11.5; // the map layer loads places only this close (Overpass load)
const MAX_SPAN = 0.75; // degrees, below the server's limit

export const kindOf = (p) => STOP_KINDS[p[3]] || STOP_KINDS.inn;

// one of the user's words in the place's own name (not the provider's category), any case
export function isPreferred(p, words) {
  const text = (p?.[2] || "").toLowerCase();
  return !!text && (words || []).some((w) => w && text.includes(String(w).toLowerCase()));
}

// Google Maps: a search for the name right there (finds the place's card with reviews/hours)
export function googleUrl(p) {
  const at = `${p[1].toFixed(6)},${p[0].toFixed(6)}`;
  if (!p[2]) return `https://www.google.com/maps/search/?api=1&query=${at}`;
  return `https://www.google.com/maps/search/${encodeURIComponent(p[2])}/@${at},18z`;
}

const safeLink = (url) => (typeof url === "string" && /^https?:\/\/[^\s/]+/i.test(url) ? url : null);

// the popup's content: name, kind, opening hours, links
export function popupContent(p, pref = false) {
  const [label, icon] = kindOf(p);
  const el = document.createElement("div");
  el.className = "pf-stop-pop";
  const head = el.appendChild(document.createElement("div"));
  head.className = "pf-stop-pop-head";
  const ic = head.appendChild(document.createElement("i"));
  ic.className = "material-icons";
  ic.textContent = icon;
  head.appendChild(document.createElement("b")).textContent = p[2] || label;
  if (pref) {
    const star = head.appendChild(document.createElement("i"));
    star.className = "material-icons pf-stop-pop-pref";
    star.textContent = "star";
    star.title = tr("Bevorzugt (Begriff aus deinen Einstellungen)");
  }
  el.appendChild(document.createElement("div")).textContent = label;
  if (p[4]) {
    const h = el.appendChild(document.createElement("div"));
    h.className = "pf-muted pf-stop-pop-hours";
    h.textContent = hoursText(p[4]);
  }
  const links = el.appendChild(document.createElement("div"));
  links.className = "pf-stop-pop-links";
  const link = (href, text, cls, icon) => {
    const a = links.appendChild(document.createElement("a"));
    a.href = href;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    a.className = `pf-menu-item ${cls}`;
    const i = a.appendChild(document.createElement("i"));
    i.className = "material-icons";
    i.textContent = icon;
    a.appendChild(document.createTextNode(text));
  };
  const web = safeLink(p[5]);
  if (web) link(web, "Website", "pf-stop-web", "language");
  link(googleUrl(p), "Google Maps", "pf-stop-google", "map");
  return el;
}

export function showPopup(map, p, old, pref = false) {
  old?.remove();
  return new maplibregl.Popup({ closeButton: true, maxWidth: "260px", offset: 10 })
    .setLngLat([p[0], p[1]]).setDOMContent(popupContent(p, pref)).addTo(map);
}

export async function fetchStops(bbox) {
  const res = await fetch(`/api/route/stops?bbox=${bbox.map((v) => v.toFixed(4)).join(",")}`, { credentials: "same-origin" });
  let data = null;
  try { data = await res.json(); } catch (e) { /* no JSON */ }
  if (!res.ok) throw new Error(data?.detail || `HTTP ${res.status}`);
  return data.stops;
}

// The map layer "Einkehr": places in view, loaded once the map is close enough and kept for the
// page's life (the server caches per tile, the browser per loaded area).
export class StopsLayer {
  constructor(map, { before, preferred } = {}) {
    this.map = map;
    this.preferred = preferred || (() => false); // preferred places: filled and larger
    this.on = false;
    this.places = new Map(); // "lon,lat,name" -> row
    this.boxes = []; // loaded areas [w, s, e, n]
    this.popup = null;
    map.addSource("stops", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
    map.addLayer({
      id: "stops-dots", type: "circle", source: "stops", minzoom: 11, layout: { visibility: "none", "circle-sort-key": ["case", ["get", "pref"], 1, 0] },
      paint: {
        "circle-radius": ["interpolate", ["linear"], ["zoom"], 11, ["case", ["get", "pref"], 4.5, 3], 15, ["case", ["get", "pref"], 8, 6]],
        "circle-color": ["case", ["get", "pref"], STOP_COLOR, "#ffffff"],
        "circle-stroke-color": ["case", ["get", "pref"], "#ffffff", STOP_COLOR],
        "circle-stroke-width": ["interpolate", ["linear"], ["zoom"], 11, 1.5, 15, 2.5],
      },
    }, before && map.getLayer(before) ? before : undefined);
    map.on("click", "stops-dots", (e) => {
      const f = e.features?.[0];
      if (!f || e.defaultPrevented) return;
      e.preventDefault();
      const p = this.places.get(f.properties.key);
      if (p) this.popup = showPopup(map, p, this.popup, this.preferred(p));
    });
    map.on("mouseenter", "stops-dots", () => { map.getCanvas().style.cursor = "pointer"; });
    map.on("mouseleave", "stops-dots", () => { map.getCanvas().style.cursor = ""; });
    this.onMove = () => {
      clearTimeout(this.timer);
      this.timer = setTimeout(() => this.update(), 400);
    };
    map.on("moveend", this.onMove);
  }

  set(on, note) {
    this.on = on;
    this.note = note;
    if (this.map.getLayer("stops-dots")) this.map.setLayoutProperty("stops-dots", "visibility", on ? "visible" : "none");
    if (!on) this.popup?.remove();
    this.update();
  }

  async update() {
    if (!this.on) return;
    if (this.busy) { this.again = true; return; } // moved meanwhile: once more afterwards
    if (this.map.getZoom() < MIN_ZOOM) {
      if (!this.places.size) this.note?.(tr("Einkehr: näher heranzoomen"));
      return;
    }
    const b = this.map.getBounds();
    const c = b.getCenter();
    const half = (span) => Math.min(MAX_SPAN, span * 1.3) / 2; // a margin around the view
    const hw = half(b.getEast() - b.getWest()), hh = half(b.getNorth() - b.getSouth());
    const box = [c.lng - hw, c.lat - hh, c.lng + hw, c.lat + hh];
    const view = [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()];
    if (this.boxes.some((k) => k[0] <= view[0] && k[1] <= view[1] && k[2] >= view[2] && k[3] >= view[3])) return;
    this.busy = true;
    const slow = setTimeout(() => this.note?.(tr("Einkehr wird geladen …"), 30000), 600);
    try {
      for (const p of await fetchStops(box)) this.places.set(`${p[0]},${p[1]},${p[2]}`, Object.freeze(p));
      this.boxes.push(box);
      this.draw();
      this.note?.("");
    } catch (e) {
      this.note?.(tr`Einkehr: ${e.message}`);
    } finally {
      clearTimeout(slow);
      this.busy = false;
      if (this.again) { this.again = false; this.update(); }
    }
  }

  draw() {
    const features = [];
    for (const [key, p] of this.places) {
      features.push({ type: "Feature", properties: { key, pref: this.preferred(p) }, geometry: { type: "Point", coordinates: [p[0], p[1]] } });
    }
    this.map.getSource("stops")?.setData({ type: "FeatureCollection", features });
  }
}
