// Admin: map of BRouter's 5°x5° rd5 tiles for the route planner (docs/ROUTING.md §3.2).
// Tapping a tile toggles it (event "toggle" {name}); Python sends only names and states.
import * as maplibregl from "/static/vendor/maplibre/maplibre-gl.mjs";
import { darkBasemap, loadStyle } from "/static/js/pathifier_style.js";
import { palette, onThemeChange } from "/static/js/pathifier_theme.js";
import { DEC, tr, tpl } from "/static/js/pathifier_i18n.js";

const EMPTY = { type: "FeatureCollection", features: [] };
// validated type palette (no violet): loading = amber, error = red
const LOADING = "#EDA100";
const ERROR = "#E34948";

// "E10_N45" -> [lon, lat] of the south-west corner
export function tileCorner(name) {
  const m = /^([EW])(\d+)_([NS])(\d+)$/.exec(name);
  if (!m) return null;
  return [(m[1] === "W" ? -1 : 1) * +m[2], (m[3] === "S" ? -1 : 1) * +m[4]];
}

export function tileName(lon, lat) {
  const x = Math.floor(lon / 5) * 5, y = Math.floor(lat / 5) * 5;
  return `${x < 0 ? "W" : "E"}${Math.abs(x)}_${y < 0 ? "S" : "N"}${Math.abs(y)}`;
}

function fmtSize(bytes) {
  if (bytes == null) return "";
  return bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1).replace(".", DEC)} GB` : `${Math.round(bytes / 1e6)} MB`;
}

export default {
  template: tpl(`
  <div class="pf-group-map pf-regions-map">
    <div ref="map" style="position:absolute; inset:0"></div>
    <div v-if="hover" class="pf-pick-hint">{{ hover }}</div>
  </div>`),

  props: {
    mapConfig: Object,
    available: { type: Object, default: () => ({}) }, // name -> size (brouter.de offers it)
    tiles: { type: Array, default: () => [] }, // [{name, state: loaded|selected|loading|error}]
    readonly: { type: Boolean, default: false },
  },

  emits: ["toggle"],

  data() {
    return { hover: "" };
  },

  watch: {
    available() { this.draw(); },
    tiles() { this.draw(); },
  },

  async mounted() {
    const { style } = await loadStyle(this.mapConfig);
    this.map = new maplibregl.Map({
      container: this.$refs.map, style, center: [11, 48.5], zoom: 3.6,
      attributionControl: { compact: true }, dragRotate: false, renderWorldCopies: false,
    });
    this.map.touchZoomRotate.disableRotation();
    this.map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
    this.resizeObserver = new ResizeObserver(() => this.map?.resize());
    this.resizeObserver.observe(this.$el);
    await new Promise((r) => (this.map.loaded() ? r() : this.map.once("load", r)));
    this.addLayers();
    this.draw();
    this.stopTheme = onThemeChange(() => this.paint());
    this.map.on("click", "tiles-fill", (e) => {
      const f = e.features?.[0];
      if (f && !this.readonly) this.$emit("toggle", { name: f.properties.name });
    });
    this.map.on("mousemove", "tiles-fill", (e) => {
      const p = e.features?.[0]?.properties;
      if (!p) return;
      this.map.getCanvas().style.cursor = this.readonly ? "" : "pointer";
      const state = { loaded: tr("geladen"), selected: tr("gewählt"), loading: tr("wird geladen"), error: tr("Fehler") }[p.state];
      this.hover = [p.name, fmtSize(p.size), state].filter(Boolean).join(" · ");
    });
    this.map.on("mouseleave", "tiles-fill", () => {
      this.map.getCanvas().style.cursor = "";
      this.hover = "";
    });
  },

  unmounted() {
    this.stopTheme?.();
    this.resizeObserver?.disconnect();
    this.map?.remove();
  },

  methods: {
    addLayers() {
      this.map.addSource("tiles", { type: "geojson", data: EMPTY });
      this.map.addLayer({ id: "tiles-fill", type: "fill", source: "tiles", paint: { "fill-opacity": 1 } });
      this.map.addLayer({ id: "tiles-line", type: "line", source: "tiles", paint: { "line-width": 1 } });
      // selected but not loaded yet: dashed outline (dasharray is not data-driven: own layer)
      this.map.addLayer({ id: "tiles-pending", type: "line", source: "tiles",
        filter: ["==", ["get", "state"], "selected"], paint: { "line-width": 2, "line-dasharray": [2, 1.5] } });
      this.paint();
    },

    paint() {
      if (!this.map?.getLayer("tiles-fill")) return;
      const p = palette();
      const dark = darkBasemap(this.mapConfig);
      const color = ["match", ["get", "state"], "loaded", p.accent, "loading", LOADING, "error", ERROR,
        "selected", p.accent, dark ? "#ECE6DA" : "#26241F"];
      this.map.setPaintProperty("tiles-fill", "fill-color", color);
      this.map.setPaintProperty("tiles-fill", "fill-opacity",
        ["match", ["get", "state"], "loaded", 0.45, "loading", 0.4, "error", 0.35, "selected", 0.15, 0.02]);
      this.map.setPaintProperty("tiles-line", "line-color", color);
      this.map.setPaintProperty("tiles-line", "line-opacity",
        ["match", ["get", "state"], "none", 0.25, 0.9]);
      this.map.setPaintProperty("tiles-pending", "line-color", p.accent);
    },

    draw() {
      const src = this.map?.getSource("tiles");
      if (!src) return;
      const states = new Map(this.tiles.map((t) => [t.name, t.state]));
      const names = new Set([...Object.keys(this.available), ...states.keys()]);
      const features = [];
      for (const name of names) {
        const c = tileCorner(name);
        if (!c) continue;
        const [x, y] = c;
        features.push({
          type: "Feature",
          properties: { name, state: states.get(name) || "none", size: this.available[name] ?? null },
          geometry: { type: "Polygon", coordinates: [[[x, y], [x + 5, y], [x + 5, y + 5], [x, y + 5], [x, y]]] },
        });
      }
      src.setData({ type: "FeatureCollection", features });
    },
  },
};
