// Shared by the overview and the detail map: basemap style from the user's map config
// (online style URL, local Protomaps PMTiles or an own style), satellite imagery as an
// alternative base, elevation model (DEM), relief (hillshade), contour lines and 3D terrain.
// All toggles are client-side; Python only passes the config.
import * as maplibregl from "/static/vendor/maplibre/maplibre-gl.mjs";

export const FALLBACK_STYLE = {
  version: 8,
  sources: {},
  layers: [{ id: "background", type: "background", paint: { "background-color": "#EEF0E8" } }],
};
const OSM = '<a href="https://www.openstreetmap.org/copyright" target="_blank">© OpenStreetMap</a>';
const DEM_ATTRIBUTION = '<a href="https://github.com/tilezen/joerd/blob/master/docs/attribution.md" target="_blank">Terrain Tiles</a>';
const SKY = {
  "sky-color": "#cfe0ea", "horizon-color": "#f3efe6", "fog-color": "#f3efe6",
  "sky-horizon-blend": 0.6, "horizon-fog-blend": 0.6, "fog-ground-blend": 0.2, "atmosphere-blend": 0.4,
};

const scripts = new Map();
function loadScript(src, globalName) {
  if (window[globalName]) return Promise.resolve(window[globalName]);
  if (!scripts.has(src)) {
    scripts.set(src, new Promise((resolve, reject) => {
      const s = document.createElement("script");
      s.src = src;
      s.onload = () => resolve(window[globalName]);
      s.onerror = reject;
      document.head.appendChild(s);
    }));
  }
  return scripts.get(src);
}

// "/tiles/x" -> "https://host/tiles/x"; templates keep their {placeholders} (new URL would escape them)
const absolute = (url) => (url.startsWith("/") ? location.origin + url : url);

let pmtilesReady = null;
// loaded only for local maps; registers the pmtiles:// protocol once per page
export function ensurePmtiles() {
  pmtilesReady ??= loadScript("/static/vendor/pmtiles/pmtiles.js", "pmtiles").then((pm) => {
    maplibregl.addProtocol("pmtiles", new pm.Protocol({ metadata: true }).tile);
    return pm;
  });
  return pmtilesReady;
}

async function fetchJson(url, ms = 6000) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), ms);
  try {
    const res = await fetch(url, { signal: ctrl.signal, credentials: "same-origin" });
    if (!res.ok) throw new Error(`${res.status} ${url}`);
    return await res.json();
  } finally {
    clearTimeout(timer);
  }
}

// -> {style, ok}; ok=false means the plain fallback background (basemap unreachable)
export async function loadStyle(config) {
  const b = config?.basemap;
  if (!b) return { style: FALLBACK_STYLE, ok: false };
  try {
    if (b.kind === "protomaps") {
      const [, basemaps] = await Promise.all([
        ensurePmtiles(), loadScript("/static/vendor/protomaps/basemaps.js", "basemaps"),
      ]);
      const style = {
        version: 8,
        glyphs: absolute(b.glyphs),
        sprite: absolute(b.sprite),
        sources: { protomaps: { type: "vector", url: `pmtiles://${absolute(b.url)}`, attribution: OSM } },
        layers: basemaps.layers("protomaps", basemaps.namedFlavor(b.flavor || "light"), { lang: b.lang || "de" }),
      };
      return { style, ok: true };
    }
    const style = await fetchJson(b.url);
    let usesPmtiles = false;
    for (const src of Object.values(style.sources || {})) {
      if (typeof src.url === "string" && src.url.startsWith("pmtiles://")) {
        usesPmtiles = true;
        src.url = `pmtiles://${absolute(src.url.slice("pmtiles://".length))}`;
      }
    }
    if (usesPmtiles) await ensurePmtiles();
    return { style, ok: true };
  } catch (e) {
    console.warn("Basemap not reachable, using plain background", e);
    return { style: FALLBACK_STYLE, ok: false };
  }
}

// Two raster-dem sources with the same tiles: one for 3D terrain, one for the relief layer
// (MapLibre renders both better from separate sources). Returns false without a DEM.
export async function addDem(map, dem) {
  if (!dem) return false;
  if (map.getSource("dem")) return true;
  let source;
  if (dem.kind === "pmtiles") {
    const pm = await ensurePmtiles();
    const url = absolute(dem.url);
    let meta = {};
    try {
      meta = (await new pm.PMTiles(url).getMetadata()) || {};
    } catch (e) {
      console.warn("Terrain metadata not readable", e);
    }
    source = {
      type: "raster-dem", url: `pmtiles://${url}`, encoding: meta.encoding || "terrarium",
      tileSize: meta.tileSize || meta.tile_size || 512, attribution: meta.attribution || "",
    };
  } else {
    source = {
      type: "raster-dem", tiles: dem.tiles, encoding: dem.encoding || "terrarium",
      tileSize: 256, maxzoom: dem.maxzoom || 15, attribution: DEM_ATTRIBUTION,
    };
  }
  map.addSource("dem", source);
  map.addSource("dem-relief", { ...source });
  return true;
}

// ------------------------------------------------------------------ base + overlays
// Layer order from bottom to top: basemap areas and lines | satellite | relief | contour lines
// and labels | basemap labels | our tracks, POIs, photos. Satellite therefore shows with the
// basemap's place and road names on top (hybrid), and relief/contours work over both bases.

export const LAYERS_DEFAULT = { base: "map", relief: false, contours: false, vary: true };
const OVERLAY_IDS = ["plain", "satellite", "relief", "contour-lines", "contour-labels", "outdoor-peaks"];
const PLAIN_COLOR = "#F2F0EA";
const CONTOUR_THRESHOLDS = { 10: [200, 1000], 11: [100, 500], 12: [50, 250], 13: [20, 100], 15: [10, 50] };

// the first basemap label layer (everything we add goes below it), else our first own layer
function overlayAnchor(map, ownFirstLayer) {
  const labels = map.getStyle().layers.find((l) => l.type === "symbol" && !OVERLAY_IDS.includes(l.id)
    && !l.id.startsWith("pois") && !l.id.startsWith("photos") && !l.id.startsWith("track"));
  return labels?.id || (map.getLayer(ownFirstLayer) ? ownFirstLayer : undefined);
}

function addSatellite(map, sat, before) {
  if (!sat || map.getSource("satellite")) return;
  const source = sat.kind === "pmtiles"
    ? { type: "raster", url: `pmtiles://${absolute(sat.url)}`, tileSize: 256 }
    : { type: "raster", tiles: sat.tiles, tileSize: 256, maxzoom: sat.maxzoom || 19, attribution: sat.attribution || "" };
  map.addSource("satellite", source);
  map.addLayer({ id: "satellite", type: "raster", source: "satellite", layout: { visibility: "none" },
    paint: { "raster-fade-duration": 150 } }, before);
}

function addRelief(map, before) {
  if (!map.getSource("dem-relief") || map.getLayer("relief")) return;
  map.addLayer({
    id: "relief", type: "hillshade", source: "dem-relief", layout: { visibility: "none" },
    paint: {
      "hillshade-exaggeration": 0.45,
      "hillshade-shadow-color": "#4a4336",
      "hillshade-highlight-color": "#ffffff",
      "hillshade-accent-color": "#6e685e",
    },
  }, before);
}

// ------------------------------------------------------------------ outdoor
// "Outdoor", in the spirit of OpenAndroMaps' Elevate theme: the vector basemap plus forest tint,
// trails (paths red, tracks brown, cycleways blue, dashed), peaks with elevation, relief and
// contour lines. Built from the basemap's own source: OpenMapTiles schema (online styles such
// as OpenFreeMap) or Protomaps (local PMTiles). One layer per dash pattern (dasharray is not
// reliably data-driven).
const OUTDOOR = {
  omt: {
    wood: ["landcover", ["==", ["get", "class"], "wood"]],
    track: ["transportation", ["==", ["get", "class"], "track"]],
    path: ["transportation", ["all", ["==", ["get", "class"], "path"], ["!=", ["get", "subclass"], "cycleway"]]],
    cycle: ["transportation", ["==", ["get", "subclass"], "cycleway"]],
    peaks: ["mountain_peak", ["has", "name"]], ele: "ele",
  },
  protomaps: {
    wood: ["landuse", ["in", ["get", "kind"], ["literal", ["forest", "wood"]]]],
    track: ["roads", ["==", ["get", "kind_detail"], "track"]],
    path: ["roads", ["all", ["==", ["get", "kind"], "path"], ["!=", ["get", "kind_detail"], "cycleway"]]],
    cycle: ["roads", ["==", ["get", "kind_detail"], "cycleway"]],
    peaks: ["pois", ["==", ["get", "kind"], "peak"]], ele: "elevation",
  },
};
const OUTDOOR_LINES = [
  ["track", "#8a5a2b", [2, 1.2]], ["path", "#c0392b", [1.6, 1]], ["cycle", "#1f6fb2", [2, 1]],
];
export const OUTDOOR_IDS = ["outdoor-wood", ...OUTDOOR_LINES.flatMap(([k]) => [`outdoor-${k}-casing`, `outdoor-${k}`]), "outdoor-peaks"];

function outdoorSchema(map) {
  for (const l of map.getStyle().layers) {
    if (l["source-layer"] === "transportation") return { source: l.source, s: OUTDOOR.omt };
    if (l["source-layer"] === "roads") return { source: l.source, s: OUTDOOR.protomaps };
  }
  return null;
}

function addOutdoor(map, before) {
  if (map.getLayer("outdoor-wood")) return true;
  const schema = outdoorSchema(map);
  if (!schema) return false;
  const { source, s } = schema;
  const hidden = { visibility: "none" };
  // forest under the roads: before the basemap's first line layer
  const firstLine = map.getStyle().layers.find((l) => l.type === "line" && l.source === source)?.id;
  map.addLayer({ id: "outdoor-wood", type: "fill", source, "source-layer": s.wood[0], filter: s.wood[1],
    layout: hidden, paint: { "fill-color": "#9cc98a", "fill-opacity": 0.35 } }, firstLine || before);
  const width = (base) => ["interpolate", ["linear"], ["zoom"], 11, base * 0.6, 14, base * 1.4, 17, base * 2.6];
  for (const [key, color, dash] of OUTDOOR_LINES) {
    const [layer, filter] = s[key];
    map.addLayer({ id: `outdoor-${key}-casing`, type: "line", source, "source-layer": layer, filter, minzoom: 11,
      layout: { ...hidden, "line-cap": "round", "line-join": "round" },
      paint: { "line-color": "#ffffff", "line-opacity": 0.8, "line-width": width(2.6) } }, before);
    map.addLayer({ id: `outdoor-${key}`, type: "line", source, "source-layer": layer, filter, minzoom: 11,
      layout: { ...hidden, "line-join": "round" },
      paint: { "line-color": color, "line-width": width(1.4), "line-dasharray": dash } }, before);
  }
  const font = map.getStyle().layers.find((l) => l.type === "symbol" && l.layout?.["text-font"])?.layout["text-font"];
  if (map.getStyle().glyphs && font) {
    const ele = ["to-number", ["get", s.ele], 0];
    map.addLayer({ id: "outdoor-peaks", type: "symbol", source, "source-layer": s.peaks[0], filter: s.peaks[1],
      minzoom: 10,
      layout: { ...hidden, "text-font": font, "text-size": 11, "text-anchor": "top", "text-offset": [0, -0.4],
        "text-field": ["case", [">", ele, 0],
          ["concat", "▲\n", ["get", "name"], "\n", ["number-format", ele, { "max-fraction-digits": 0 }], " m"],
          ["concat", "▲\n", ["get", "name"]]] },
      paint: { "text-color": "#5b3a1e", "text-halo-color": "rgba(255,255,255,0.9)", "text-halo-width": 1.4 } }, before);
  }
  return true;
}

let contourModule = null;
const demSources = new Map(); // one contour generator per DEM per page (shared tile cache)
async function contourSource(dem) {
  const key = JSON.stringify(dem);
  if (demSources.has(key)) return demSources.get(key);
  contourModule ??= import("/static/vendor/maplibre-contour/index.mjs").then((m) => m.default);
  const mlcontour = await contourModule;
  let source;
  if (dem.kind === "pmtiles") {
    // local terrain: tiles come out of the PMTiles archive instead of a URL template
    const pm = await ensurePmtiles();
    const archive = new pm.PMTiles(absolute(dem.url));
    const header = await archive.getHeader();
    const meta = (await archive.getMetadata().catch(() => ({}))) || {};
    source = new mlcontour.DemSource({ url: "pmtiles-dem/{z}/{x}/{y}", encoding: meta.encoding || "terrarium",
      maxzoom: header.maxZoom, worker: false });
    source.manager.getTile = async (url, abort) => {
      const [z, x, y] = url.split("/").slice(1).map(Number);
      const tile = await archive.getZxy(z, x, y, abort.signal);
      if (!tile) throw new Error(`no DEM tile ${url}`);
      return { data: new Blob([tile.data]) };
    };
  } else {
    source = new mlcontour.DemSource({ url: dem.tiles[0], encoding: dem.encoding || "terrarium",
      maxzoom: Math.min(dem.maxzoom || 13, 13), worker: true });
  }
  source.setupMaplibre(maplibregl);
  demSources.set(key, source);
  return source;
}

async function addContours(map, dem, before) {
  if (!dem || map.getSource("contours")) return;
  const demSource = await contourSource(dem);
  if (map.getSource("contours")) return;
  map.addSource("contours", { type: "vector", maxzoom: 15,
    tiles: [demSource.contourProtocolUrl({ thresholds: CONTOUR_THRESHOLDS, contourLayer: "contours",
      elevationKey: "ele", levelKey: "level", extent: 4096, buffer: 1 })] });
  map.addLayer({
    id: "contour-lines", type: "line", source: "contours", "source-layer": "contours", minzoom: 10,
    layout: { visibility: "none" },
    paint: {
      "line-color": "#8a6a3c",
      "line-opacity": ["interpolate", ["linear"], ["zoom"], 10, 0.35, 14, 0.6],
      "line-width": ["match", ["get", "level"], 1, 1.1, 0.5],
    },
  }, before);
  // labels need the basemap's glyphs: reuse its font (no labels without glyphs)
  const font = map.getStyle().layers.find((l) => l.type === "symbol" && l.layout?.["text-font"])?.layout["text-font"];
  if (map.getStyle().glyphs && font) {
    map.addLayer({
      id: "contour-labels", type: "symbol", source: "contours", "source-layer": "contours", minzoom: 12,
      filter: [">", ["get", "level"], 0],
      layout: {
        visibility: "none", "symbol-placement": "line", "text-size": 10, "text-font": font,
        "text-field": ["concat", ["number-format", ["get", "ele"], {}], " m"],
      },
      paint: { "text-color": "#6b5330", "text-halo-color": "rgba(255,255,255,0.8)", "text-halo-width": 1.2 },
    }, before);
  }
}

// Adds the satellite, relief and contour layers once (hidden), then applies the choice.
// Returns {satellite, dem}: what this map offers (for the layer menu).
export async function setupOverlays(map, config, ownFirstLayer) {
  const before = overlayAnchor(map, ownFirstLayer);
  // "plain": one calm colour over the basemap's areas and roads (names stay) - tracks stand out
  if (!map.getLayer("plain")) {
    map.addLayer({ id: "plain", type: "background", layout: { visibility: "none" },
      paint: { "background-color": PLAIN_COLOR } }, before);
  }
  addSatellite(map, config?.satellite, before);
  const dem = await addDem(map, config?.dem).catch((e) => {
    console.warn("No elevation model", e);
    return false;
  });
  if (dem) addRelief(map, before);
  const outdoor = addOutdoor(map, before);
  return { satellite: !!map.getLayer("satellite"), dem, outdoor };
}

// layers: {base: "map" | "satellite", relief: bool, contours: bool}
export async function applyLayers(map, config, layers) {
  const show = (id, on) => map.getLayer(id) && map.setLayoutProperty(id, "visibility", on ? "visible" : "none");
  const satellite = layers.base === "satellite" && !!map.getLayer("satellite");
  const outdoor = layers.base === "outdoor"; // brings its own relief and contours
  const contours = layers.contours || outdoor;
  show("plain", layers.base === "plain");
  show("satellite", satellite);
  for (const id of OUTDOOR_IDS) show(id, outdoor);
  show("relief", layers.relief || outdoor);
  if (contours && !map.getSource("contours") && map.getSource("dem")) {
    try {
      await addContours(map, config?.dem, overlayAnchor(map)); // above the relief, below labels
    } catch (e) {
      console.warn("Contour lines not available", e);
    }
  }
  show("contour-lines", contours);
  show("contour-labels", contours);
  if (map.getLayer("contour-lines")) {
    // over imagery, light contours read better than brown ones
    map.setPaintProperty("contour-lines", "line-color", satellite ? "#f4efe2" : "#8a6a3c");
    if (map.getLayer("contour-labels")) {
      map.setPaintProperty("contour-labels", "text-color", satellite ? "#ffffff" : "#6b5330");
      map.setPaintProperty("contour-labels", "text-halo-color", satellite ? "rgba(0,0,0,0.6)" : "rgba(255,255,255,0.8)");
    }
  }
}

// kept for callers that only know relief (true/false)
export function setRelief(map, on, ownFirstLayer) {
  if (!map.getSource("dem-relief")) return;
  if (!map.getLayer("relief")) addRelief(map, overlayAnchor(map, ownFirstLayer));
  map.setLayoutProperty("relief", "visibility", on ? "visible" : "none");
}

// the layer menu, shared by both map components; expects data `layers`, `offer` and the
// method `setLayer(key, value)`. size: Quasar button size ("md" overview, "sm" detail)
export const layerMenu = (size, { vary = false, poiNames = false } = {}) => `
  <q-btn round dense unelevated color="white" text-color="grey-9"
         icon="layers" class="pf-tool-layers"  size="${size}" aria-label="Kartenebenen">
    <q-tooltip>Kartenebenen</q-tooltip>
    <q-menu anchor="top left" self="top right" :offset="[6, 0]">
      <div class="pf-layer-menu column q-pa-sm">
        <div class="pf-filter-label">Hintergrund</div>
        <q-radio dense size="sm" val="map" label="Karte" :model-value="layers.base" @update:model-value="setLayer('base', $event)" class="pf-layer-map" />
        <q-radio dense size="sm" val="plain" label="Einfarbig (Touren im Vordergrund)" :model-value="layers.base" @update:model-value="setLayer('base', $event)" class="pf-layer-plain" />
        <q-radio v-if="offer.outdoor" dense size="sm" val="outdoor" label="Outdoor (Wege, Gipfel, Höhen)" :model-value="layers.base" @update:model-value="setLayer('base', $event)" class="pf-layer-outdoor" />
        <q-radio v-if="offer.satellite" dense size="sm" val="satellite" label="Satellit / Luftbild" :model-value="layers.base" @update:model-value="setLayer('base', $event)" class="pf-layer-satellite" />
        <template v-if="offer.dem">
          <div class="pf-filter-label q-mt-sm">Höhen</div>
          <q-toggle dense size="sm" label="Relief (Schummerung)" :model-value="layers.relief" @update:model-value="setLayer('relief', $event)" class="pf-layer-relief" />
          <q-toggle dense size="sm" label="Höhenlinien" :model-value="layers.contours" @update:model-value="setLayer('contours', $event)" class="pf-layer-contours" />
        </template>${vary ? `
        <div class="pf-filter-label q-mt-sm">Touren</div>
        <q-toggle dense size="sm" label="Farbe je Tour leicht abstufen" :model-value="layers.vary" @update:model-value="setLayer('vary', $event)" class="pf-layer-vary" />` : ""}${poiNames ? `
        <q-toggle dense size="sm" label="Namen unter den POIs" :model-value="layers.poiNames" @update:model-value="setLayer('poiNames', $event)" class="pf-layer-poinames" />` : ""}
      </div>
    </q-menu>
  </q-btn>`;

// 3D: terrain + pitch + rotation; 2D: flat, north up, rotation off (as before)
export function setTerrain(map, on, exaggeration = 1.5) {
  if (!map.getSource("dem")) return;
  if (on) {
    map.setTerrain({ source: "dem", exaggeration });
    try {
      map.setSky(SKY);
    } catch (e) {
      /* older styles without sky support: terrain still works */
    }
    map.dragRotate.enable();
    map.touchZoomRotate.enableRotation();
    map.touchPitch.enable();
    if (map.getPitch() < 30) map.easeTo({ pitch: 60, duration: 800 });
  } else {
    map.setTerrain(null);
    map.dragRotate.disable();
    map.touchZoomRotate.disableRotation();
    map.easeTo({ pitch: 0, bearing: 0, duration: 600 });
  }
}

// per-browser display preferences (3D, relief, exaggeration, heatmap); storage may be blocked
export function loadPrefs(key, defaults) {
  try {
    return { ...defaults, ...JSON.parse(localStorage.getItem(key) || "{}") };
  } catch (e) {
    return { ...defaults };
  }
}

export function savePrefs(key, prefs) {
  try {
    localStorage.setItem(key, JSON.stringify(prefs));
  } catch (e) {
    /* convenience only */
  }
}
