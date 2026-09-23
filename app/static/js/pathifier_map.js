// Overview map: MapLibre + client-side filters, result list and IndexedDB cache.
// Everything interactive happens here; Python only receives "select"/"open" events and
// sends small commands (flyToItem, select, refresh).
import * as maplibregl from "/static/vendor/maplibre/maplibre-gl.mjs";
import { addDem, loadPrefs, loadStyle, savePrefs, setRelief, setTerrain } from "/static/js/pathifier_style.js";

const ACCENT = "#2F6B4F";
const PATTERNS = ["solid", "dash", "dot"];
const DASHES = { dash: [2.2, 1.6], dot: [0.1, 1.9] };
const MONTHS = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"];

// ---------------------------------------------------------------- helpers

export function decodePolyline(str, precision = 5) {
  const factor = 10 ** precision;
  const coords = [];
  let lat = 0, lon = 0, i = 0;
  while (i < str.length) {
    for (const which of [0, 1]) {
      let result = 0, shift = 0, b;
      do {
        b = str.charCodeAt(i++) - 63;
        result |= (b & 0x1f) << shift;
        shift += 5;
      } while (b >= 0x20);
      const delta = result & 1 ? ~(result >> 1) : result >> 1;
      if (which === 0) lat += delta;
      else lon += delta;
    }
    coords.push([lon / factor, lat / factor]);
  }
  return coords;
}

function openDb() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open("pathifier", 1);
    req.onupgradeneeded = () => req.result.createObjectStore("overview");
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

async function cacheGet(key) {
  try {
    const db = await openDb();
    return await new Promise((resolve, reject) => {
      const req = db.transaction("overview").objectStore("overview").get(key);
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
  } catch (e) {
    return undefined; // private mode, blocked storage: just load from the server
  }
}

async function cachePut(key, value) {
  try {
    const db = await openDb();
    db.transaction("overview", "readwrite").objectStore("overview").put(value, key);
  } catch (e) {
    /* cache is a convenience only */
  }
}

function monthIndex(ts) {
  const d = new Date(ts * 1000);
  return d.getUTCFullYear() * 12 + d.getUTCMonth();
}

function monthLabel(idx) {
  return `${MONTHS[idx % 12]} ${Math.floor(idx / 12)}`;
}

export function formatDuration(s) {
  if (s == null) return "–";
  const h = Math.floor(s / 3600), m = Math.round((s % 3600) / 60);
  return h ? `${h} h ${String(m).padStart(2, "0")} min` : `${m} min`;
}

// one formatter instance: toLocaleDateString() builds a new one per call (~0.15 ms each)
const DATE_FORMAT = new Intl.DateTimeFormat("de-DE", { day: "2-digit", month: "2-digit", year: "numeric" });

export function formatDate(ts) {
  if (ts == null) return "ohne Datum";
  return DATE_FORMAT.format(new Date(ts * 1000));
}

function niceMax(v) {
  if (v <= 0) return 1;
  const p = 10 ** Math.floor(Math.log10(v));
  return Math.ceil(v / p) * p;
}


// POI markers: a Material Icons glyph on a white disc, drawn once per icon name
async function poiImage(icon, color = ACCENT) {
  const size = 56, ratio = 2;
  await document.fonts.load(`${22 * ratio}px "Material Icons"`);
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = size;
  const ctx = canvas.getContext("2d");
  ctx.beginPath();
  ctx.arc(size / 2, size / 2, size / 2 - 3, 0, Math.PI * 2);
  ctx.fillStyle = "#ffffff";
  ctx.fill();
  ctx.lineWidth = 4;
  ctx.strokeStyle = color;
  ctx.stroke();
  ctx.fillStyle = color;
  ctx.font = `${20 * ratio / 1.4}px "Material Icons"`;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(icon, size / 2, size / 2 + 1);
  return { image: ctx.getImageData(0, 0, size, size), pixelRatio: ratio };
}

// photo clusters: the count on a dark disc (drawn, since the fallback style has no glyphs)
function countImage(label) {
  const ratio = 2, size = (label.length > 2 ? 34 : 28) * ratio;
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = size;
  const ctx = canvas.getContext("2d");
  ctx.beginPath();
  ctx.arc(size / 2, size / 2, size / 2 - 2 * ratio, 0, Math.PI * 2);
  ctx.fillStyle = "#1f2937";
  ctx.fill();
  ctx.lineWidth = 2 * ratio;
  ctx.strokeStyle = "#ffffff";
  ctx.stroke();
  ctx.fillStyle = "#ffffff";
  ctx.font = `600 ${11 * ratio}px Inter, system-ui, sans-serif`;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(label, size / 2, size / 2 + ratio);
  return { image: ctx.getImageData(0, 0, size, size), pixelRatio: ratio };
}

// heatmap: points at a fixed spacing along each track (cached per track). The spacing grows
// with the library so there are at most ~HEAT_MAX_POINTS (a million points crash mobile tabs);
// zoomed in, the glow lines take over anyway.
const HEAT_MIN_SPACING_M = 200;
const HEAT_MAX_POINTS = 200000;
function samplePoints(coords, spacing, out) {
  const kx = 111320 * Math.cos((coords[0][1] * Math.PI) / 180), ky = 110540;
  let carry = 0;
  out.push(coords[0]);
  for (let i = 1; i < coords.length; i++) {
    const [x0, y0] = coords[i - 1], [x1, y1] = coords[i];
    const d = Math.hypot((x1 - x0) * kx, (y1 - y0) * ky);
    let at = spacing - carry;
    while (at <= d) {
      const f = at / d;
      out.push([x0 + (x1 - x0) * f, y0 + (y1 - y0) * f]);
      at += spacing;
    }
    carry = (carry + d) % spacing;
  }
  return out;
}

// ---------------------------------------------------------------- component

export default {
  template: `
  <div class="pf-map-root">
    <div ref="map" class="pf-map-canvas"></div>

    <div v-if="loading" class="pf-map-status"><q-spinner size="16px" color="primary" /> Lade Karte…</div>
    <div v-else-if="!total" class="pf-map-status">Noch keine Tracks – Dateien über die Bibliothek hochladen.</div>
    <div v-if="basemapMissing" class="pf-map-note">Kartenhintergrund nicht erreichbar</div>

    <div class="pf-map-tools">
      <q-btn v-if="hasDem" round dense unelevated :color="prefs.threeD ? 'primary' : 'white'"
             :text-color="prefs.threeD ? 'white' : 'grey-9'" icon="3d_rotation" class="pf-tool-3d"
             @click="toggle('threeD')" aria-label="3D"><q-tooltip>3D-Gelände</q-tooltip></q-btn>
      <q-btn v-if="hasDem" round dense unelevated :color="prefs.relief ? 'primary' : 'white'"
             :text-color="prefs.relief ? 'white' : 'grey-9'" icon="terrain" class="pf-tool-relief"
             @click="toggle('relief')" aria-label="Relief"><q-tooltip>Relief (Schummerung)</q-tooltip></q-btn>
      <q-btn round dense unelevated :color="prefs.heat ? 'primary' : 'white'"
             :text-color="prefs.heat ? 'white' : 'grey-9'" icon="local_fire_department" class="pf-tool-heat"
             @click="toggle('heat')" aria-label="Heatmap"><q-tooltip>Heatmap der gefilterten Touren</q-tooltip></q-btn>
      <div v-if="prefs.threeD && hasDem" class="pf-exaggeration">
        <div class="pf-filter-label">Überhöhung <span>{{ prefs.exaggeration.toFixed(1).replace('.', ',') }}×</span></div>
        <q-slider v-model="prefs.exaggeration" :min="1" :max="3" :step="0.1" dense color="primary"
                  @update:model-value="applyExaggeration" />
      </div>
    </div>

    <q-btn v-if="!panelOpen" class="pf-panel-toggle" color="primary" rounded icon="tune"
           :label="'Filter · ' + filteredCount" no-caps @click="panelOpen = true" />

    <div class="pf-panel" :class="{ 'pf-panel--open': panelOpen }">
      <div class="pf-panel-head">
        <div>
          <div class="pf-section-title">Filter</div>
          <div class="text-sm pf-muted">{{ filteredCount }} von {{ total }} sichtbar<span v-if="hiddenCount"> · {{ hiddenCount }} ausgeblendet</span></div>
        </div>
        <q-space />
        <q-btn v-if="filterActive" flat dense round size="sm" icon="bookmark_add" @click="saveFilter"
               aria-label="Als Smart Folder speichern"><q-tooltip>Als Smart Folder speichern</q-tooltip></q-btn>
        <q-btn v-if="filterActive" flat dense no-caps size="sm" label="Zurücksetzen" @click="resetFilters" />
        <q-btn flat round dense icon="expand_more" @click="panelOpen = false" aria-label="Filter einklappen" />
      </div>

      <div class="pf-panel-body">
        <q-input v-model="text" dense outlined clearable placeholder="Titel suchen" debounce="120">
          <template v-slot:prepend><q-icon name="search" /></template>
        </q-input>

        <div v-if="months.length > 1" class="pf-filter-block">
          <div class="pf-filter-label">Zeitraum <span>{{ dateLabel }}</span></div>
          <svg class="pf-histogram" :viewBox="'0 0 ' + months.length + ' 30'" preserveAspectRatio="none">
            <rect v-for="(c, i) in histogram" :key="i" :x="i + 0.1" :width="0.8"
                  :y="30 - c.h" :height="c.h"
                  :class="(i >= dateRange.min && i <= dateRange.max) ? 'pf-bar-in' : 'pf-bar-out'" />
          </svg>
          <q-range v-model="dateRange" :min="0" :max="months.length - 1" :step="1" dense
                   color="primary" class="pf-range" />
        </div>

        <div class="pf-filter-block">
          <div class="pf-filter-label">Typ</div>
          <div class="pf-chips">
            <q-chip v-for="t in presentTypes" :key="t.key" clickable dense size="md"
                    :outline="!activeTypes.includes(t.key)"
                    :style="activeTypes.includes(t.key) ? { background: t.color, color: '#fff' } : { color: t.color }"
                    @click="toggleType(t.key)">
              <q-icon :name="t.icon" size="16px" class="q-mr-xs" />{{ t.name }}
            </q-chip>
            <q-chip v-if="poiCount" clickable dense size="md" :outline="!showPois"
                    :style="showPois ? { background: '${ACCENT}', color: '#fff' } : { color: '${ACCENT}' }"
                    @click="showPois = !showPois">
              <q-icon name="place" size="16px" class="q-mr-xs" />POIs
            </q-chip>
            <q-chip v-if="photosUrl" clickable dense size="md" :outline="!showPhotos"
                    :style="showPhotos ? { background: '#1f2937', color: '#fff' } : { color: '#1f2937' }"
                    @click="showPhotos = !showPhotos" class="pf-photos-chip">
              <q-icon name="photo_camera" size="16px" class="q-mr-xs" />Fotos<span v-if="showPhotos && photoCount != null">&nbsp;· {{ photoCount }}</span>
              <q-tooltip>Immich-Fotos der sichtbaren Touren</q-tooltip>
            </q-chip>
          </div>
        </div>

        <div class="pf-filter-block">
          <div class="pf-filter-label">Länge <span>{{ distRange.min }}–{{ distRange.max }} km</span></div>
          <q-range v-model="distRange" :min="0" :max="distMax" :step="distStep" dense color="primary" class="pf-range" />
        </div>
        <div class="pf-filter-block">
          <div class="pf-filter-label">Dauer <span>{{ durRange.min }}–{{ durRange.max }} h</span></div>
          <q-range v-model="durRange" :min="0" :max="durMax" :step="0.5" dense color="primary" class="pf-range" />
        </div>

        <q-virtual-scroll class="pf-list" :items="filteredList" :virtual-scroll-item-size="52" separator v-slot="{ item }">
          <q-item :key="item.id" clickable dense :active="item.id === selectedId" active-class="pf-list-active"
                  @click="selectItem(item.id, true)" @dblclick="$emit('open', { id: item.id })">
            <q-item-section avatar class="pf-list-avatar">
              <q-icon :name="item.icon" :style="{ color: item.color }" size="20px" />
            </q-item-section>
            <q-item-section>
              <q-item-label lines="1">{{ item.name || 'Ohne Titel' }}</q-item-label>
              <q-item-label caption lines="1">{{ item.caption }}</q-item-label>
            </q-item-section>
          </q-item>
        </q-virtual-scroll>
      </div>
    </div>

    <div v-if="selected" class="pf-info">
      <div class="pf-info-head">
        <q-icon :name="selected.icon" :style="{ color: selected.color }" size="22px" />
        <div class="pf-info-title">{{ selected.name || 'Ohne Titel' }}</div>
        <q-btn flat round dense icon="close" size="sm" @click="selectItem(null)" aria-label="Schließen" />
      </div>
      <div class="pf-info-meta">{{ selected.caption }}</div>
      <q-btn color="primary" no-caps unelevated size="sm" icon="open_in_full" label="Details"
             @click="$emit('open', { id: selected.id })" />
    </div>
  </div>`,

  props: {
    mapConfig: Object, // {basemap, dem}: see app/maps.py
    dataUrl: { type: String, default: "/api/overview" },
    cacheKey: String,
    photosUrl: { type: String, default: "" }, // set if the user has Immich connected
  },

  emits: ["select", "open", "loaded", "save-filter"],

  data() {
    return {
      loading: true,
      basemapMissing: false,
      hasDem: false,
      prefs: { threeD: false, relief: false, exaggeration: 1.5, heat: false },
      panelOpen: window.innerWidth >= 800,
      total: 0,
      poiCount: 0,
      hiddenCount: 0,
      filteredCount: 0,
      filteredList: [],
      types: [],
      presentTypes: [],
      activeTypes: [],
      showPois: true,
      text: "",
      months: [],
      histogram: [],
      dateRange: { min: 0, max: 0 },
      distMax: 100,
      distStep: 1,
      distRange: { min: 0, max: 100 },
      durMax: 10,
      durRange: { min: 0, max: 10 },
      selectedId: null,
      selected: null,
      showPhotos: false,
      photoCount: null,
    };
  },

  computed: {
    dateLabel() {
      if (!this.months.length) return "";
      return `${monthLabel(this.months[this.dateRange.min])} – ${monthLabel(this.months[this.dateRange.max])}`;
    },
    filterActive() {
      return (
        !!this.text ||
        this.activeTypes.length !== this.presentTypes.length ||
        !this.showPois ||
        this.dateRange.min > 0 || this.dateRange.max < this.months.length - 1 ||
        this.distRange.min > 0 || this.distRange.max < this.distMax ||
        this.durRange.min > 0 || this.durRange.max < this.durMax
      );
    },
  },

  watch: {
    text() { this.scheduleFilter(); },
    activeTypes() { this.scheduleFilter(); },
    showPois() { this.scheduleFilter(); },
    dateRange() { this.scheduleFilter(); },
    distRange() { this.scheduleFilter(); },
    durRange() { this.scheduleFilter(); },
    showPhotos(on) {
      try {
        localStorage.setItem(`pf-photos-${this.cacheKey}`, on ? "1" : "0");
      } catch (e) {
        /* per-viewer convenience only */
      }
      if (on && !this.photos) this.loadPhotos();
      else this.updatePhotos();
    },
  },

  async mounted() {
    // non-reactive stores: thousands of items must not become Vue proxies
    this.items = new Map(); // id -> {id, kind, type, start, dist, dur, moving, asc, name, geom, lon, lat, icon}
    this.bboxes = new Map();
    this.rev = 0;
    this.scope = "";
    this.symbols = {};
    this.entries = new Map(); // id -> list entry, built once per data change
    this.photos = null; // Map photo id -> {lon, lat, items: [item ids]}, loaded on demand
    this.visibleIds = new Set();
    this.coords = new Map(); // track id -> [[lon, lat], ...] (the features' own arrays)
    this.heatSamples = new Map(); // track id -> [[lon, lat], ...] every heatSpacing metres
    this.heatSpacing = HEAT_MIN_SPACING_M;
    // data (IndexedDB + delta request) loads while the map and its style initialize
    const dataPromise = this.fetchData();
    this.prefs = loadPrefs(`pf-map-${this.cacheKey}`, this.prefs);
    const { style, ok } = await loadStyle(this.mapConfig);
    this.basemapMissing = !ok;
    const view = this.savedView();
    this.map = new maplibregl.Map({
      container: this.$refs.map,
      style,
      center: view?.center ?? [10.5, 47.8],
      zoom: view?.zoom ?? 6,
      attributionControl: { compact: true },
      dragRotate: false, // only in 3D (setTerrain enables it)
      maxPitch: 75,
    });
    this.map.touchZoomRotate.disableRotation();
    this.map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
    this.map.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "bottom-left");
    this.map.on("styleimagemissing", (e) => this.addPoiImage(e.id));
    this.map.on("moveend", () => this.saveView());
    this.resizeObserver = new ResizeObserver(() => this.map.resize());
    this.resizeObserver.observe(this.$el);
    await new Promise((resolve) => (this.map.loaded() ? resolve() : this.map.once("load", resolve)));
    this.addLayers();
    this.addPhotoLayers();
    this.addHeatLayers();
    this.bindEvents();
    this.hasDem = await addDem(this.map, this.mapConfig?.dem).catch((e) => {
      console.warn("No elevation model", e);
      return false;
    });
    if (this.hasDem) {
      setRelief(this.map, this.prefs.relief, "tracks-casing");
      if (this.prefs.threeD) setTerrain(this.map, true, this.prefs.exaggeration);
    }
    await this.load(!view, dataPromise);
    try {
      if (this.photosUrl && localStorage.getItem(`pf-photos-${this.cacheKey}`) === "1") this.showPhotos = true;
    } catch (e) {
      /* storage blocked: the layer just starts hidden */
    }
  },

  unmounted() {
    this.resizeObserver?.disconnect();
    this.map?.remove();
  },

  methods: {
    // ------------------------------------------------------------ data

    // Returns {cached, data}: the IndexedDB copy (first call only) and the server delta/full set.
    async fetchData() {
      let cached;
      if (this.items.size === 0 && this.cacheKey) {
        cached = await cacheGet(this.cacheKey);
        if (!cached || cached.v !== 3) cached = undefined;
      }
      const since = cached ? cached.rev : this.rev;
      const scope = cached ? cached.scope : this.scope;
      try {
        const res = await fetch(`${this.dataUrl}?since=${since || 0}&scope=${scope || ""}`, { credentials: "same-origin" });
        if (res.status === 401) {
          window.location.href = "/login";
          return { cached };
        }
        return { cached, data: res.ok ? await res.json() : null };
      } catch (e) {
        console.error("Loading overview failed", e);
        return { cached };
      }
    },

    async load(fitAll = false, pending = null) {
      try {
        const { cached, data } = await (pending ?? this.fetchData());
        if (cached) {
          this.types = cached.types;
          this.symbols = cached.symbols;
          for (const row of cached.items) this.items.set(row.id, row);
          this.rev = cached.rev;
          this.scope = cached.scope;
        }
        if (data) this.apply(data);
        if (cached || data) this.rebuild(fitAll && !(cached && this.savedView()));
        if (data && this.cacheKey && (data.items.length || data.deleted.length || !cached)) {
          cachePut(this.cacheKey, {
            v: 3, rev: this.rev, scope: this.scope, types: this.types, symbols: this.symbols,
            items: [...this.items.values()],
          });
        }
      } finally {
        this.loading = false;
        this.$emit("loaded", { total: this.total });
      }
    },

    apply(data) {
      if (data.full) this.items.clear();
      const f = data.fields;
      for (const row of data.items) {
        const item = {};
        for (let i = 0; i < f.length; i++) item[f[i]] = row[i];
        this.items.set(item.id, item);
      }
      for (const id of data.deleted || []) this.items.delete(id);
      this.types = data.types;
      this.symbols = data.symbols || {};
      this.rev = data.rev;
      this.scope = data.scope;
    },

    async refresh() {
      await this.load(false);
      if (this.photos) await this.loadPhotos();
    },

    // ------------------------------------------------------------ display modes

    toggle(key) {
      this.prefs[key] = !this.prefs[key];
      savePrefs(`pf-map-${this.cacheKey}`, this.prefs);
      if (key === "threeD") setTerrain(this.map, this.prefs.threeD, this.prefs.exaggeration);
      else if (key === "relief") setRelief(this.map, this.prefs.relief, "tracks-casing");
      else if (key === "heat") this.applyHeat();
    },

    applyExaggeration() {
      savePrefs(`pf-map-${this.cacheKey}`, this.prefs);
      if (this.prefs.threeD) this.map.setTerrain({ source: "dem", exaggeration: this.prefs.exaggeration });
    },

    addHeatLayers() {
      this.map.addSource("heat", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
      // zoomed out: density; zoomed in: the tracks themselves as glowing lines
      this.map.addLayer({
        id: "heat", type: "heatmap", source: "heat", maxzoom: 15,
        layout: { visibility: "none" },
        paint: {
          // many tracks share each pixel when zoomed out: low intensity there, more when zoomed in
          "heatmap-radius": ["interpolate", ["linear"], ["zoom"], 4, 2, 8, 5, 11, 12, 13, 22],
          "heatmap-intensity": ["interpolate", ["linear"], ["zoom"], 4, 0.02, 7, 0.06, 10, 0.25, 13, 0.8],
          "heatmap-opacity": ["interpolate", ["linear"], ["zoom"], 10.5, 0.9, 12.5, 0],
          "heatmap-color": ["interpolate", ["linear"], ["heatmap-density"],
            0, "rgba(253, 230, 138, 0)", 0.1, "rgba(253, 230, 138, 0.55)", 0.3, "#FBBF24",
            0.55, "#F97316", 0.8, "#DC2626", 1, "#7F1D1D"],
        },
      }, "tracks-casing");
      this.map.addLayer({
        id: "heat-lines", type: "line", source: "items", minzoom: 9,
        filter: ["==", ["get", "kind"], "track"],
        layout: { visibility: "none", "line-cap": "round", "line-join": "round" },
        paint: {
          "line-color": "#EA580C",
          "line-width": ["interpolate", ["linear"], ["zoom"], 9, 1.5, 15, 4],
          "line-opacity": ["interpolate", ["linear"], ["zoom"], 9, 0, 11.5, 0.4],
          "line-blur": 0.5,
        },
      }, "tracks-casing");
    },

    // heat on: tracks give way to heatmap + glow lines; points follow the current filter
    applyHeat() {
      if (!this.map?.getLayer("heat")) return;
      const on = this.prefs.heat;
      for (const id of ["heat", "heat-lines"]) this.map.setLayoutProperty(id, "visibility", on ? "visible" : "none");
      for (const id of ["tracks-casing", "tracks-hover", ...PATTERNS.map((p) => `tracks-${p}`)]) {
        this.map.setLayoutProperty(id, "visibility", on ? "none" : "visible");
      }
      if (!on) return;
      // one MultiPoint per track instead of a feature per point: little memory, and the
      // tiling worker can still skip tracks outside a tile by their bbox
      const features = [];
      for (const id of this.visibleIds) {
        const coords = this.coords.get(id);
        if (!coords) continue;
        let pts = this.heatSamples.get(id);
        if (!pts) {
          pts = samplePoints(coords, this.heatSpacing, []);
          this.heatSamples.set(id, pts);
        }
        features.push({ type: "Feature", geometry: { type: "MultiPoint", coordinates: pts }, properties: {} });
      }
      this.map.getSource("heat").setData({ type: "FeatureCollection", features });
    },

    // ------------------------------------------------------------ photos (Immich)

    async loadPhotos() {
      if (!this.photosUrl) return;
      try {
        // "no-cache" = revalidate: the ETag turns an unchanged layer into a 304
        const res = await fetch(this.photosUrl, { credentials: "same-origin", cache: "no-cache" });
        if (!res.ok) throw new Error(res.statusText);
        const data = await res.json();
        const photos = new Map();
        for (const [id, lon, lat, item] of data.photos) {
          const p = photos.get(id);
          if (p) p.items.push(item);
          else photos.set(id, { lon, lat, items: [item] });
        }
        this.photos = photos;
      } catch (e) {
        console.warn("Loading photos failed", e);
        this.photos = this.photos || new Map();
      }
      this.updatePhotos();
    },

    async reloadPhotos() {
      if (this.photos) await this.loadPhotos();
    },

    // a photo is shown if one of its tours passes the current filter (same logic as the list)
    updatePhotos() {
      const source = this.map?.getSource("photos");
      if (!source) return;
      const on = this.showPhotos && this.photos;
      for (const id of ["photos-cluster", "photos-point"]) {
        this.map.setLayoutProperty(id, "visibility", on ? "visible" : "none");
      }
      if (!on) {
        this.photoCount = null;
        return;
      }
      const features = [];
      for (const [id, p] of this.photos) {
        const item = p.items.find((i) => this.visibleIds.has(i));
        if (item === undefined) continue;
        features.push({ type: "Feature", geometry: { type: "Point", coordinates: [p.lon, p.lat] },
                        properties: { id, item } });
      }
      source.setData({ type: "FeatureCollection", features });
      this.photoCount = features.length;
    },

    photoPopup(feature) {
      this.popup?.remove();
      const { id, item } = feature.properties;
      const it = this.items.get(item);
      const box = document.createElement("div");
      box.className = "pf-photo-popup";
      const img = document.createElement("img");
      img.src = `/api/immich/thumb/${Number(id)}`;
      img.alt = "";
      const title = document.createElement("div");
      title.className = "pf-photo-popup-title";
      title.textContent = it ? it.name || "Ohne Titel" : "";
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = "Tour öffnen";
      const open = () => {
        this.popup?.remove();
        this.$emit("open", { id: item });
      };
      img.addEventListener("click", open);
      button.addEventListener("click", open);
      box.append(img, title, button);
      this.popup = new maplibregl.Popup({ closeButton: true, maxWidth: "220px", offset: 14 })
        .setLngLat(feature.geometry.coordinates)
        .setDOMContent(box)
        .addTo(this.map);
      this.selectItem(item);
    },

    glyph(symbol) {
      return (symbol && this.symbols[symbol]) || "place";
    },

    // serializable filter for smart folders (absolute dates, so it stays stable)
    filterState() {
      const f = this.currentFilter();
      return {
        text: f.text || "", types: f.types, from: f.from, to: f.to,
        distMin: f.distMin, distMax: f.distMax, durMin: f.durMin, durMax: f.durMax, pois: this.showPois,
      };
    },

    saveFilter() {
      this.$emit("save-filter", { filter: this.filterState() });
    },

    setFilterState(f) {
      this.text = f.text || "";
      this.activeTypes = f.types ? this.presentTypes.map((t) => t.key).filter((k) => f.types.includes(k))
        : this.presentTypes.map((t) => t.key);
      this.showPois = f.pois !== false;
      const monthOf = (ts) => monthIndex(ts);
      if (f.from != null && this.months.length) {
        const lo = this.months.findIndex((m) => m >= monthOf(f.from));
        const hiMonth = monthOf(f.to - 1);
        let hi = this.months.length - 1;
        while (hi > 0 && this.months[hi] > hiMonth) hi--;
        this.dateRange = { min: Math.max(0, lo), max: Math.max(Math.max(0, lo), hi) };
      } else {
        this.dateRange = { min: 0, max: Math.max(0, this.months.length - 1) };
      }
      this.distRange = { min: f.distMin ?? 0, max: Math.min(f.distMax ?? this.distMax, this.distMax) };
      this.durRange = { min: f.durMin ?? 0, max: Math.min(f.durMax ?? this.durMax, this.durMax) };
      this.panelOpen = true;
      this.scheduleFilter();
    },

    typeInfo(key) {
      return this.types.find((t) => t.key === key) || { key: "other", name: "Sonstiges", color: "#475569", icon: "route" };
    },

    rebuild(fitAll) {
      const features = [];
      const months = new Map();
      const presentTypes = new Set();
      let maxDist = 0, maxDur = 0, pois = 0, hidden = 0;
      this.bboxes.clear();
      this.entries.clear();
      this.coords.clear();
      this.heatSamples.clear();
      let totalM = 0;
      for (const it of this.items.values()) {
        if (it.dup) continue; // GPX copy of a Garmin activity: the FIT is shown instead
        if (it.hidden) {
          hidden++;
          continue; // hidden stays in the tree (greyed), but not on the map or in the list
        }
        const search = (it.name || "").toLowerCase();
        this.entries.set(it.id, this.listEntry(it));
        if (it.kind === "poi") {
          pois++;
          features.push({
            type: "Feature", id: it.id,
            geometry: { type: "Point", coordinates: [it.lon, it.lat] },
            properties: { id: it.id, kind: "poi", icon: this.glyph(it.icon), color: it.color || ACCENT, search },
          });
          this.bboxes.set(it.id, [it.lon, it.lat, it.lon, it.lat]);
          continue;
        }
        if (!it.geom) continue;
        const coords = decodePolyline(it.geom);
        this.coords.set(it.id, coords);
        totalM += it.dist ?? 0;
        let minX = 180, minY = 90, maxX = -180, maxY = -90;
        for (const [x, y] of coords) {
          if (x < minX) minX = x; if (x > maxX) maxX = x;
          if (y < minY) minY = y; if (y > maxY) maxY = y;
        }
        this.bboxes.set(it.id, [minX, minY, maxX, maxY]);
        const t = this.typeInfo(it.type);
        presentTypes.add(t.key);
        features.push({
          type: "Feature", id: it.id,
          geometry: { type: "LineString", coordinates: coords },
          properties: {
            id: it.id, kind: "track", type: t.key, color: it.color || t.color, pattern: it.pattern || "solid",
            start: it.start ?? -1, dist: (it.dist ?? 0) / 1000, dur: (it.dur ?? -3600) / 3600, search,
          },
        });
        if (it.start != null) {
          const m = monthIndex(it.start);
          months.set(m, (months.get(m) || 0) + 1);
        }
        maxDist = Math.max(maxDist, (it.dist ?? 0) / 1000);
        maxDur = Math.max(maxDur, (it.dur ?? 0) / 3600);
      }
      this.map.getSource("items").setData({ type: "FeatureCollection", features });
      this.heatSpacing = Math.max(HEAT_MIN_SPACING_M, totalM / HEAT_MAX_POINTS);

      // filter domains; keep the user's current selection where it still fits
      const monthKeys = [...months.keys()];
      const first = monthKeys.length ? Math.min(...monthKeys) : 0;
      const last = monthKeys.length ? Math.max(...monthKeys) : 0;
      const oldMonths = this.months, oldRange = this.dateRange;
      const wasFullDate = !oldMonths.length || (oldRange.min === 0 && oldRange.max === oldMonths.length - 1);
      this.months = monthKeys.length ? Array.from({ length: last - first + 1 }, (_, i) => first + i) : [];
      const maxCount = Math.max(1, ...months.values());
      this.histogram = this.months.map((m) => ({ h: months.has(m) ? 2 + (28 * months.get(m)) / maxCount : 0 }));
      if (wasFullDate) this.dateRange = { min: 0, max: Math.max(0, this.months.length - 1) };
      else {
        const lo = Math.max(0, this.months.indexOf(oldMonths[oldRange.min]));
        const hi = this.months.indexOf(oldMonths[oldRange.max]);
        this.dateRange = { min: lo, max: hi < 0 ? this.months.length - 1 : hi };
      }

      const newDistMax = niceMax(maxDist);
      if (this.distRange.max === this.distMax) this.distRange = { min: this.distRange.min, max: newDistMax };
      this.distMax = newDistMax;
      this.distStep = newDistMax > 100 ? 5 : 1;
      const newDurMax = Math.max(1, Math.ceil(maxDur));
      if (this.durRange.max === this.durMax) this.durRange = { min: this.durRange.min, max: newDurMax };
      this.durMax = newDurMax;

      const oldPresent = new Set(this.presentTypes.map((t) => t.key));
      this.presentTypes = this.types.filter((t) => presentTypes.has(t.key));
      const newlyPresent = this.presentTypes.map((t) => t.key).filter((k) => !oldPresent.has(k));
      this.activeTypes = [...this.activeTypes.filter((k) => presentTypes.has(k)), ...newlyPresent];
      this.total = features.length;
      this.hiddenCount = hidden;
      this.poiCount = pois;
      this.applyFilter();
      if (fitAll && this.bboxes.size) this.fitAll();
      if (this.selectedId && !this.items.has(this.selectedId)) this.selectItem(null);
    },

    // ------------------------------------------------------------ filter

    scheduleFilter() {
      if (this.filterFrame) return;
      this.filterFrame = requestAnimationFrame(() => {
        this.filterFrame = null;
        this.applyFilter();
      });
    },

    currentFilter() {
      const full = this.months.length === 0 ||
        (this.dateRange.min === 0 && this.dateRange.max === this.months.length - 1);
      const from = full ? null : Date.UTC(Math.floor(this.months[this.dateRange.min] / 12), this.months[this.dateRange.min] % 12, 1) / 1000;
      const toMonth = this.months[this.dateRange.max] + 1;
      const to = full ? null : Date.UTC(Math.floor(toMonth / 12), toMonth % 12, 1) / 1000;
      return {
        text: (this.text || "").trim().toLowerCase(),
        types: this.activeTypes.length === this.presentTypes.length ? null : this.activeTypes,
        from, to,
        distMin: this.distRange.min > 0 ? this.distRange.min : null,
        distMax: this.distRange.max < this.distMax ? this.distRange.max : null,
        durMin: this.durRange.min > 0 ? this.durRange.min : null,
        durMax: this.durRange.max < this.durMax ? this.durRange.max : null,
      };
    },

    applyFilter() {
      if (!this.map?.getLayer("tracks-solid")) return;
      const f = this.currentFilter();
      const track = ["all"];
      if (f.text) track.push(["in", f.text, ["get", "search"]]);
      if (f.types) track.push(["in", ["get", "type"], ["literal", f.types]]);
      if (f.from != null) track.push([">=", ["get", "start"], f.from], ["<", ["get", "start"], f.to]);
      if (f.distMin != null) track.push([">=", ["get", "dist"], f.distMin]);
      if (f.distMax != null) track.push(["<=", ["get", "dist"], f.distMax]);
      if (f.durMin != null || f.durMax != null) track.push([">=", ["get", "dur"], 0]);
      if (f.durMin != null) track.push([">=", ["get", "dur"], f.durMin]);
      if (f.durMax != null) track.push(["<=", ["get", "dur"], f.durMax]);
      const poi = ["all", ["==", ["get", "kind"], "poi"], this.showPois];
      if (f.text) poi.push(["in", f.text, ["get", "search"]]);
      const trackFilter = ["all", ["==", ["get", "kind"], "track"], track];
      for (const id of ["tracks-casing", "tracks-hover"]) this.map.setFilter(id, trackFilter);
      for (const p of PATTERNS) {
        this.map.setFilter(`tracks-${p}`, ["all", trackFilter, ["==", ["get", "pattern"], p]]);
      }
      for (const id of ["pois-dot", "pois-icon"]) this.map.setFilter(id, poi);

      // same predicate for the list (the map evaluates its expression on the GPU side)
      const list = [];
      for (const it of this.items.values()) {
        if (!it.hidden && !it.dup && this.matches(it, f)) list.push(this.entries.get(it.id));
      }
      list.sort((a, b) => (b.start ?? -Infinity) - (a.start ?? -Infinity));
      this.filteredList = Object.freeze(list);
      this.filteredCount = list.length;
      this.visibleIds = new Set(list.map((e) => e.id));
      if (this.showPhotos && this.photos) this.updatePhotos();
      this.map.setFilter("heat-lines", trackFilter);
      if (this.prefs.heat) this.applyHeat();
    },

    matches(it, f) {
      const name = (it.name || "").toLowerCase();
      if (f.text && !name.includes(f.text)) return false;
      if (it.kind === "poi") return this.showPois;
      if (!it.geom) return false;
      if (f.types && !f.types.includes(this.typeInfo(it.type).key)) return false;
      if (f.from != null && (it.start == null || it.start < f.from || it.start >= f.to)) return false;
      const km = (it.dist ?? 0) / 1000, h = (it.dur ?? -3600) / 3600;
      if (f.distMin != null && km < f.distMin) return false;
      if (f.distMax != null && km > f.distMax) return false;
      if ((f.durMin != null || f.durMax != null) && h < 0) return false;
      if (f.durMin != null && h < f.durMin) return false;
      if (f.durMax != null && h > f.durMax) return false;
      return true;
    },

    listEntry(it) {
      const owner = it.owner ? ` · von ${it.owner}` : "";
      if (it.kind === "poi") {
        return { id: it.id, name: it.name, start: null, icon: this.glyph(it.icon), color: it.color || ACCENT,
                 caption: `POI${owner}` };
      }
      const t = this.typeInfo(it.type);
      const parts = [formatDate(it.start), `${((it.dist ?? 0) / 1000).toFixed(1)} km`];
      if (it.dur != null) parts.push(formatDuration(it.dur));
      if (it.asc) parts.push(`${it.asc} hm`);
      return { id: it.id, name: it.name, start: it.start, icon: t.icon, color: it.color || t.color,
               caption: parts.join(" · ") + owner };
    },

    resetFilters() {
      this.text = "";
      this.activeTypes = this.presentTypes.map((t) => t.key);
      this.showPois = true;
      this.dateRange = { min: 0, max: Math.max(0, this.months.length - 1) };
      this.distRange = { min: 0, max: this.distMax };
      this.durRange = { min: 0, max: this.durMax };
    },

    toggleType(key) {
      this.activeTypes = this.activeTypes.includes(key)
        ? this.activeTypes.filter((k) => k !== key)
        : [...this.activeTypes, key];
    },

    // ------------------------------------------------------------ map

    addLayers() {
      this.map.addSource("items", { type: "geojson", data: { type: "FeatureCollection", features: [] }, promoteId: "id" });
      // "zoom" may only appear at the top of an interpolate, so each width is its own ramp
      const width = (extra = 0) => ["interpolate", ["linear"], ["zoom"], 5, 1.4 + extra, 10, 2.6 + extra, 14, 4 + extra];
      this.map.addLayer({
        id: "tracks-casing", type: "line", source: "items",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": "#ffffff", "line-width": width(2), "line-opacity": 0.7 },
      });
      // one layer per pattern: line-dasharray is not reliably data-driven (see CLAUDE.md)
      for (const p of PATTERNS) {
        const paint = { "line-color": ["get", "color"], "line-width": width(), "line-opacity": 0.9 };
        if (p !== "solid") paint["line-dasharray"] = DASHES[p];
        this.map.addLayer({
          id: `tracks-${p}`, type: "line", source: "items",
          layout: { "line-cap": p === "dot" ? "round" : "butt", "line-join": "round" }, paint,
        });
      }
      this.map.addLayer({
        id: "tracks-hover", type: "line", source: "items",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: {
          "line-color": ["get", "color"],
          "line-width": width(3),
          "line-opacity": ["case", ["boolean", ["feature-state", "hover"], false], 0.55, 0],
        },
      });
      this.map.addLayer({
        id: "tracks-selected", type: "line", source: "items",
        filter: ["==", ["get", "id"], -1],
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": "#1f2937", "line-width": width(4) },
      });
      this.map.addLayer({
        id: "tracks-selected-inner", type: "line", source: "items",
        filter: ["==", ["get", "id"], -1],
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": ["get", "color"], "line-width": width(1) },
      });
      this.map.addLayer({
        id: "pois-dot", type: "circle", source: "items", maxzoom: 11,
        filter: ["==", ["get", "kind"], "poi"],
        paint: {
          "circle-radius": ["interpolate", ["linear"], ["zoom"], 5, 1.5, 9, 3, 11, 4.5],
          "circle-color": "#ffffff", "circle-stroke-color": ["get", "color"],
          "circle-stroke-width": ["interpolate", ["linear"], ["zoom"], 5, 1, 11, 2],
        },
      });
      this.map.addLayer({
        id: "pois-icon", type: "symbol", source: "items", minzoom: 11,
        filter: ["==", ["get", "kind"], "poi"],
        layout: {
          "icon-image": ["concat", "poi-", ["get", "icon"], "-", ["get", "color"]],
          "icon-allow-overlap": true, "icon-size": 0.9,
        },
      });
    },

    addPhotoLayers() {
      this.map.addSource("photos", {
        type: "geojson", data: { type: "FeatureCollection", features: [] },
        cluster: true, clusterRadius: 44, clusterMaxZoom: 15,
      });
      this.map.addLayer({
        id: "photos-cluster", type: "symbol", source: "photos", filter: ["has", "point_count"],
        layout: {
          visibility: "none",
          "icon-image": ["concat", "pcount-",
            ["case", [">", ["get", "point_count"], 99], "99+", ["to-string", ["get", "point_count"]]]],
          "icon-allow-overlap": true,
        },
      });
      this.map.addLayer({
        id: "photos-point", type: "symbol", source: "photos", filter: ["!", ["has", "point_count"]],
        layout: { visibility: "none", "icon-image": "poi-photo_camera-#1f2937", "icon-allow-overlap": true, "icon-size": 0.8 },
      });
    },

    async addPoiImage(id) {
      if (id.startsWith("pcount-")) {
        if (!this.map.hasImage(id)) {
          const { image, pixelRatio } = countImage(id.slice(7));
          this.map.addImage(id, image, { pixelRatio });
        }
        return;
      }
      if (!id.startsWith("poi-") || this.map.hasImage(id)) return;
      const [glyph, color] = id.slice(4).split("-");
      const { image, pixelRatio } = await poiImage(glyph, color);
      if (!this.map.hasImage(id)) this.map.addImage(id, image, { pixelRatio });
    },

    bindEvents() {
      const layers = [...PATTERNS.map((p) => `tracks-${p}`), "pois-dot", "pois-icon"];
      let hovered = null;
      const featureAt = (point) => {
        const r = 6;
        const hits = this.map.queryRenderedFeatures([[point.x - r, point.y - r], [point.x + r, point.y + r]], { layers });
        return hits.find((h) => h.properties.kind === "poi") || hits[0];
      };
      const photoAt = (point) => {
        if (!this.showPhotos) return null;
        const r = 10;
        const hits = this.map.queryRenderedFeatures([[point.x - r, point.y - r], [point.x + r, point.y + r]],
                                                    { layers: ["photos-cluster", "photos-point"] });
        return hits[0] || null;
      };
      this.map.on("mousemove", (e) => {
        const hit = featureAt(e.point);
        const id = hit ? hit.properties.id : null;
        if (photoAt(e.point)) {
          this.map.getCanvas().style.cursor = "pointer";
          return;
        }
        if (id === hovered) return;
        if (hovered != null) this.map.setFeatureState({ source: "items", id: hovered }, { hover: false });
        hovered = id;
        if (id != null) this.map.setFeatureState({ source: "items", id }, { hover: true });
        this.map.getCanvas().style.cursor = id != null ? "pointer" : "";
      });
      this.map.on("click", async (e) => {
        const photo = photoAt(e.point);
        if (photo && photo.properties.cluster_id != null) {
          const zoom = await this.map.getSource("photos").getClusterExpansionZoom(photo.properties.cluster_id);
          this.map.easeTo({ center: photo.geometry.coordinates, zoom });
          return;
        }
        if (photo) {
          this.photoPopup(photo);
          return;
        }
        const hit = featureAt(e.point);
        this.selectItem(hit ? hit.properties.id : null);
      });
      this.map.on("dblclick", (e) => {
        const hit = featureAt(e.point);
        if (hit) {
          e.preventDefault();
          this.$emit("open", { id: hit.properties.id });
        }
      });
    },

    selectItem(id, fly = false) {
      this.selectedId = id;
      const it = id != null ? this.items.get(id) : null;
      this.selected = it ? this.listEntry(it) : null;
      const filter = ["==", ["get", "id"], it && it.kind === "track" ? id : -1];
      this.map.setFilter("tracks-selected", filter);
      this.map.setFilter("tracks-selected-inner", filter);
      if (it && fly) this.flyToItem(id);
      if (it && window.innerWidth < 800 && fly) this.panelOpen = false;
      this.$emit("select", { id: it ? id : null });
    },

    flyToItem(id) {
      const b = this.bboxes.get(id);
      if (!b) return;
      if (b[0] === b[2] && b[1] === b[3]) {
        this.map.flyTo({ center: [b[0], b[1]], zoom: Math.max(this.map.getZoom(), 14) });
      } else {
        this.map.fitBounds([[b[0], b[1]], [b[2], b[3]]], { padding: this.fitPadding(), maxZoom: 15 });
      }
    },

    select(id) {
      this.selectItem(id, true);
    },

    fitAll() {
      let minX = 180, minY = 90, maxX = -180, maxY = -90;
      for (const b of this.bboxes.values()) {
        minX = Math.min(minX, b[0]); minY = Math.min(minY, b[1]);
        maxX = Math.max(maxX, b[2]); maxY = Math.max(maxY, b[3]);
      }
      if (minX <= maxX) this.map.fitBounds([[minX, minY], [maxX, maxY]], { padding: this.fitPadding(), maxZoom: 13, duration: 0 });
    },

    fitPadding() {
      const wide = window.innerWidth >= 800 && this.panelOpen;
      return { top: 40, bottom: 40, left: wide ? 380 : 30, right: 40 };
    },

    savedView() {
      try {
        const v = JSON.parse(localStorage.getItem(`pf-view-${this.cacheKey}`) || "null");
        return v && Array.isArray(v.center) ? v : null;
      } catch (e) {
        return null;
      }
    },

    saveView() {
      try {
        const c = this.map.getCenter();
        localStorage.setItem(`pf-view-${this.cacheKey}`, JSON.stringify({ center: [c.lng, c.lat], zoom: this.map.getZoom() }));
      } catch (e) {
        /* per-viewer convenience only */
      }
    },
  },
};
