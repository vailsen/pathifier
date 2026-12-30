// Saved segments a shown tour rides from A to B: a light orange band under the track, little
// arrows for the direction. Hover shows the name, a click activates it (``onActivate(id)``);
// on touch devices a tap opens a popup with a button instead (no hover there).
import * as maplibregl from "/static/vendor/maplibre/maplibre-gl.mjs";
import { tr } from "/static/js/pathifier_i18n.js";

const EMPTY = { type: "FeatureCollection", features: [] };
const COLOR = "#E8590C"; // the segment colour of the group map
const LAYER = "track-known", HOVER = "track-known-hover", ARROWS = "track-known-arrows";

function coarse() {
  try { return window.matchMedia("(pointer: coarse)").matches; } catch { return false; }
}

// features: [{id, name, label, coords}]
// ``blocked(point)``: a click there means something else (e.g. a tour line on the group map)
export function setupKnown(map, { before, onActivate, blocked = () => false }) {
  map.addSource(LAYER, { type: "geojson", data: EMPTY });
  const band = (id, opacity, filter) => map.addLayer({ id, type: "line", source: LAYER, ...(filter && { filter }),
    layout: { "line-cap": "round", "line-join": "round" },
    paint: { "line-color": COLOR, "line-opacity": opacity,
             "line-width": ["interpolate", ["linear"], ["zoom"], 8, 10, 15, 22] } },
  map.getLayer(before) ? before : undefined);
  band(LAYER, 0.2);
  band(HOVER, 0.45, ["==", ["get", "id"], -1]);
  // the direction: small chevrons along the band (only with the basemap's glyphs)
  const font = map.getStyle().layers.find((l) => l.type === "symbol" && l.layout?.["text-font"])?.layout["text-font"];
  if (map.getStyle().glyphs && font) {
    map.addLayer({ id: ARROWS, type: "symbol", source: LAYER,
      layout: { "symbol-placement": "line", "symbol-spacing": 90, "text-field": "›", "text-font": font,
                "text-size": 18, "text-keep-upright": false, "text-allow-overlap": true, "text-ignore-placement": true },
      paint: { "text-color": COLOR, "text-opacity": 0.75 } }, map.getLayer(before) ? before : undefined);
  }
  let popup = null, pinned = false, off = false, byId = new Map();
  const unhover = () => map.getLayer(HOVER) && map.setFilter(HOVER, ["==", ["get", "id"], -1]);
  const close = () => { const p = popup; popup = null; pinned = false; p?.remove(); unhover(); };
  const hits = (point, pad = 0) => {
    const box = pad ? [[point.x - pad, point.y - pad], [point.x + pad, point.y + pad]] : point;
    const seen = new Set();
    return map.queryRenderedFeatures(box, { layers: [LAYER] })
      .map((f) => f.properties.id).filter((id) => !seen.has(id) && seen.add(id));
  };
  const content = (ids, buttons) => {
    const el = document.createElement("div");
    el.className = "pf-known-pop";
    for (const id of ids) {
      const f = byId.get(id);
      if (!f) continue;
      const row = document.createElement("div");
      row.className = "pf-known-row";
      const name = document.createElement("b");
      name.textContent = f.name; // names are the user's own text: never as HTML
      const meta = document.createElement("span");
      meta.textContent = ` · ${f.label}`;
      row.append(name, meta);
      if (buttons) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "pf-known-btn";
        btn.textContent = tr("Auswerten");
        btn.addEventListener("click", () => { close(); onActivate(id); });
        row.append(btn);
      }
      el.append(row);
    }
    if (!buttons) {
      const hint = document.createElement("div");
      hint.className = "pf-known-hint";
      hint.textContent = ids.length > 1 ? tr("Klick: ersten Abschnitt auswerten") : tr("Klick: Abschnitt auswerten");
      el.append(hint);
    }
    return el;
  };
  const show = (lngLat, ids, buttons) => {
    close();
    const p = new maplibregl.Popup({ closeButton: buttons, closeOnClick: buttons, offset: 12, maxWidth: "280px" })
      .setLngLat(lngLat).setDOMContent(content(ids, buttons)).addTo(map);
    p.on("close", () => { if (popup === p) { popup = null; pinned = false; unhover(); } });
    popup = p;
    pinned = buttons; // with buttons it stays while the pointer moves to them
    map.setFilter(HOVER, ["in", ["get", "id"], ["literal", ids]]);
  };
  let hovering = false;
  const onMove = (e) => {
    if (coarse() || pinned || off) return;
    const busy = blocked(e.point), ids = busy ? [] : hits(e.point);
    if (!ids.length) {
      if (hovering) {
        hovering = false;
        if (!busy) map.getCanvas().style.cursor = ""; // on a tour line: its own cursor
        close();
      }
      return;
    }
    hovering = true;
    map.getCanvas().style.cursor = "pointer";
    show(e.lngLat, ids, false);
  };
  map.on("mousemove", onMove);
  return {
    set(features) {
      byId = new Map(features.map((f) => [f.id, f]));
      close();
      map.getSource(LAYER)?.setData({ type: "FeatureCollection", features: features.map((f) => ({
        type: "Feature", geometry: { type: "LineString", coordinates: f.coords }, properties: { id: f.id } })) });
    },
    // true if the click was on a known segment (and handled)
    click(e) {
      if (off || blocked(e.point)) return false;
      const ids = hits(e.point, coarse() ? 10 : 0);
      if (!ids.length) return false;
      if (coarse() || ids.length > 1) show(e.lngLat, ids, true);
      else { close(); onActivate(ids[0]); }
      return true;
    },
    close,
    // off during the simulation (and so out of its video)
    visible(on) {
      for (const id of [LAYER, HOVER, ARROWS]) if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", on ? "visible" : "none");
      if (!on) close();
      off = !on;
    },
  };
}
