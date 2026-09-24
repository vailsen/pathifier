// Shared by the overview and the detail map: basemap style from the user's map config
// (online style URL, local Protomaps PMTiles or an own style), elevation model (DEM),
// relief (hillshade) and 3D terrain. All toggles are client-side; Python only passes the config.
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

// the relief goes below the basemap labels, or below the first of our own layers
export function setRelief(map, on, ownFirstLayer) {
  if (!map.getSource("dem-relief")) return;
  if (!map.getLayer("relief")) {
    if (!on) return;
    const labels = map.getStyle().layers.find((l) => l.type === "symbol" && !l.id.startsWith("pois") && !l.id.startsWith("photos"));
    const before = labels?.id || (map.getLayer(ownFirstLayer) ? ownFirstLayer : undefined);
    map.addLayer({
      id: "relief", type: "hillshade", source: "dem-relief",
      paint: {
        "hillshade-exaggeration": 0.45,
        "hillshade-shadow-color": "#4a4336",
        "hillshade-highlight-color": "#ffffff",
        "hillshade-accent-color": "#6e685e",
      },
    }, before);
  }
  map.setLayoutProperty("relief", "visibility", on ? "visible" : "none");
}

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
