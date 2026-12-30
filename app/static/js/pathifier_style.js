// Shared by the overview and the detail map: basemap style from the user's map config
// (online style URL, local Protomaps PMTiles or an own style), satellite imagery as an
// alternative base, elevation model (DEM), relief (hillshade), contour lines and 3D terrain.
// All toggles are client-side; Python only passes the config.
import * as maplibregl from "/static/vendor/maplibre/maplibre-gl.mjs";
import { isDark } from "/static/js/pathifier_theme.js";
import { tr } from "/static/js/pathifier_i18n.js";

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
const SKY_DARK = { ...SKY, "sky-color": "#1b2430", "horizon-color": "#2a2925", "fog-color": "#1f1e1a" };

// a dark basemap (config.basemap.dark) when the user's map style asks for it - its own
// choice (config.theme: "dark" always, "light" never, "app" with the app's dark mode) - and
// then also dark colours drawn over it (plain background, relief, contours, casing, labels)
export function darkBasemap(config) {
  const theme = config?.theme || "app";
  const dark = theme === "dark" || (theme === "app" && isDark());
  return dark && !!config?.basemap?.dark;
}

const scripts = new Map();
export function loadScript(src, globalName) {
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
  const b = darkBasemap(config) ? config.basemap.dark : config?.basemap;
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
    const style = structuredClone(FALLBACK_STYLE);
    if (darkBasemap(config)) style.layers[0].paint["background-color"] = "#1C1B17";
    return { style, ok: false };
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

export const LAYERS_DEFAULT = {
  base: "map", relief: false, contours: false, vary: true, hiking: false, cycling: false, mtb: false,
};
const OVERLAY_IDS = ["plain", "plain-water", "satellite", "relief", "contour-lines", "contour-labels"];
const PLAIN_COLOR = "#F2F0EA";
const PLAIN_WATER = "#DCE6EA"; // calm light blue: water stays recognisable behind the tours
const PLAIN_DARK = "#1E1D1A";
const PLAIN_WATER_DARK = "#1B262C";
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
  const dark = !!map.pfDark;
  map.addLayer({
    id: "relief", type: "hillshade", source: "dem-relief", layout: { visibility: "none" },
    paint: {
      "hillshade-exaggeration": dark ? 0.55 : 0.45,
      "hillshade-shadow-color": dark ? "#000000" : "#4a4336",
      "hillshade-highlight-color": dark ? "#8a8273" : "#ffffff",
      "hillshade-accent-color": dark ? "#2a2721" : "#6e685e",
    },
  }, before);
}

// ------------------------------------------------------------------ routes
// Signposted hiking / cycling / MTB routes (OSM route relations) as transparent raster overlays,
// e.g. Waymarked Trails. The browser loads them directly; nothing is fetched by the server.
export const ROUTE_KINDS = { hiking: tr("Wanderwege"), cycling: tr("Radrouten"), mtb: tr("MTB-Routen") };

function addRoutes(map, routes, before) {
  if (!routes?.tiles) return [];
  const kinds = [];
  for (const kind of Object.keys(ROUTE_KINDS)) {
    if (!(routes.kinds || []).includes(kind)) continue;
    const id = `routes-${kind}`;
    if (!map.getSource(id)) {
      map.addSource(id, { type: "raster", tiles: [routes.tiles.replace("{kind}", kind)], tileSize: 256,
        maxzoom: routes.maxzoom || 17, attribution: routes.attribution || "" });
      map.addLayer({ id, type: "raster", source: id, layout: { visibility: "none" },
        paint: { "raster-opacity": 0.85, "raster-fade-duration": 150 } }, before);
    }
    kinds.push(kind);
  }
  return kinds;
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
  map.pfDark = darkBasemap(config); // fixed for the map's life (its basemap was chosen by it)
  const before = overlayAnchor(map, ownFirstLayer);
  // "plain": one calm colour over the basemap's areas and roads (names stay) - tracks stand out
  if (!map.getLayer("plain")) {
    map.addLayer({ id: "plain", type: "background", layout: { visibility: "none" },
      paint: { "background-color": map.pfDark ? PLAIN_DARK : PLAIN_COLOR } }, before);
    // seas and lakes stay visible (else coasts vanish and the sea looks like land); both
    // basemap schemas (OpenMapTiles, Protomaps) call that layer "water"
    const water = map.getStyle().layers.find((l) => l["source-layer"] === "water" && l.source);
    if (water) {
      map.addLayer({ id: "plain-water", type: "fill", source: water.source, "source-layer": "water",
        layout: { visibility: "none" },
        paint: { "fill-color": map.pfDark ? PLAIN_WATER_DARK : PLAIN_WATER, "fill-antialias": false } },
      before);
    }
  }
  addSatellite(map, config?.satellite, before);
  const dem = await addDem(map, config?.dem).catch((e) => {
    console.warn("No elevation model", e);
    return false;
  });
  if (dem) addRelief(map, before);
  const routes = addRoutes(map, config?.routes, before);
  return { satellite: !!map.getLayer("satellite"), dem, routes };
}

// layers: {base: "map" | "satellite", relief: bool, contours: bool}
export async function applyLayers(map, config, layers) {
  const show = (id, on) => map.getLayer(id) && map.setLayoutProperty(id, "visibility", on ? "visible" : "none");
  const satellite = layers.base === "satellite" && !!map.getLayer("satellite");
  const contours = layers.contours;
  show("plain", layers.base === "plain");
  show("plain-water", layers.base === "plain");
  show("satellite", satellite);
  for (const kind of Object.keys(ROUTE_KINDS)) show(`routes-${kind}`, !!layers[kind]);
  show("relief", layers.relief);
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
    // over imagery (and on a dark map), light contours read better than brown ones
    const light = satellite || map.pfDark;
    map.setPaintProperty("contour-lines", "line-color", satellite ? "#f4efe2" : map.pfDark ? "#b89a6a" : "#8a6a3c");
    if (map.getLayer("contour-labels")) {
      map.setPaintProperty("contour-labels", "text-color", satellite ? "#ffffff" : map.pfDark ? "#d2bb92" : "#6b5330");
      map.setPaintProperty("contour-labels", "text-halo-color", light ? "rgba(0,0,0,0.6)" : "rgba(255,255,255,0.8)");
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
export const layerMenu = (size, { vary = false, poiNames = false, stops = false } = {}) => `
  <q-btn round dense unelevated color="white" text-color="grey-9"
         icon="layers" class="pf-tool-layers"  size="${size}" aria-label="Kartenebenen">
    <q-tooltip>Kartenebenen</q-tooltip>
    <q-menu anchor="top left" self="top right" :offset="[6, 0]">
      <div class="pf-layer-menu column q-pa-sm">
        <div class="pf-filter-label">Hintergrund</div>
        <q-radio dense size="sm" val="map" label="Karte" :model-value="layers.base" @update:model-value="setLayer('base', $event)" class="pf-layer-map" />
        <q-radio dense size="sm" val="plain" label="Einfarbig (Touren im Vordergrund)" :model-value="layers.base" @update:model-value="setLayer('base', $event)" class="pf-layer-plain" />
        <q-radio v-if="offer.satellite" dense size="sm" val="satellite" label="Satellit / Luftbild" :model-value="layers.base" @update:model-value="setLayer('base', $event)" class="pf-layer-satellite" />
        <template v-if="offer.dem">
          <div class="pf-filter-label q-mt-sm">Höhen</div>
          <q-toggle dense size="sm" label="Relief (Schummerung)" :model-value="layers.relief" @update:model-value="setLayer('relief', $event)" class="pf-layer-relief" />
          <q-toggle dense size="sm" label="Höhenlinien" :model-value="layers.contours" @update:model-value="setLayer('contours', $event)" class="pf-layer-contours" />
        </template>
        <template v-if="offer.routes && offer.routes.length">
          <div class="pf-filter-label q-mt-sm">Routen</div>${Object.entries(ROUTE_KINDS).map(([k, label]) => `
          <q-toggle v-if="offer.routes.includes('${k}')" dense size="sm" label="${label}" :model-value="!!layers.${k}" @update:model-value="setLayer('${k}', $event)" class="pf-layer-${k}" />`).join("")}
        </template>${vary ? `
        <div class="pf-filter-label q-mt-sm">Touren</div>
        <q-toggle dense size="sm" label="Farbe je Tour leicht abstufen" :model-value="layers.vary" @update:model-value="setLayer('vary', $event)" class="pf-layer-vary" />` : ""}${poiNames ? `
        <q-toggle dense size="sm" label="Namen unter den POIs" :model-value="layers.poiNames" @update:model-value="setLayer('poiNames', $event)" class="pf-layer-poinames" />` : ""}${stops ? `
        <template v-if="mapConfig && mapConfig.stops">
          <div class="pf-filter-label q-mt-sm">Orte</div>
          <q-toggle dense size="sm" label="Einkehr (Gasthaus, Café, Besen, Hütte)" :model-value="!!layers.stops" @update:model-value="setLayer('stops', $event)" class="pf-layer-stops" />
        </template>` : ""}
      </div>
    </q-menu>
  </q-btn>`;

// 3D: terrain + pitch + rotation; 2D: flat, north up, rotation off (as before)
export function setTerrain(map, on, exaggeration = 1.5) {
  if (!map.getSource("dem")) return;
  if (on) {
    map.setTerrain({ source: "dem", exaggeration });
    try {
      map.setSky(map.pfDark ? SKY_DARK : SKY);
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
