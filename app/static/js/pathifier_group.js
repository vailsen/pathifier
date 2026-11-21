// Map of a group of similar tours (or of all tours on a saved segment): every member as a line,
// one in focus, and the segment A → B. Geometries come from the overview cache (IndexedDB +
// /api/overview delta), never over the websocket; Python only passes ids, colours and state.
// In "pick" mode a tap sets A or B, snapped onto the focused tour.
import * as maplibregl from "/static/vendor/maplibre/maplibre-gl.mjs";
import { OverviewStore, decodePolyline } from "/static/js/pathifier_data.js";
import {
  LAYERS_DEFAULT, applyLayers, darkBasemap, layerMenu, loadPrefs, loadStyle, savePrefs, setupOverlays,
} from "/static/js/pathifier_style.js";
import { setupKnown } from "/static/js/pathifier_known.js";
import { SPEEDS, directedSlice, fmtClock, sliceStreams, stateAt, timeline } from "/static/js/pathifier_sim.js";

const EMPTY = { type: "FeatureCollection", features: [] };
// during a race the runners get clearly different colours (the validated type palette, no
// violet) instead of the shades of one type colour; the lines follow for the race's length
const RACE_COLORS = ["#2A78D6", "#E34948", "#EDA100", "#008300", "#E87BA4", "#1F5F99",
  "#EB6834", "#1BAF7A", "#6B7280"];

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
      <!-- a button, not a menu: v-close-popup inside the dialog closed the dialog as well -->
      <q-btn flat dense no-caps size="sm" :label="race.speed + '×'" class="pf-race-speed"
             @click="race.speed = speeds[(speeds.indexOf(race.speed) + 1) % speeds.length]" />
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
    // saved segments the tours ride A -> B: [{id, name, label, a, b, via: [item ids on it]}]
    known: { type: Array, default: () => [] },
    // hover shared with the segment's height profile (window events pf-seg-hover / -map-hover)
    channel: { type: String, default: "" },
    mapConfig: Object,
    cacheKey: String,
    dataUrl: { type: String, default: "/api/overview" },
  },

  emits: ["pick", "select", "race-end", "segment"],

  data() {
    return { offer: { satellite: false, dem: false }, layers: { ...LAYERS_DEFAULT }, missing: 0,
      race: null, raceNote: "", speeds: SPEEDS };
  },

  watch: {
    // the view is fitted once; later changes (segment chosen, tours hidden) keep the user's zoom
    ids() { this.draw(!this.fitted); },
    colors() { this.draw(false); },
    hiddenIds() { this.draw(false); },
    // picked in the chart or table: the map goes there unless the tour is already in view
    // (lists from the statistics can span continents)
    focus(id) { this.draw(false); this.reveal(id); },
    segment() { this.drawSegment(); },
    known() { this.drawKnown(); },
    picking(v) {
      if (this.map) this.map.getCanvas().style.cursor = v ? "crosshair" : "";
      this.drawKnown();
    },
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
    window.removeEventListener("pf-seg-hover", this.onProfileHover);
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
      const dark = darkBasemap(this.mapConfig);
      this.map.addSource("group", { type: "geojson", data: EMPTY });
      this.map.addSource("segment", { type: "geojson", data: EMPTY });
      this.map.addLayer({ id: "group-casing", type: "line", source: "group", filter: ["!", ["get", "hidden"]],
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": dark ? "#12110E" : "#fff", "line-width": width(2), "line-opacity": 0.7 } });
      this.map.addLayer({ id: "group-lines", type: "line", source: "group",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": ["case", ["get", "hidden"], "#8A847A", ["get", "color"]],
                 "line-width": width(), "line-opacity": ["case", ["get", "hidden"], 0.35, 0.75] } });
      this.map.addLayer({ id: "group-focus-casing", type: "line", source: "group", filter: ["get", "focus"],
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": dark ? "#ECE6DA" : "#1f2937", "line-width": width(4) } });
      this.map.addLayer({ id: "group-focus", type: "line", source: "group", filter: ["get", "focus"],
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": ["get", "color"], "line-width": width(1) } });
      this.map.addLayer({ id: "segment-casing", type: "line", source: "segment",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": dark ? "#12110E" : "#ffffff", "line-width": width(7) } });
      this.map.addLayer({ id: "segment-line", type: "line", source: "segment",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": "#E8590C", "line-width": width(3) } });
      // the position hovered on the height profile (or on the segment here)
      this.map.addSource("seg-cursor", { type: "geojson", data: EMPTY });
      this.map.addLayer({ id: "seg-cursor", type: "circle", source: "seg-cursor",
        paint: { "circle-radius": 7, "circle-color": "#ffffff", "circle-stroke-color": "#1f2937", "circle-stroke-width": 3 } });
      this.onProfileHover = (e) => {
        if (e.detail?.channel !== this.channel) return;
        this.drawCursor(e.detail.lat == null ? null : [e.detail.lon, e.detail.lat]);
      };
      window.addEventListener("pf-seg-hover", this.onProfileHover);
      this.map.on("mousemove", (e) => this.hoverSegment(e));
      this.map.on("mouseout", () => this.hoverSegment(null));
      // right on a tour line a click selects the tour: the band around it activates the segment
      const tight = ({ x, y }) => [[x - 3, y - 3], [x + 3, y + 3]];
      this.knownLayer = setupKnown(this.map, { before: "group-casing",
        onActivate: (id) => this.$emit("segment", { id }),
        blocked: (p) => this.map.queryRenderedFeatures(tight(p), { layers: ["group-lines"] }).length > 0 });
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

    reveal(id) {
      const coords = id == null ? null : this.line(id);
      if (!this.map || !coords?.length) return;
      const b = new maplibregl.LngLatBounds();
      for (const c of coords) b.extend(c);
      const view = this.map.getBounds();
      if (view.contains(b.getSouthWest()) && view.contains(b.getNorthEast())) return;
      const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      this.map.fitBounds(b, { padding: 50, maxZoom: 14, duration: reduce ? 0 : 900 });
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
          properties: { id, color: this.raceColors?.[id] || this.colors[id] || "#2F6B4F",
                        hidden: hidden.has(id), focus: id === this.focus } });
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
      this.drawKnown();
    },

    // each known segment on one tour that rides it (the focused one if it does)
    drawKnown() {
      if (!this.knownLayer || !this.store) return;
      const features = [];
      for (const k of this.picking || this.race ? [] : this.known) {
        const via = k.via.includes(this.focus) ? [this.focus, ...k.via] : k.via;
        for (const id of via) {
          const coords = directedSlice(this.line(id), k.a, k.b);
          if (coords) {
            features.push({ id: k.id, name: k.name, label: k.label, coords });
            break;
          }
        }
      }
      this.knownLayer.set(features);
    },

    drawCursor(lonlat) {
      this.map?.getSource("seg-cursor")?.setData(lonlat ? { type: "FeatureCollection", features: [
        { type: "Feature", geometry: { type: "Point", coordinates: lonlat }, properties: {} }] } : EMPTY);
    },

    // the pointer near the segment: that spot on the height profile (and a dot here)
    hoverSegment(e) {
      const part = this.segment?.b && !this.picking && !this.race ? this.segPart : null;
      let pos = null;
      if (e && part && part.length > 1) {
        const hit = snap(part, [e.lngLat.lng, e.lngLat.lat]);
        const px = hit && this.map.project(hit.pt);
        if (px && Math.hypot(px.x - e.point.x, px.y - e.point.y) <= 14) pos = hit.pt;
      }
      if (!pos && !this.segHovering) return;
      this.segHovering = !!pos;
      this.drawCursor(pos);
      window.dispatchEvent(new CustomEvent("pf-seg-map-hover", {
        detail: { channel: this.channel, lat: pos ? pos[1] : null, lon: pos ? pos[0] : null } }));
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
      this.drawCursor(null);
      if (!s) {
        this.segPart = null;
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
      this.segPart = part;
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
        runners.push({ ...entries[k], color: RACE_COLORS[runners.length % RACE_COLORS.length], tl });
      });
      if (runners.length < 1) {
        this.raceNote = "Keine der gewählten Touren hat Zeitstempel" + (seg ? " auf diesem Abschnitt." : ".");
        setTimeout(() => (this.raceNote = ""), 4000);
        return;
      }
      this.raceNote = skipped ? `${skipped} Tour(en) ohne passende Zeitdaten ausgelassen` : "";
      if (skipped) setTimeout(() => (this.raceNote = ""), 4000);
      this.runners = runners;
      this.raceColors = Object.fromEntries(runners.map((r) => [r.id, r.color]));
      this.draw(false);
      // runners as DOM markers: moving them costs nothing on the map side (no re-tiling)
      this.raceDots = runners.map((r) => {
        const el = document.createElement("div");
        el.className = "pf-sim-dot pf-race-dot";
        el.style.background = r.color;
        return new maplibregl.Marker({ element: el }).setLngLat([r.tl.lon[0], r.tl.lat[0]]).addTo(this.map);
      });
      // the whole field in view (the stretch only, on a segment)
      const bounds = new maplibregl.LngLatBounds();
      for (const r of runners) for (let i = 0; i < r.tl.n; i++) bounds.extend([r.tl.lon[i], r.tl.lat[i]]);
      this.map.fitBounds(bounds, { padding: 50, duration: 400, maxZoom: 16 });
      const duration = Math.max(...runners.map((r) => r.tl.duration));
      this.race = { playing: true, t: 0, speed: 30, duration, clock: "0:00", board: [] };
      this.drawKnown();
      this.raceT = 0;
      this.raceLast = null;
      this.raceUiAt = 0;
      this.drawRace(true);
      const step = (ts) => {
        if (!this.race) return;
        const dt = this.raceLast == null ? 0 : Math.min(0.25, (ts - this.raceLast) / 1000);
        this.raceLast = ts;
        if (this.race.playing) {
          this.raceT = Math.min(this.race.duration, this.raceT + dt * this.race.speed);
          if (this.raceT >= this.race.duration) this.race.playing = false;
          this.drawRace(!this.race.playing, ts);
        }
        this.raceFrame = requestAnimationFrame(step);
      };
      this.raceFrame = requestAnimationFrame(step);
    },

    toggleRace() {
      if (!this.race) return;
      if (!this.race.playing && this.raceT >= this.race.duration) this.raceT = 0;
      this.race.playing = !this.race.playing;
    },

    seekRace(v) {
      if (!this.race) return;
      this.raceT = v;
      this.drawRace(true);
    },

    drawRace(force = false, ts = performance.now()) {
      const t = this.raceT;
      const board = [];
      this.runners.forEach((r, k) => {
        const st = stateAt(r.tl, t);
        this.raceDots[k].setLngLat([st.lon, st.lat]);
        board.push({ id: r.id, color: r.color, name: r.name, done: st.done,
          finish: r.tl.duration, dist: st.dist });
      });
      // the overlay (board, clock, slider) a few times a second - enough to read
      if (!force && ts - this.raceUiAt < 200) return;
      this.raceUiAt = ts;
      this.race.t = t;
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
      this.raceDots?.forEach((m) => m.remove());
      this.raceDots = null;
      this.drawKnown();
      if (this.raceColors) {
        this.raceColors = null;
        this.draw(false);
      }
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
      if (this.knownLayer.click(e)) return; // the band of a known segment (not on a tour line)
      const box = [[e.point.x - 8, e.point.y - 8], [e.point.x + 8, e.point.y + 8]]; // finger-sized
      const hit = this.map.queryRenderedFeatures(box, { layers: ["group-lines"] })
        .sort((a, b) => b.properties.focus - a.properties.focus)[0];
      if (hit) this.$emit("select", { id: hit.properties.id });
    },
  },
};
