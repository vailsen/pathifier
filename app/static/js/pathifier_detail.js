// Detail view of one item: full-resolution map + linked ECharts (hover <-> marker,
// zoom range <-> highlighted segment) and the one-time map screenshot for the thumbnail.
import * as maplibregl from "/static/vendor/maplibre/maplibre-gl.mjs";
import {
  LAYERS_DEFAULT, applyLayers, layerMenu, loadStyle, setTerrain, setupOverlays,
} from "/static/js/pathifier_style.js";
import { ensurePhotoImage } from "/static/js/pathifier_photos.js";
import {
  SPEEDS, bearing, fmtClock, indexAt, stateAt, timeline, turnTowards,
} from "/static/js/pathifier_sim.js";

const METRICS = [
  { key: "ele", label: "Höhe", unit: "m", color: "#6E685E", area: true },
  { key: "speed", label: "Tempo", unit: "km/h", color: "#1D4ED8" },
  { key: "hr", label: "Puls", unit: "bpm", color: "#DC2626" },
  { key: "cadence", label: "Kadenz", unit: "rpm", color: "#0F766E" },
  { key: "power", label: "Leistung", unit: "W", color: "#C77700" },
];
const THUMB_W = 480, THUMB_H = 320;

// minutes per km as 5:23 (/km)
function fmtPace(min, unit = true) {
  if (min == null) return "–";
  const s = Math.round(min * 60);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}${unit ? " /km" : ""}`;
}

let echartsPromise = null;
function loadEcharts() {
  // loaded on demand: the overview page never pays for it
  if (window.echarts) return Promise.resolve(window.echarts);
  echartsPromise ??= new Promise((resolve, reject) => {
    const s = document.createElement("script");
    s.src = "/static/vendor/echarts/echarts.common.min.js";
    s.onload = () => resolve(window.echarts);
    s.onerror = reject;
    document.head.appendChild(s);
  });
  return echartsPromise;
}


function lowerBound(arr, value) {
  let lo = 0, hi = arr.length - 1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (arr[mid] < value) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

function fmtDuration(s) {
  const h = Math.floor(s / 3600), m = Math.round((s % 3600) / 60);
  return h ? `${h} h ${String(m).padStart(2, "0")} min` : `${m} min`;
}

export default {
  template: `
  <div class="pf-detail column q-gutter-y-md">
    <div ref="frame" class="pf-detail-map"><div ref="map" style="position:absolute; inset:0"></div>
      <div v-if="hasDem || offer.satellite || canSim" class="pf-map-tools pf-map-tools--detail">
        <q-btn v-if="canSim" round dense unelevated size="sm" :color="sim ? 'primary' : 'white'" :text-color="sim ? 'white' : 'grey-9'"
               :icon="sim ? 'stop' : 'play_arrow'" @click="sim ? stopSim() : startSim()" aria-label="Simulation"
               class="pf-sim-start"><q-tooltip>{{ sim ? 'Simulation beenden' : 'Simulation (Nachfahren in 3D)' }}</q-tooltip></q-btn>
        <q-btn v-if="hasDem" round dense unelevated size="sm" :color="threeD ? 'primary' : 'white'" :text-color="threeD ? 'white' : 'grey-9'"
               icon="3d_rotation" @click="toggle3d" aria-label="3D"><q-tooltip>3D-Gelände</q-tooltip></q-btn>
        ${layerMenu("sm")}
      </div>
      <div v-if="sim" class="pf-sim-stats">
        <div><span>Zeit</span><b>{{ sim.stats.time }}</b></div>
        <div><span>Distanz</span><b>{{ sim.stats.dist }}</b></div>
        <div v-if="sim.stats.ele"><span>Höhe</span><b>{{ sim.stats.ele }}</b></div>
        <div v-if="sim.stats.asc"><span>Aufstieg</span><b>{{ sim.stats.asc }}</b></div>
        <div v-if="sim.stats.speed"><span>Tempo</span><b>{{ sim.stats.speed }}</b></div>
        <div v-if="sim.stats.hr"><span>Puls</span><b>{{ sim.stats.hr }}</b></div>
      </div>
      <div v-if="sim" class="pf-sim-bar">
        <q-btn round dense unelevated size="sm" color="primary" :icon="sim.playing ? 'pause' : 'play_arrow'"
               @click="togglePlay" :aria-label="sim.playing ? 'Pause' : 'Abspielen'" class="pf-sim-play" />
        <q-slider :model-value="sim.t" :min="0" :max="sim.duration" :step="0" dense color="primary"
                  class="pf-sim-seek" @update:model-value="seek" />
        <q-btn-dropdown v-if="threeD" flat dense no-caps size="sm" icon="terrain" class="pf-sim-exag"
                        :label="exaggeration.toFixed(1).replace('.', ',') + '×'">
          <div class="q-px-md q-pt-sm q-pb-xs" style="width: 200px">
            <div class="text-caption">Überhöhung</div>
            <q-slider v-model="exaggeration" :min="1" :max="3" :step="0.1" dense color="primary"
                      @update:model-value="setExaggeration" />
          </div>
        </q-btn-dropdown>
        <q-btn-dropdown flat dense no-caps size="sm" :label="sim.speed + '×'" class="pf-sim-speed">
          <q-list dense>
            <q-item v-for="v in speeds" :key="v" clickable v-close-popup @click="sim.speed = v"
                    :active="v === sim.speed"><q-item-section>{{ v }}×</q-item-section></q-item>
          </q-list>
        </q-btn-dropdown>
      </div>
    </div>
    <div v-if="metrics.length" class="column q-gutter-y-xs">
      <div class="row items-center q-gutter-sm">
        <q-btn-toggle v-model="metric" :options="metrics" no-caps unelevated dense rounded size="sm"
                      toggle-color="primary" color="white" text-color="grey-8" class="pf-metric-toggle" />
        <q-space />
        <div v-if="segment" class="text-caption pf-muted">
          Auswahl: {{ segment }}
          <q-btn flat dense round size="xs" icon="close" @click="resetZoom" aria-label="Auswahl aufheben" />
        </div>
      </div>
      <div ref="chart" class="pf-detail-chart"></div>
    </div>
    <div v-if="error" class="text-negative">{{ error }}</div>
  </div>`,

  props: {
    itemId: Number,
    mapConfig: Object, // {basemap, dem}: see app/maps.py
    color: { type: String, default: "#2F6B4F" },
    needsThumbnail: Boolean,
    photos: { type: Array, default: () => [] }, // [{id, lon, lat}] of the viewer's Immich photos
    pace: { type: Boolean, default: false }, // tempo as min/km (runners) instead of km/h
  },

  emits: ["thumbnail", "photo"],

  data() {
    return { metrics: [], metric: "ele", segment: "", error: "", hasDem: false, threeD: false,
      canSim: false, sim: null, speeds: SPEEDS, exaggeration: 1.5,
      offer: { satellite: false, dem: false }, layers: { ...LAYERS_DEFAULT } };
  },

  watch: {
    metric() { this.renderChart(); },
    pace() { this.renderChart(); },
  },

  async mounted() {
    const [style, streams] = await Promise.all([
      loadStyle(this.mapConfig).then((r) => r.style),
      fetch(`/api/items/${this.itemId}`, { credentials: "same-origin" })
        .then((r) => (r.ok ? r.json() : Promise.reject(new Error(r.statusText))))
        .catch((e) => {
          this.error = "Detaildaten konnten nicht geladen werden.";
          return null;
        }),
    ]);
    this.streams = streams;
    this.map = new maplibregl.Map({
      container: this.$refs.map,
      style,
      center: [10.5, 47.8],
      zoom: 6,
      attributionControl: { compact: true },
      preserveDrawingBuffer: true, // needed for the screenshot (canvas.toBlob)
      dragRotate: false,
    });
    this.map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
    // full screen with the overlays (simulation stats and controls)
    this.map.addControl(new maplibregl.FullscreenControl({ container: this.$refs.frame }), "top-right");
    this.map.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "bottom-left");
    this.resizeObserver = new ResizeObserver(() => {
      this.map?.resize();
      this.chart?.resize();
    });
    this.resizeObserver.observe(this.$el);
    await new Promise((resolve) => (this.map.loaded() ? resolve() : this.map.once("load", resolve)));
    // 3D, satellite and overlays stay off until asked for: the thumbnail is taken from the
    // flat 2D map with the plain basemap
    this.offer = await setupOverlays(this.map, this.mapConfig, "track-casing");
    this.hasDem = this.offer.dem;
    if (!streams) return;
    this.drawGeometry();
    this.canSim = streams.kind === "track" && streams.lat.length > 1;
    if (streams.kind === "track") {
      this.metrics = METRICS.filter((m) => streams[m.key]?.some((v) => v != null)).map((m) => ({ label: m.label, value: m.key }));
      if (this.metrics.length && !this.metrics.find((m) => m.value === this.metric)) this.metric = this.metrics[0].value;
      if (this.metrics.length) {
        await this.$nextTick();
        await loadEcharts();
        this.initChart();
      }
    }
    if (this.needsThumbnail && streams.kind === "track") {
      // photo markers only after the screenshot: the thumbnail shows the route alone
      this.map.once("idle", async () => {
        await this.captureThumbnail();
        this.drawPhotos();
      });
    } else {
      this.drawPhotos();
    }
  },

  unmounted() {
    if (this.simFrame) cancelAnimationFrame(this.simFrame);
    if (this.onStripHover) document.removeEventListener("pf-photo-hover", this.onStripHover);
    this.resizeObserver?.disconnect();
    this.chart?.dispose();
    this.map?.remove();
  },

  methods: {
    drawGeometry() {
      const s = this.streams;
      if (s.kind === "poi") {
        new maplibregl.Marker({ color: this.color }).setLngLat([s.lon, s.lat]).addTo(this.map);
        this.map.jumpTo({ center: [s.lon, s.lat], zoom: 14 });
        return;
      }
      this.coords = s.lon.map((lon, i) => [lon, s.lat[i]]);
      const line = { type: "Feature", geometry: { type: "LineString", coordinates: this.coords }, properties: {} };
      // lineMetrics: the simulation draws the part already covered as a gradient on this line
      this.map.addSource("track", { type: "geojson", data: line, lineMetrics: true });
      this.map.addSource("segment", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
      this.map.addSource("cursor", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
      this.map.addLayer({ id: "track-casing", type: "line", source: "track",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": "#ffffff", "line-width": 7, "line-opacity": 0.8 } });
      this.map.addLayer({ id: "track", type: "line", source: "track",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": this.color, "line-width": 4 } });
      this.map.addLayer({ id: "segment", type: "line", source: "segment",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": "#1f2937", "line-width": 6 } });
      this.map.addLayer({ id: "cursor", type: "circle", source: "cursor",
        paint: { "circle-radius": 7, "circle-color": "#ffffff", "circle-stroke-color": "#1f2937", "circle-stroke-width": 3 } });
      // start / end markers
      const ends = [this.coords[0], this.coords[this.coords.length - 1]];
      this.map.addSource("ends", { type: "geojson", data: { type: "FeatureCollection", features: ends.map((c, i) => ({
        type: "Feature", geometry: { type: "Point", coordinates: c }, properties: { end: i } })) } });
      this.map.addLayer({ id: "ends", type: "circle", source: "ends",
        paint: { "circle-radius": 5, "circle-color": ["case", ["==", ["get", "end"], 0], "#2F6B4F", "#B3261E"],
                 "circle-stroke-color": "#fff", "circle-stroke-width": 2 } });
      const b = new maplibregl.LngLatBounds(this.coords[0], this.coords[0]);
      for (const c of this.coords) b.extend(c);
      this.map.fitBounds(b, { padding: 36, duration: 0, maxZoom: 16 });

      // map hover -> chart tooltip
      this.map.on("mousemove", (e) => {
        if (!this.chart) return;
        const idx = this.nearestIndex(e.lngLat, e.point);
        if (idx == null) {
          this.chart.dispatchAction({ type: "hideTip" });
          this.setCursor(null);
          return;
        }
        this.setCursor(idx);
        this.chart.dispatchAction({ type: "showTip", seriesIndex: 0, dataIndex: idx });
      });
    },

    // ------------------------------------------------------------ simulation

    // Light on purpose (phones): the dot is a DOM marker (no GeoJSON re-tiling per frame),
    // the trail is a gradient on the existing track line (GPU only), and the Vue overlay
    // (slider, stats) is updated a few times a second, not every frame.
    startSim() {
      this.tl ??= timeline(this.streams);
      if (!this.tl.n) return;
      this.simT = 0;
      this.sim = { playing: true, t: 0, speed: 30, duration: this.tl.duration, stats: {} };
      this.simWas3d = this.threeD;
      if (this.hasDem && !this.threeD) this.toggle3d();
      if (!this.map.getLayer("track-sim-trail")) {
        this.map.addLayer({ id: "track-sim-trail", type: "line", source: "track",
          layout: { "line-cap": "round", "line-join": "round" },
          paint: { "line-width": 5, "line-gradient": this.trailGradient(0) } });
      }
      if (!this.simDot) {
        const el = document.createElement("div");
        el.className = "pf-sim-dot";
        el.style.background = this.color;
        this.simDot = new maplibregl.Marker({ element: el, pitchAlignment: "map" });
      }
      this.simDot.setLngLat([this.tl.lon[0], this.tl.lat[0]]).addTo(this.map);
      const first = [this.tl.lon[0], this.tl.lat[0]];
      this.simBearing = bearing(first, this.lookAhead(0));
      this.simLast = null;
      this.simStatsAt = this.simTrailAt = this.simTipAt = this.simUiAt = 0;
      this.drawSim(true);
      const step = (ts) => {
        if (!this.sim) return;
        const dt = this.simLast == null ? 0 : Math.min(0.25, (ts - this.simLast) / 1000);
        this.simLast = ts;
        if (this.sim.playing) {
          this.simT = Math.min(this.sim.duration, this.simT + dt * this.sim.speed);
          if (this.simT >= this.sim.duration) this.sim.playing = false;
          this.drawSim(false, dt, ts);
        }
        this.simFrame = requestAnimationFrame(step);
      };
      this.simFrame = requestAnimationFrame(step);
    },

    trailGradient(frac) {
      const f = Math.min(0.999999, Math.max(1e-6, frac));
      return ["step", ["line-progress"], "rgba(31, 41, 55, 0.85)", f, "rgba(31, 41, 55, 0)"];
    },

    togglePlay() {
      if (!this.sim) return;
      if (!this.sim.playing && this.simT >= this.sim.duration) this.simT = 0; // from the start
      this.sim.playing = !this.sim.playing;
    },

    seek(v) {
      if (!this.sim) return;
      this.simT = v;
      this.drawSim(true);
    },

    // a point ~150 m ahead: the camera looks along the route, not along GPS jitter
    lookAhead(d) {
      const k = Math.min(this.tl.n - 1, indexAt(this.tl.dist, d + 150) + 1);
      return [this.tl.lon[k], this.tl.lat[k]];
    },

    drawSim(jump, dt = 0, ts = performance.now()) {
      const tl = this.tl, st = stateAt(tl, this.simT);
      const pos = [st.lon, st.lat];
      this.simDot?.setLngLat(pos);
      if (jump || ts - this.simTrailAt > 100) {
        this.simTrailAt = ts;
        const total = tl.dist[tl.n - 1] || 1;
        this.map.setPaintProperty("track-sim-trail", "line-gradient", this.trailGradient(st.dist / total));
      }
      if (jump || ts - this.simUiAt > 200) {  // the slider: a few updates a second suffice
        this.simUiAt = ts;
        this.sim.t = this.simT;
      }
      const target = bearing(pos, this.lookAhead(st.dist));
      this.simBearing = jump ? target : turnTowards(this.simBearing, target, Math.min(1, dt * 1.5));
      const h = this.$refs.map.clientHeight;
      this.map.jumpTo({
        center: pos, bearing: this.simBearing, pitch: this.threeD ? 62 : 50, zoom: 15.4,
        padding: { top: Math.round(h * 0.35), bottom: 0, left: 0, right: 0 },
      });
      if (jump || ts - this.simStatsAt > 200) {
        this.simStatsAt = ts;
        const kmh = this.streams.speed?.[st.i];
        const speed = kmh == null || !tl.timed ? ""
          : this.pace ? (kmh >= 2 ? fmtPace(60 / kmh) : "–") : `${kmh.toFixed(1).replace(".", ",")} km/h`;
        this.sim.stats = {
          time: fmtClock(st.tReal) + (tl.timed ? "" : " (geschätzt)"),
          dist: `${(st.dist / 1000).toFixed(2).replace(".", ",")} km`,
          ele: st.ele == null ? "" : `${Math.round(st.ele)} m`,
          asc: tl.asc[tl.n - 1] > 0 ? `${Math.round(st.asc)} hm` : "",
          hr: st.hr == null ? "" : `${Math.round(st.hr)} bpm`,
          speed,
        };
      }
      if (this.chart && (jump || ts - this.simTipAt > 250)) {  // the chart follows along
        this.simTipAt = ts;
        this.chart.dispatchAction({ type: "showTip", seriesIndex: 0, dataIndex: st.i });
      }
    },

    stopSim() {
      if (this.simFrame) cancelAnimationFrame(this.simFrame);
      this.simFrame = null;
      this.sim = null;
      if (this.map.getLayer("track-sim-trail")) this.map.removeLayer("track-sim-trail");
      this.simDot?.remove();
      if (this.threeD && !this.simWas3d) this.toggle3d();
      this.chart?.dispatchAction({ type: "hideTip" });
      const b = new maplibregl.LngLatBounds(this.coords[0], this.coords[0]);
      for (const c of this.coords) b.extend(c);
      this.map.fitBounds(b, { padding: 36, duration: 600, maxZoom: 16, bearing: 0, pitch: 0 });
    },

    setExaggeration(v) {
      this.exaggeration = v;
      if (this.threeD) setTerrain(this.map, true, v);
    },

    toggle3d() {
      this.threeD = !this.threeD;
      setTerrain(this.map, this.threeD, this.exaggeration);
    },

    setLayer(key, value) {
      this.layers = { ...this.layers, [key]: value };
      applyLayers(this.map, this.mapConfig, this.layers);
    },

    // the viewer's photos as round mini thumbnails; one hovered in the strip pops out
    drawPhotos() {
      if (!this.photos.length || this.map.getSource("photos")) return;
      this.photoData = { type: "FeatureCollection", features: this.photos.map((p) => ({
        type: "Feature", geometry: { type: "Point", coordinates: [p.lon, p.lat] }, properties: { id: p.id } })) };
      this.map.addSource("photos", { type: "geojson", data: this.photoData });
      const icon = ["concat", "pth-", ["to-string", ["get", "id"]]];
      this.map.addLayer({ id: "photos", type: "symbol", source: "photos",
        layout: { "icon-image": icon, "icon-allow-overlap": true, "icon-size": 0.85 } });
      this.map.addLayer({ id: "photos-hover", type: "symbol", source: "photos", filter: ["==", ["get", "id"], -1],
        layout: { "icon-image": icon, "icon-allow-overlap": true, "icon-size": 1.45 } });
      this.map.on("styleimagemissing", (e) => {
        const added = ensurePhotoImage(this.map, e.id, ({ id, data }) => {
          this.map.updateImage(id, data);
          this.map.triggerRepaint();
        });
        if (!added) return;
        // MapLibre skips symbols whose image came this way: lay the photos out once more
        clearTimeout(this.photoRelayout);
        this.photoRelayout = setTimeout(() => this.map?.getSource("photos")?.setData(this.photoData), 150);
      });
      this.map.on("mouseenter", "photos", () => (this.map.getCanvas().style.cursor = "pointer"));
      this.map.on("mouseleave", "photos", () => (this.map.getCanvas().style.cursor = ""));
      this.map.on("click", "photos", (e) => {
        const f = e.features?.[0];
        if (f) this.$emit("photo", { id: f.properties.id });
      });
      // hovering a photo in the strip (pathifier photo strip, plain DOM event)
      this.onStripHover = (e) => this.highlightPhoto(e.detail);
      document.addEventListener("pf-photo-hover", this.onStripHover);
    },

    highlightPhoto(id) {
      if (!this.map?.getLayer("photos-hover")) return;
      this.map.setFilter("photos-hover", ["==", ["get", "id"], id == null ? -1 : Number(id)]);
    },

    nearestIndex(lngLat, point) {
      const p = this.map.project(lngLat);
      let best = null, bestD = 144; // within 12 px
      const step = Math.max(1, Math.floor(this.coords.length / 4000));
      for (let i = 0; i < this.coords.length; i += step) {
        const q = this.map.project(this.coords[i]);
        const d = (q.x - p.x) ** 2 + (q.y - p.y) ** 2;
        if (d < bestD) { bestD = d; best = i; }
      }
      return best;
    },

    setCursor(idx) {
      const src = this.map.getSource("cursor");
      if (!src) return;
      src.setData(idx == null ? { type: "FeatureCollection", features: [] }
        : { type: "Feature", geometry: { type: "Point", coordinates: this.coords[idx] }, properties: {} });
    },

    xValues() {
      return this.streams.dist.map((d) => (d ?? 0) / 1000);
    },

    initChart() {
      this.chart = window.echarts.init(this.$refs.chart, null, { renderer: "canvas" });
      this.chart.on("updateAxisPointer", (e) => {
        const info = e.axesInfo && e.axesInfo[0];
        if (!info) return;
        this.setCursor(lowerBound(this.x, info.value));
      });
      this.chart.on("globalout", () => this.setCursor(null));
      this.chart.on("datazoom", () => this.onZoom());
      this.renderChart();
    },

    renderChart() {
      if (!this.chart) return;
      const m = METRICS.find((mm) => mm.key === this.metric);
      this.x = this.xValues();
      // pace: minutes per km; below 2 km/h (standing) it would shoot to infinity - left out
      const pace = m.key === "speed" && this.pace;
      const toPace = (v) => (v != null && v >= 2 ? 60 / v : null);
      const values = pace ? this.streams.speed.map(toPace) : this.streams[m.key];
      const data = this.x.map((x, i) => [x, values[i]]);
      this.chart.setOption({
        animation: false,
        grid: { left: 44, right: 12, top: 10, bottom: 48 },
        tooltip: {
          trigger: "axis",
          axisPointer: { type: "line", lineStyle: { color: "#26241F" } },
          formatter: (p) => {
            const i = p[0].dataIndex, s = this.streams;
            const lines = [`<b>${this.x[i].toFixed(2)} km</b>`];
            if (s.time[i] != null) lines.push(fmtDuration(s.time[i]));
            for (const mm of METRICS) {
              if (s[mm.key]?.[i] == null) continue;
              if (mm.key === "speed" && this.pace) lines.push(`${mm.label}: ${fmtPace(toPace(s.speed[i]))}`);
              else lines.push(`${mm.label}: ${Math.round(s[mm.key][i])} ${mm.unit}`);
            }
            return lines.join("<br>");
          },
        },
        xAxis: { type: "value", min: 0, max: this.x[this.x.length - 1], axisLabel: { formatter: (v) => `${Number(v.toFixed(1)).toLocaleString("de-DE")} km` } },
        yAxis: { type: "value", scale: true, name: pace ? "min/km" : m.unit, nameGap: 6, nameTextStyle: { align: "right" },
                 inverse: pace, axisLabel: pace ? { formatter: (v) => fmtPace(v, false) } : {},
                 splitLine: { lineStyle: { color: "#ECE7DE" } } },
        dataZoom: [
          { type: "inside", xAxisIndex: 0, filterMode: "none" },
          { type: "slider", xAxisIndex: 0, height: 18, bottom: 6, filterMode: "none",
            fillerColor: "rgba(47,107,79,.15)", borderColor: "#E6E0D6", showDetail: false },
        ],
        series: [{
          type: "line", data, showSymbol: false, sampling: "lttb", connectNulls: false,
          lineStyle: { color: m.color, width: 1.6 }, itemStyle: { color: m.color },
          areaStyle: m.area ? { color: "rgba(110,104,94,.15)" } : undefined,
        }],
      }, true);
      this.onZoom();
    },

    onZoom() {
      const opt = this.chart.getOption();
      const dz = opt.dataZoom?.[0];
      if (!dz || (dz.start <= 0.01 && dz.end >= 99.99)) {
        this.map.getSource("segment")?.setData({ type: "FeatureCollection", features: [] });
        this.segment = "";
        return;
      }
      const max = this.x[this.x.length - 1];
      const i0 = lowerBound(this.x, (dz.start / 100) * max);
      const i1 = Math.max(i0 + 1, lowerBound(this.x, (dz.end / 100) * max));
      this.map.getSource("segment")?.setData({
        type: "Feature", geometry: { type: "LineString", coordinates: this.coords.slice(i0, i1 + 1) }, properties: {},
      });
      const s = this.streams;
      let up = 0, ref = s.ele[i0];
      for (let i = i0 + 1; i <= i1; i++) {
        const e = s.ele[i];
        if (e == null || ref == null) { ref = e ?? ref; continue; }
        if (e - ref >= 5) { up += e - ref; ref = e; } else if (ref - e >= 5) ref = e;
      }
      const parts = [`${(this.x[i1] - this.x[i0]).toFixed(2)} km`];
      if (s.ele[i0] != null) parts.push(`${Math.round(up)} hm ↑`);
      if (s.time[i0] != null && s.time[i1] != null) parts.push(fmtDuration(s.time[i1] - s.time[i0]));
      this.segment = parts.join(" · ");
    },

    resetZoom() {
      this.chart?.dispatchAction({ type: "dataZoom", start: 0, end: 100 });
    },

    async captureThumbnail() {
      try {
        const src = this.map.getCanvas();
        const out = document.createElement("canvas");
        out.width = THUMB_W;
        out.height = THUMB_H;
        const scale = Math.max(THUMB_W / src.width, THUMB_H / src.height);
        const w = src.width * scale, h = src.height * scale;
        out.getContext("2d").drawImage(src, (THUMB_W - w) / 2, (THUMB_H - h) / 2, w, h);
        let blob = await new Promise((r) => out.toBlob(r, "image/webp", 0.82));
        if (!blob || blob.type !== "image/webp") blob = await new Promise((r) => out.toBlob(r, "image/jpeg", 0.85));
        const res = await fetch(`/api/items/${this.itemId}/thumbnail`, {
          method: "POST", body: blob, credentials: "same-origin",
        });
        if (res.ok) this.$emit("thumbnail", {});
      } catch (e) {
        console.warn("Thumbnail capture failed", e); // e.g. tainted canvas from a tile server without CORS
      }
    },
  },
};
