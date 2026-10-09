// Map of a group of similar tours (or of all tours on a saved segment): every member as a line,
// one in focus, and the segment A → B. Geometries come from the overview cache (IndexedDB +
// /api/overview delta), never over the websocket; Python only passes ids, colours and state.
// In "pick" mode a tap sets A or B, snapped onto the focused tour.
import * as maplibregl from "/static/vendor/maplibre/maplibre-gl.mjs";
import { OverviewStore, decodePolyline } from "/static/js/pathifier_data.js";
import {
  LAYERS_DEFAULT, applyLayers, layerMenu, loadPrefs, loadStyle, savePrefs, setupOverlays,
} from "/static/js/pathifier_style.js";
import { SPEEDS, fmtClock, sliceStreams, stateAt, timeline } from "/static/js/pathifier_sim.js";

const EMPTY = { type: "FeatureCollection", features: [] };

// local metres around a latitude: good enough for snapping within a few kilometres
function project(lat0) {
  const k = Math.cos((lat0 * Math.PI) / 180) * 111320;
  return ([lon, lat]) => [lon * k, lat * 111320];
}

// closest point on a line: {pt: [lon, lat], along: metres from the start}
function snap(coords, lonlat) {
  const P = project(lonlat[1]);
  const [px, py] = P(lonlat);
  let best = null, along = 0;
  for (let i = 0; i < coords.length - 1; i++) {
    const [ax, ay] = P(coords[i]), [bx, by] = P(coords[i + 1]);
    const dx = bx - ax, dy = by - ay, len2 = dx * dx + dy * dy;
    const t = len2 ? Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / len2)) : 0;
    const qx = ax + t * dx, qy = ay + t * dy, d = Math.hypot(px - qx, py - qy);
    if (!best || d < best.d) {
      best = { d, i, t, along: along + t * Math.sqrt(len2),
               pt: [coords[i][0] + t * (coords[i + 1][0] - coords[i][0]), coords[i][1] + t * (coords[i + 1][1] - coords[i][1])] };
    }
    along += Math.sqrt(len2);
  }
  return best;
}

// the part of a line between two snapped points
function slice(coords, a, b) {
  if (!a || !b || b.along <= a.along) return null;
  return [a.pt, ...coords.slice(a.i + 1, b.i + 1), b.pt];
}

export default {
  template: `
  <div class="pf-group-map">
    <div ref="map" style="position:absolute; inset:0"></div>
    <div class="pf-map-tools pf-map-tools--detail">${layerMenu("sm")}</div>
    <div v-if="picking" class="pf-pick-hint">{{ picking === 'a' ? 'Anfang (A) auf der Tour antippen' : 'Ende (B) antippen' }}</div>
    <div v-if="missing && !race" class="pf-pick-hint pf-pick-hint--bottom">{{ missing }} Touren noch nicht geladen</div>
    <div v-if="race && race.board.length" class="pf-race-board">
      <div v-for="(r, k) in race.board" :key="r.id" class="pf-race-row">
        <b>{{ k + 1 }}.</b><span class="pf-swatch" :style="{ background: r.color }"></span>
        <span class="pf-race-name">{{ r.name }}</span><b>{{ r.value }}</b>
      </div>
    </div>
    <div v-if="race" class="pf-sim-bar pf-race-bar">
      <q-btn round dense unelevated size="sm" color="primary" :icon="race.playing ? 'pause' : 'play_arrow'"
             @click="toggleRace" :aria-label="race.playing ? 'Pause' : 'Abspielen'" class="pf-race-play" />
      <q-slider :model-value="race.t" :min="0" :max="race.duration" :step="0" dense color="primary"
                class="pf-sim-seek" @update:model-value="seekRace" />
      <span class="pf-sim-clock">{{ race.clock }}</span>
      <q-btn-dropdown flat dense no-caps size="sm" :label="race.speed + '×'">
        <q-list dense>
          <q-item v-for="v in speeds" :key="v" clickable v-close-popup @click="race.speed = v"
                  :active="v === race.speed"><q-item-section>{{ v }}×</q-item-section></q-item>
        </q-list>
      </q-btn-dropdown>
      <q-btn flat round dense size="sm" icon="close" @click="stopRace" aria-label="Rennen beenden" class="pf-race-stop" />
    </div>
    <div v-if="raceNote" class="pf-pick-hint pf-pick-hint--bottom">{{ raceNote }}</div>
  </div>`,

  props: {
    ids: { type: Array, default: () => [] },
    colors: { type: Object, default: () => ({}) }, // id -> colour
    hiddenIds: { type: Array, default: () => [] },
    focus: { type: Number, default: null },
    segment: { type: Object, default: null }, // {a: [lat, lon], b: [lat, lon]}
    picking: { type: String, default: null }, // "a" | "b" | null
    mapConfig: Object,
    cacheKey: String,
    dataUrl: { type: String, default: "/api/overview" },
  },

  emits: ["pick", "select", "race-end"],

  data() {
    return { offer: { satellite: false, dem: false }, layers: { ...LAYERS_DEFAULT }, missing: 0,
      race: null, raceNote: "", speeds: SPEEDS };
  },

  watch: {
    // the view is fitted once; later changes (segment chosen, tours hidden) keep the user's zoom
    ids() { this.draw(!this.fitted); },
    colors() { this.draw(false); },
    hiddenIds() { this.draw(false); },
    focus() { this.draw(false); },
    segment() { this.drawSegment(); },
    picking(v) { if (this.map) this.map.getCanvas().style.cursor = v ? "crosshair" : ""; },
  },

  async mounted() {
    this.coords = new Map();
    this.store = new OverviewStore(this.dataUrl, this.cacheKey);
    const pending = this.store.fetch();
    this.layers = loadPrefs("pf-group-layers", this.layers);
    const { style } = await loadStyle(this.mapConfig);
    this.map = new maplibregl.Map({
      container: this.$refs.map, style, center: [10.5, 47.8], zoom: 6,
      attributionControl: { compact: true }, dragRotate: false,
    });
    this.map.touchZoomRotate.disableRotation();
    this.map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
    this.map.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "bottom-left");
    this.resizeObserver = new ResizeObserver(() => this.map?.resize());
    this.resizeObserver.observe(this.$el);
    await new Promise((r) => (this.map.loaded() ? r() : this.map.once("load", r)));
    this.addLayers();
    this.offer = await setupOverlays(this.map, this.mapConfig, "group-casing");
    applyLayers(this.map, this.mapConfig, this.layers);
    await this.store.load(pending);
    this.draw(true);
    this.drawSegment();
  },

  unmounted() {
    if (this.raceFrame) cancelAnimationFrame(this.raceFrame);
    this.resizeObserver?.disconnect();
    this.markers?.forEach((m) => m.remove());
    this.ends?.forEach((m) => m.remove());
    this.map?.remove();
  },

  methods: {
    setLayer(key, value) {
      this.layers = { ...this.layers, [key]: value };
      savePrefs("pf-group-layers", this.layers);
      applyLayers(this.map, this.mapConfig, this.layers);
    },

    addLayers() {
      const width = (extra = 0) => ["interpolate", ["linear"], ["zoom"], 8, 1.5 + extra, 14, 3.5 + extra];
      this.map.addSource("group", { type: "geojson", data: EMPTY });
      this.map.addSource("segment", { type: "geojson", data: EMPTY });
      this.map.addLayer({ id: "group-casing", type: "line", source: "group", filter: ["!", ["get", "hidden"]],
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": "#fff", "line-width": width(2), "line-opacity": 0.7 } });
      this.map.addLayer({ id: "group-lines", type: "line", source: "group",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": ["case", ["get", "hidden"], "#8A847A", ["get", "color"]],
                 "line-width": width(), "line-opacity": ["case", ["get", "hidden"], 0.35, 0.75] } });
      this.map.addLayer({ id: "group-focus-casing", type: "line", source: "group", filter: ["get", "focus"],
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": "#1f2937", "line-width": width(4) } });
      this.map.addLayer({ id: "group-focus", type: "line", source: "group", filter: ["get", "focus"],
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": ["get", "color"], "line-width": width(1) } });
      this.map.addLayer({ id: "segment-casing", type: "line", source: "segment",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": "#ffffff", "line-width": width(7) } });
      this.map.addLayer({ id: "segment-line", type: "line", source: "segment",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": "#E8590C", "line-width": width(3) } });
      this.map.on("click", (e) => this.onClick(e));
      this.map.on("mouseenter", "group-lines", () => { if (!this.picking) this.map.getCanvas().style.cursor = "pointer"; });
      this.map.on("mouseleave", "group-lines", () => { if (!this.picking) this.map.getCanvas().style.cursor = ""; });
    },

    line(id) {
      if (!this.coords.has(id)) {
        const it = this.store.items.get(id);
        if (!it?.geom) return null;
        this.coords.set(id, decodePolyline(it.geom));
      }
      return this.coords.get(id);
    },

    draw(fit) {
      if (!this.map?.getSource("group")) return;
      const hidden = new Set(this.hiddenIds);
      const features = [];
      let missing = 0;
      const bounds = new maplibregl.LngLatBounds();
      for (const id of this.ids) {
        const coords = this.line(id);
        if (!coords) {
          missing++;
          continue;
        }
        features.push({ type: "Feature", geometry: { type: "LineString", coordinates: coords },
          properties: { id, color: this.colors[id] || "#2F6B4F", hidden: hidden.has(id), focus: id === this.focus } });
        if (!hidden.has(id) || fit) for (const c of coords) bounds.extend(c);
      }
      this.missing = missing;
      // the focused tour on top
      features.sort((a, b) => a.properties.focus - b.properties.focus);
      this.map.getSource("group").setData({ type: "FeatureCollection", features });
      if (fit && !bounds.isEmpty()) {
        this.map.fitBounds(bounds, { padding: 40, duration: 0, maxZoom: 15 });
        this.fitted = true;
      }
      this.drawSegment();
    },

    reference() {
      return this.line(this.focus) || this.line(this.ids[0]);
    },

    // start and finish of the focused tour (the group's route)
    drawEnds() {
      this.ends?.forEach((m) => m.remove());
      this.ends = [];
      const ref = this.reference();
      if (!ref || ref.length < 2) return;
      for (const [pt, icon, cls, tip] of [[ref[0], "flag", "pf-end-start", "Start"],
                                          [ref[ref.length - 1], "sports_score", "pf-end-finish", "Ziel"]]) {
        const el = document.createElement("div");
        el.className = `pf-end-marker ${cls}`;
        el.title = tip;
        el.innerHTML = `<i class="material-icons">${icon}</i>`;
        this.ends.push(new maplibregl.Marker({ element: el, anchor: "bottom-left", offset: [-4, 2] }).setLngLat(pt).addTo(this.map));
      }
    },

    drawSegment() {
      this.drawEnds();
      if (!this.map?.getSource("segment")) return;
      this.markers?.forEach((m) => m.remove());
      this.markers = [];
      const s = this.segment;
      if (!s) {
        this.map.getSource("segment").setData(EMPTY);
        return;
      }
      for (const [key, color] of [["a", "#2F6B4F"], ["b", "#B3261E"]]) {
        if (!s[key]) continue;
        const el = document.createElement("div");
        el.className = "pf-seg-marker";
        el.style.background = color;
        el.textContent = key.toUpperCase();
        this.markers.push(new maplibregl.Marker({ element: el }).setLngLat([s[key][1], s[key][0]]).addTo(this.map));
      }
      const ref = this.reference();
      const part = ref && s.a && s.b ? slice(ref, snap(ref, [s.a[1], s.a[0]]), snap(ref, [s.b[1], s.b[0]])) : null;
      this.map.getSource("segment").setData(part ? { type: "FeatureCollection", features: [
        { type: "Feature", geometry: { type: "LineString", coordinates: part }, properties: {} }] } : EMPTY);
    },

    // ------------------------------------------------------------ race

    // entries: [{id, color, name}] - the full streams come from /api/items (HTTP, cached)
    async startRace(entries) {
      this.stopRace(false);
      this.raceNote = "Rennen wird geladen …";
      const seg = this.segment?.a && this.segment?.b ? this.segment : null;
      const loaded = await Promise.all(entries.map((e) =>
        fetch(`/api/items/${e.id}`, { credentials: "same-origin" })
          .then((r) => (r.ok ? r.json() : null)).catch(() => null)));
      const runners = [];
      let skipped = 0;
      loaded.forEach((s, k) => {
        if (!s || s.kind !== "track" || s.lat.length < 2) { skipped++; return; }
        const part = seg ? sliceStreams(s, seg.a, seg.b) : s;
        if (!part || part.lat.length < 2) { skipped++; return; }
        const tl = timeline(part);
        if (!tl.timed) { skipped++; return; } // a planned route has no pace to race with
        runners.push({ ...entries[k], tl });
      });
      if (runners.length < 1) {
        this.raceNote = "Keine der gewählten Touren hat Zeitstempel" + (seg ? " auf diesem Abschnitt." : ".");
        setTimeout(() => (this.raceNote = ""), 4000);
        return;
      }
      this.raceNote = skipped ? `${skipped} Tour(en) ohne passende Zeitdaten ausgelassen` : "";
      if (skipped) setTimeout(() => (this.raceNote = ""), 4000);
      this.runners = runners;
      if (!this.map.getSource("race")) {
        this.map.addSource("race", { type: "geojson", data: EMPTY });
        this.map.addLayer({ id: "race-dots", type: "circle", source: "race",
          paint: { "circle-radius": 7, "circle-color": ["get", "color"], "circle-stroke-color": "#ffffff",
                   "circle-stroke-width": 2.5 } });
      }
      // the whole field in view (the stretch only, on a segment)
      const bounds = new maplibregl.LngLatBounds();
      for (const r of runners) for (let i = 0; i < r.tl.n; i++) bounds.extend([r.tl.lon[i], r.tl.lat[i]]);
      this.map.fitBounds(bounds, { padding: 50, duration: 400, maxZoom: 16 });
      const duration = Math.max(...runners.map((r) => r.tl.duration));
      this.race = { playing: true, t: 0, speed: 30, duration, clock: "0:00", board: [] };
      this.raceLast = null;
      this.drawRace();
      const step = (ts) => {
        if (!this.race) return;
        const dt = this.raceLast == null ? 0 : Math.min(0.25, (ts - this.raceLast) / 1000);
        this.raceLast = ts;
        if (this.race.playing) {
          this.race.t = Math.min(this.race.duration, this.race.t + dt * this.race.speed);
          if (this.race.t >= this.race.duration) this.race.playing = false;
          this.drawRace();
        }
        this.raceFrame = requestAnimationFrame(step);
      };
      this.raceFrame = requestAnimationFrame(step);
    },

    toggleRace() {
      if (!this.race) return;
      if (!this.race.playing && this.race.t >= this.race.duration) this.race.t = 0;
      this.race.playing = !this.race.playing;
    },

    seekRace(v) {
      if (!this.race) return;
      this.race.t = v;
      this.drawRace();
    },

    drawRace() {
      const t = this.race.t;
      const features = [], board = [];
      for (const r of this.runners) {
        const st = stateAt(r.tl, t);
        features.push({ type: "Feature", properties: { color: r.color },
          geometry: { type: "Point", coordinates: [st.lon, st.lat] } });
        board.push({ id: r.id, color: r.color, name: r.name, done: st.done,
          finish: r.tl.duration, dist: st.dist });
      }
      this.map.getSource("race")?.setData({ type: "FeatureCollection", features });
      // finished first (by their time), then by the distance covered
      board.sort((a, b) => (a.done && b.done ? a.finish - b.finish : a.done ? -1 : b.done ? 1 : b.dist - a.dist));
      const lead = board[0];
      this.race.board = board.map((r) => ({
        id: r.id, color: r.color, name: r.name,
        value: r.done ? fmtClock(r.finish)
          : r === lead ? `${(r.dist / 1000).toFixed(2).replace(".", ",")} km`
          : `−${Math.round(lead.dist - r.dist)} m`,
      }));
      this.race.clock = fmtClock(t);
    },

    stopRace(emit = true) {
      if (this.raceFrame) cancelAnimationFrame(this.raceFrame);
      this.raceFrame = null;
      this.race = null;
      this.map?.getSource("race")?.setData(EMPTY);
      if (emit) this.$emit("race-end", {});
    },

    onClick(e) {
      const at = [e.lngLat.lng, e.lngLat.lat];
      if (this.picking) {
        const ref = this.reference();
        const snapped = ref ? snap(ref, at) : null;
        const [lon, lat] = snapped ? snapped.pt : at;
        this.$emit("pick", { which: this.picking, lat: Math.round(lat * 1e6) / 1e6, lon: Math.round(lon * 1e6) / 1e6 });
        return;
      }
      const box = [[e.point.x - 8, e.point.y - 8], [e.point.x + 8, e.point.y + 8]]; // finger-sized
      const hit = this.map.queryRenderedFeatures(box, { layers: ["group-lines"] })
        .sort((a, b) => b.properties.focus - a.properties.focus)[0];
      if (hit) this.$emit("select", { id: hit.properties.id });
    },
  },
};
