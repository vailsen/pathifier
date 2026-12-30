// 3D/VR view of tours on terrain (three.js + WebXR): the terrain as a model from the DEM and
// imagery the maps use, the tours as lines, a simulation dot with the same values and running
// profile as the simulation in the details.
// - screen: drag to turn, scroll/pinch to zoom, click a tour
// - Meta Quest (VR or MR): fly like in Google Earth VR (look + left stick), turn/zoom with the
//   right stick, grab the model with the grips; values on a panel on the left hand
// - phone (AR): tap on the table to put the model there, pinch/twist to size and turn it
import * as THREE from "/static/vendor/three/three.module.min.js";
import { OrbitControls } from "/static/vendor/three/OrbitControls.js";
import { XRControllerModelFactory } from "/static/vendor/three/jsm/webxr/XRControllerModelFactory.js";
import { Line2 } from "/static/vendor/three/jsm/lines/Line2.js";
import { LineGeometry } from "/static/vendor/three/jsm/lines/LineGeometry.js";
import { LineMaterial } from "/static/vendor/three/jsm/lines/LineMaterial.js";
import { loadScript } from "/static/js/pathifier_style.js";
import {
  SPEEDS, fmtClock, profilePaths, simRows, speedFor, stateAt, timeline, valueRange,
} from "/static/js/pathifier_sim.js";
import {
  EXAGGERATIONS, HeightField, TILE, decodeHeights, imageZoom, localFrame, lonLatToPx, pickGrid,
  thinIndices, trackBounds,
} from "/static/js/pathifier_vrgeo.js";
import { DEC, tr, tpl } from "/static/js/pathifier_i18n.js";

const MODEL_SIZE = 1.2; // m: the longer side of the model on a table (VR/MR, screen)
const DESK_SIZE = 0.5; // m: on a phone's desk (AR)
const TABLE = { y: 0.85, z: -0.75 }; // where the model appears in the headset
const SKY = 0xdfe8ee;
const BASE = 0x6b5b4b; // the model's sides
const MAX_POINTS = 2000; // per line
const DOT_ROOM = 0.007; // m: the dot's radius in the room, whatever the model's scale
const LINE_PX = 3; // line width in pixels (the same at every zoom)
const METRICS = [
  { key: "ele", label: tr("Höhe"), unit: tr("Höhe (m)"), stroke: "#6E685E", filled: true },
  { key: "hr", label: tr("Puls"), unit: tr("Puls (bpm)"), stroke: "#E34948" },
  { key: "speed", label: tr("Tempo"), unit: tr("Tempo (km/h)"), stroke: "#2A78D6" },
];
const PROFILE_W = 260, PROFILE_H = 54;
const Y_AXIS = new THREE.Vector3(0, 1, 0);
const yawQ = (a) => new THREE.Quaternion().setFromAxisAngle(Y_AXIS, a);
// where the panels sit on a hand (grip space): the values tablet and the button legend
const DOCK = { tablet: { pos: [0, 0.12, 0.03], rx: -0.75 }, legend: { pos: [0, 0.07, 0.02], rx: -0.75 } };
const PANEL_REACH = 0.16; // m: a grip this close to a panel takes the panel, not the model
const LONG_PRESS = 0.6; // s: holding Y swaps the hands of the panels
const absolute = (url) => (url.startsWith("/") ? location.origin + url : url);
const num = (v, d = 0) => v.toFixed(d).replace(".", DEC);

// tile loader for the map config's dem/satellite entry: (z, x, y) -> ImageBitmap | null
async function tileSource(cfg) {
  if (!cfg) return null;
  if (cfg.kind === "pmtiles") {
    const pm = await loadScript("/static/vendor/pmtiles/pmtiles.js", "pmtiles");
    const archive = new pm.PMTiles(absolute(cfg.url));
    const header = await archive.getHeader();
    const get = async (z, x, y) => {
      const r = await archive.getZxy(z, x, y);
      return r?.data ? createImageBitmap(new Blob([r.data])) : null;
    };
    get.maxzoom = header.maxZoom;
    return get;
  }
  const tpl = cfg.tiles[0];
  const get = async (z, x, y) => {
    const r = await fetch(tpl.replace("{z}", z).replace("{x}", x).replace("{y}", y), { mode: "cors" });
    return r.ok ? createImageBitmap(await r.blob()) : null;
  };
  get.maxzoom = cfg.maxzoom ?? 15;
  return get;
}

// run ``fn`` over ``jobs`` with at most ``n`` at a time; failures count as null
async function pool(jobs, n, fn) {
  const out = new Array(jobs.length);
  let next = 0;
  const worker = async () => {
    while (next < jobs.length) {
      const k = next++;
      try { out[k] = await fn(jobs[k]); } catch { out[k] = null; }
    }
  };
  await Promise.all(Array.from({ length: Math.min(n, jobs.length) }, worker));
  return out;
}

// a canvas texture on a plane (panels in the headset)
function canvasPlane(w, h, metres) {
  const canvas = document.createElement("canvas");
  canvas.width = w;
  canvas.height = h;
  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  const mesh = new THREE.Mesh(new THREE.PlaneGeometry(metres, (metres * h) / w),
                              new THREE.MeshBasicMaterial({ map: tex, transparent: true }));
  return { canvas, tex, mesh, last: "" };
}

function roundBox(ctx, x, y, w, h, r) {
  ctx.fillStyle = "rgba(255, 255, 255, 0.94)";
  ctx.beginPath();
  ctx.roundRect(x, y, w, h, r);
  ctx.fill();
}

// where the value and profile panels sit and how big they are - per device (a phone and a PC
// want different places), so in this browser only
const LAYOUT_KEY = "pf-vr-panels";
const SIZES = [1, 0.85, 0.7, 1.2];
function loadLayout() {
  try {
    const v = JSON.parse(localStorage.getItem(LAYOUT_KEY) || "{}");
    return { stats: { dx: 0, dy: 0, s: 1, ...v.stats }, profile: { dx: 0, dy: 0, s: 1, ...v.profile } };
  } catch {
    return { stats: { dx: 0, dy: 0, s: 1 }, profile: { dx: 0, dy: 0, s: 1 } };
  }
}

export default {
  template: tpl(`
  <div class="pf-vr">
    <div ref="stage" class="pf-vr-stage"></div>
    <div ref="ui" class="pf-vr-ui" :class="{ 'pf-vr-ui--ar': arPhone }">
      <div v-if="arPhone" class="pf-vr-gestures" @pointerdown="gDown" @pointermove="gMove"
           @pointerup="gUp" @pointercancel="gUp"></div>
      <div class="pf-vr-top">
      <div class="pf-vr-bar">
        <q-btn flat round dense :icon="xrMode ? 'close' : 'arrow_back'" @click="goBack"
               :aria-label="xrMode ? 'Beenden' : 'Zurück zur Karte'" class="pf-vr-back" />
        <div class="pf-vr-title">
          <div class="pf-vr-heading">{{ heading }}</div>
          <div class="pf-vr-status">{{ status }}</div>
        </div>
        <q-space />
        <template v-if="ready && !xrMode">
          <q-btn v-if="modes.vr" unelevated no-caps color="primary" icon="view_in_ar" :label="narrow ? undefined : 'VR'"
                 class="pf-vr-enter" @click="enter('immersive-vr')" aria-label="VR"><q-tooltip>VR</q-tooltip></q-btn>
          <q-btn v-if="modes.ar" unelevated no-caps color="primary" icon="table_restaurant"
                 :label="narrow ? undefined : 'Auf den Tisch (MR)'" class="pf-vr-enter" @click="enter('immersive-ar')"
                 aria-label="Auf den Tisch (MR)"><q-tooltip>Auf den Tisch (Mixed Reality)</q-tooltip></q-btn>
        </template>
      </div>
      <div v-if="arPhone && (placing || hintOn)" class="pf-vr-arhint">{{ placing
        ? 'Handy langsam über den Tisch bewegen, bis der grüne Ring erscheint – dann tippen (ohne Ring: das Modell kommt vor das Handy).'
        : 'Ein Finger: verschieben · zwei Finger: größer/kleiner und drehen · Tipp auf eine Tour wählt sie' }}</div>
      <div v-if="ready && current && rows.length" class="pf-sim-stats pf-vr-stats pf-vr-float"
           :style="panelStyle('stats')" @pointerdown="panelDown('stats', $event)">
        <div v-for="r in rows" :key="r.key" class="pf-sim-stat">
          <q-icon :name="r.icon" size="16px" :style="{ color: r.color || '#6E685E' }" />
          <div><span>{{ r.label }}</span><b>{{ r.value }}</b></div>
        </div>
        <q-btn flat round dense size="xs" icon="open_in_full" class="pf-vr-size" @click.stop="cycleSize('stats')"
               aria-label="Größe"><q-tooltip>Größe ändern (verschieben: ziehen)</q-tooltip></q-btn>
      </div>
      </div>
      <div v-if="arPhone" class="pf-vr-artools">
        <q-btn round dense unelevated color="white" text-color="grey-9" icon="my_location" @click="placing = true"
               aria-label="Neu abstellen"><q-tooltip>Neu abstellen</q-tooltip></q-btn>
        <q-btn round dense unelevated color="white" text-color="grey-9" icon="zoom_in" @click="scaleModel(1.25)" aria-label="Größer" />
        <q-btn round dense unelevated color="white" text-color="grey-9" icon="zoom_out" @click="scaleModel(0.8)" aria-label="Kleiner" />
        <q-btn round dense unelevated color="white" text-color="grey-9" icon="rotate_left" @click="turnModel(0.4)" aria-label="Links drehen" />
        <q-btn round dense unelevated color="white" text-color="grey-9" icon="rotate_right" @click="turnModel(-0.4)" aria-label="Rechts drehen" />
      </div>
      <div v-if="ready" class="pf-vr-bottom">
        <div v-if="ready" class="pf-vr-panel">
          <div class="row items-center no-wrap q-gutter-x-xs">
            <q-btn round dense unelevated size="sm" color="primary" :icon="playing ? 'pause' : 'play_arrow'"
                   @click="togglePlay" :disable="!current" aria-label="Simulation" class="pf-vr-play" />
            <div class="pf-vr-now">{{ current ? current.name : 'Tour wählen' }}</div>
            <q-space />
            <q-btn flat dense no-caps size="sm" :label="speed + '×'" @click="nextSpeed" class="pf-vr-speed">
              <q-tooltip>Tempo der Wiedergabe</q-tooltip></q-btn>
            <q-btn flat dense no-caps size="sm" icon="height" :label="exaggerationLabel" @click="nextExaggeration"
                   class="pf-vr-exag"><q-tooltip>Überhöhung</q-tooltip></q-btn>
            <q-btn flat round dense size="sm" icon="center_focus_strong" @click="resetView" aria-label="Ansicht zurücksetzen" />
            <q-btn v-if="tours.length > 1" flat round dense size="sm" icon="filter_center_focus"
                   :color="solo ? 'primary' : undefined" @click="toggleSolo" class="pf-vr-solo"
                   :aria-label="solo ? 'Alle Touren zeigen' : 'Nur diese Tour zeigen'">
              <q-tooltip>{{ solo ? 'Alle Touren zeigen' : 'Nur diese Tour zeigen' }}</q-tooltip></q-btn>
            <q-btn v-if="!arPhone" flat round dense size="sm" :icon="listOpen ? 'expand_more' : 'list'"
                   @click="listOpen = !listOpen" :aria-label="listOpen ? 'Liste einklappen' : 'Touren'" />
          </div>
          <div v-if="current" class="row items-center no-wrap q-gutter-x-sm pf-vr-scrub">
            <q-slider :model-value="simShown" :min="0" :max="simDuration || 1" :step="0" dense color="primary"
                      @update:model-value="seek" class="col" aria-label="Position" />
            <span class="pf-vr-clock">{{ clockLabel }}</span>
          </div>
          <div v-if="!arPhone && listOpen" class="pf-vr-list">
            <div v-for="t in tours" :key="t.id" class="pf-vr-tour" :class="{ 'pf-vr-tour--on': current && current.id === t.id }"
                 @click="selectTour(t.id, true)">
              <span class="pf-vr-swatch" :style="{ background: t.color }"></span>
              <span class="ellipsis">{{ t.name }}</span>
              <span class="pf-vr-date">{{ t.date }}</span>
            </div>
          </div>
          <div v-if="!arPhone && listOpen" class="pf-vr-help">
            Brille: <b>schauen + linker Stick</b> fliegt, <b>rechter Stick</b> dreht und zoomt, <b>Griff</b> packt
            das Modell (<b>beide Griffe</b>: größer/kleiner und kippen – auch aufrecht vor die Augen), <b>Trigger</b>
            wählt eine Tour, <b>A</b> Start/Pause, <b>B</b> nächste Tour, <b>X</b> Überhöhung, <b>Y</b> zurücksetzen
            (<b>halten</b>: Tafel an die andere Hand), <b>Sticks drücken</b>: Tempo / Diagramm. Die Tafel mit der
            anderen Hand greifen und loslassen: bleibt im Raum stehen; an einer Hand loslassen: dort festmachen.
          </div>
        </div>
        <div v-if="ready && profile" class="pf-vr-profile pf-vr-float" :style="panelStyle('profile')"
             @pointerdown="panelDown('profile', $event)">
          <q-btn flat round dense size="xs" icon="open_in_full" class="pf-vr-size" @click.stop="cycleSize('profile')"
                 aria-label="Größe"><q-tooltip>Größe ändern (verschieben: ziehen)</q-tooltip></q-btn>
          <div class="row items-center no-wrap q-gutter-x-xs">
            <q-btn-toggle v-model="metric" :options="metricOptions" no-caps unelevated dense rounded
                          size="xs" toggle-color="primary" color="white" text-color="grey-8" />
            <q-space />
            <span class="pf-sim-range">{{ profile.unit }}</span>
          </div>
          <div class="pf-sim-plot">
            <div class="pf-sim-yaxis"><span>{{ profile.hi }}</span><span>{{ profile.lo }}</span></div>
            <svg :viewBox="'0 0 ' + profile.w + ' ' + profile.h" preserveAspectRatio="none" class="pf-sim-chart">
              <path v-if="profile.filled" :d="profile.area" fill="rgba(110, 104, 94, 0.18)" />
              <path :d="profile.line" fill="none" :stroke="profile.stroke" stroke-width="2" vector-effect="non-scaling-stroke" />
              <line :x1="cursorX" :x2="cursorX" y1="0" :y2="profile.h" stroke="#1f2937" stroke-width="1.5" vector-effect="non-scaling-stroke" />
            </svg>
          </div>
          <div class="pf-sim-xaxis"><span>0 km</span><span>Distanz</span><span>{{ profile.total }}</span></div>
        </div>
      </div>
    </div>
  </div>`),

  props: {
    items: Array, // [{id, name, color, date, pace}]
    mapConfig: Object,
    simId: Number, // start the simulation of this tour
    heading: String,
  },

  data() {
    return {
      status: tr("Lade Touren …"), ready: false, modes: { vr: false, ar: false }, tours: [], current: null,
      playing: false, exaggeration: 1.5, speed: 60, metric: "ele", rows: [], profile: null, cursorX: 0,
      xrMode: null, arPhone: false, placing: false, metricOptions: [],
      listOpen: window.innerWidth >= 600, // phones: the model first, the list on request
      narrow: window.innerWidth < 600, hintOn: false, layout: loadLayout(),
      simShown: 0, simDuration: 0, clockLabel: "", solo: false,
    };
  },

  computed: {
    exaggerationLabel() { return `${num(this.exaggeration, this.exaggeration % 1 ? 1 : 0)}×`; },
  },

  watch: {
    metric() { this.buildProfile(); },
  },

  async mounted() {
    this.tour = null; // the selected tour's heavy data (outside Vue's reactivity)
    this.setupRenderer();
    if (navigator.xr) {
      const [vr, ar] = await Promise.all(["immersive-vr", "immersive-ar"].map(
        (m) => navigator.xr.isSessionSupported(m).catch(() => false)));
      this.modes = { vr, ar };
    }
    try {
      await this.build();
    } catch (e) {
      this.status = tr`Fehler: ${e.message || e}`;
      return;
    }
    this.ready = true;
    const first = this.tourData.find((t) => t.id === this.simId);
    if (first) {
      this.selectTour(first.id, true);
      this.togglePlay();
    }
  },

  unmounted() {
    this.renderer?.setAnimationLoop(null);
    this.renderer?.dispose();
    window.removeEventListener("resize", this.onResize);
  },

  methods: {
    // ------------------------------------------------------------------ movable panels

    panelStyle(key) {
      const l = this.layout[key];
      return { transform: `translate(${l.dx}px, ${l.dy}px) scale(${l.s})` };
    },

    // drag a panel anywhere (not from its buttons); the position is kept in this browser
    panelDown(key, e) {
      if (e.target.closest(".q-btn, .q-btn-toggle")) return;
      e.preventDefault();
      e.stopPropagation();
      const l = this.layout[key], x0 = e.clientX, y0 = e.clientY, dx0 = l.dx, dy0 = l.dy;
      const doc = e.target.ownerDocument;
      const move = (ev) => {
        l.dx = dx0 + ev.clientX - x0;
        l.dy = dy0 + ev.clientY - y0;
      };
      const up = () => {
        doc.removeEventListener("pointermove", move);
        doc.removeEventListener("pointerup", up);
        doc.removeEventListener("pointercancel", up);
        this.saveLayout();
      };
      doc.addEventListener("pointermove", move);
      doc.addEventListener("pointerup", up);
      doc.addEventListener("pointercancel", up);
    },

    cycleSize(key) {
      const l = this.layout[key];
      l.s = SIZES[(SIZES.indexOf(l.s) + 1) % SIZES.length];
      this.saveLayout();
    },

    saveLayout() {
      try { localStorage.setItem(LAYOUT_KEY, JSON.stringify(this.layout)); } catch { /* private mode */ }
    },

    resetLayout() {
      this.layout = { stats: { dx: 0, dy: 0, s: 1 }, profile: { dx: 0, dy: 0, s: 1 } };
      this.saveLayout();
    },

    // opened in its own tab from the map: closing it returns to the map tab
    goBack() {
      if (this.xrMode) {
        this.renderer.xr.getSession()?.end();
        return;
      }
      if (window.opener && !window.opener.closed) {
        window.close();
        setTimeout(() => this.$emit("back"), 300); // still open (the browser refused): navigate
        return;
      }
      this.$emit("back");
    },

    setupRenderer() {
      const el = this.$refs.stage;
      const r = new THREE.WebGLRenderer({ antialias: true, alpha: true });
      r.setPixelRatio(Math.min(2, window.devicePixelRatio || 1));
      r.setSize(el.clientWidth, el.clientHeight);
      r.xr.enabled = true;
      el.appendChild(r.domElement);
      this.renderer = r;
      const scene = new THREE.Scene();
      scene.background = new THREE.Color(SKY);
      scene.add(new THREE.HemisphereLight(0xffffff, 0x8a7f70, 1.6));
      const sun = new THREE.DirectionalLight(0xffffff, 1.8);
      sun.position.set(-1, 2, 1); // from the north-west, like map hillshading
      scene.add(sun);
      this.scene = scene;
      this.camera = new THREE.PerspectiveCamera(50, el.clientWidth / el.clientHeight, 0.01, 20000);
      this.controls = new OrbitControls(this.camera, r.domElement);
      this.controls.enableDamping = true;
      // never under the model: the camera stays above the horizon, panning keeps the height
      this.controls.maxPolarAngle = Math.PI / 2 - 0.12;
      this.controls.screenSpacePanning = false;
      this.controls.minDistance = 0.12;
      this.controls.maxDistance = 8;
      this.root = new THREE.Group(); // the model: scaled, moved and turned as a whole
      scene.add(this.root);
      this.reticle = new THREE.Group(); // where a tap puts the model: green ring, white rim, centre dot
      const flat = (geo, color) => new THREE.Mesh(geo.rotateX(-Math.PI / 2),
                                                  new THREE.MeshBasicMaterial({ color, depthTest: false }));
      this.reticle.add(flat(new THREE.RingGeometry(0.05, 0.062, 40), 0xffffff),
                       flat(new THREE.RingGeometry(0.038, 0.05, 40), 0x2f6b4f),
                       flat(new THREE.CircleGeometry(0.008, 16), 0xffffff));
      this.reticle.matrixAutoUpdate = false;
      this.reticle.visible = false;
      scene.add(this.reticle);
      this.onResize = () => {
        this.narrow = window.innerWidth < 600;
        if (r.xr.isPresenting) return;
        this.camera.aspect = el.clientWidth / el.clientHeight;
        this.camera.updateProjectionMatrix();
        r.setSize(el.clientWidth, el.clientHeight);
      };
      window.addEventListener("resize", this.onResize);
      // a click (not the end of a drag) picks a tour
      r.domElement.addEventListener("pointerdown", (e) => { this.downAt = [e.clientX, e.clientY]; });
      r.domElement.addEventListener("click", (e) => {
        const d = this.downAt ? Math.hypot(e.clientX - this.downAt[0], e.clientY - this.downAt[1]) : 0;
        if (d < 6) this.pickAt(e.clientX, e.clientY, this.camera);
      });
      // taps on the overlay in phone AR are ours, not XR "select" events
      this.$refs.ui.addEventListener("beforexrselect", (e) => e.preventDefault());
      this.clock = new THREE.Clock();
      this.setupControllers();
      this.lineSize = new THREE.Vector2();
      r.setAnimationLoop((t, frame) => this.frame(frame));
    },

    async build() {
      // 1. the tours (full resolution, in parallel)
      const loaded = await pool(this.items, 6, async (it) => {
        const r = await fetch(`/api/items/${it.id}`, { credentials: "same-origin" });
        if (!r.ok) return null;
        const s = await r.json();
        return s.kind === "track" ? { ...it, streams: s } : null;
      });
      const tours = loaded.filter(Boolean);
      if (!tours.length) throw new Error(tr("keine Tour mit Strecke"));
      const bounds = trackBounds(tours.map((t) => t.streams));
      if (!bounds) throw new Error(tr("keine Positionen"));

      // 2. the terrain: DEM tiles -> one height field
      this.status = tr("Lade Gelände …");
      const dem = await tileSource(this.mapConfig?.dem);
      const grid = pickGrid(bounds, Math.min(13, dem?.maxzoom ?? 13), 36);
      const hf = new HeightField(grid);
      const cells = [];
      for (let j = 0; j < grid.ny; j++) for (let i = 0; i < grid.nx; i++) cells.push([i, j]);
      if (dem) {
        const canvas = document.createElement("canvas");
        canvas.width = canvas.height = TILE;
        const ctx = canvas.getContext("2d", { willReadFrequently: true });
        const bitmaps = await pool(cells, 8, ([i, j]) => dem(grid.z, grid.x0 + i, grid.y0 + j));
        bitmaps.forEach((bmp, k) => {
          if (!bmp) return;
          ctx.clearRect(0, 0, TILE, TILE);
          ctx.drawImage(bmp, 0, 0, TILE, TILE);
          hf.put(cells[k][0], cells[k][1],
                 decodeHeights(ctx.getImageData(0, 0, TILE, TILE).data, this.mapConfig.dem.encoding));
        });
      }
      this.grid = grid;
      this.hf = hf;
      this.frameGeo = localFrame(grid);
      [this.minEle] = hf.range();
      this.size = Math.max(this.frameGeo.width, this.frameGeo.depth);
      this.lift = this.size / 1500; // lines just above the surface

      // 3. imagery for the surface (satellite if there is one)
      this.status = tr("Lade Luftbild …");
      const texture = await this.loadImagery(grid);

      // 4. meshes; the heavy part (streams, meshes) stays outside Vue, the list gets a copy
      this.status = tr("Baue Modell …");
      this.buildTerrain(texture);
      this.tourData = tours.map((t) => this.prepareTour(t));
      this.tours = this.tourData.map((t) => ({ id: t.id, name: t.name, color: t.color, date: t.date }));
      this.buildLines();
      this.buildDot();
      this.placeForScreen();
      const area = `${num(this.frameGeo.width / 1000, 1)} × ${num(this.frameGeo.depth / 1000, 1)} km`;
      this.status = `${tours.length} ${tours.length === 1 ? "Tour" : tr("Touren")} · ${area}`
        + (this.items.length > tours.length ? tr` · ${this.items.length - tours.length} ohne Strecke` : "");
    },

    // a tour's replay clock and its points on the model (x, z and the ground below, once)
    prepareTour(t) {
      const s = t.streams;
      const idx = thinIndices(s.lat, s.lon, MAX_POINTS);
      const n = idx.length;
      const x = new Float32Array(n), z = new Float32Array(n), ground = new Float32Array(n);
      idx.forEach((i, k) => {
        const [px, py] = lonLatToPx(s.lon[i], s.lat[i], this.grid.z);
        [x[k], z[k]] = this.frameGeo.toLocal(px, py);
        ground[k] = this.hf.at(px, py);
      });
      const ranges = {};
      for (const key of ["ele", "speed", "hr"]) {
        const r = s[key] && valueRange(s[key]);
        if (r) ranges[key] = r;
      }
      return { ...t, tl: timeline(s), idx, x, z, ground, ranges };
    },

    async loadImagery(grid) {
      const sat = await tileSource(this.mapConfig?.satellite);
      if (!sat) return null;
      const z = imageZoom(grid, sat.maxzoom ?? 19);
      const k = 2 ** (z - grid.z);
      const canvas = document.createElement("canvas");
      canvas.width = grid.nx * TILE * k;
      canvas.height = grid.ny * TILE * k;
      const ctx = canvas.getContext("2d");
      ctx.fillStyle = "#cfc6b4";
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      const jobs = [];
      for (let j = 0; j < grid.ny * k; j++) for (let i = 0; i < grid.nx * k; i++) jobs.push([i, j]);
      const tiles = await pool(jobs, 8, ([i, j]) => sat(z, grid.x0 * k + i, grid.y0 * k + j));
      tiles.forEach((bmp, n) => {
        if (bmp) ctx.drawImage(bmp, jobs[n][0] * TILE, jobs[n][1] * TILE, TILE, TILE);
      });
      const tex = new THREE.CanvasTexture(canvas);
      tex.colorSpace = THREE.SRGBColorSpace;
      tex.anisotropy = Math.min(8, this.renderer.capabilities.getMaxAnisotropy());
      return tex;
    },

    // the terrain surface plus sides down to a base: a block like a relief model
    buildTerrain(texture) {
      const { grid, hf } = this;
      const vx = Math.min(grid.nx * 64, 320) + 1, vy = Math.min(grid.ny * 64, 320) + 1;
      const n = vx * vy;
      const pos = new Float32Array(n * 3), uv = new Float32Array(n * 2);
      this.heights = new Float32Array(n);
      const w = grid.nx * TILE, h = grid.ny * TILE, ox = grid.x0 * TILE, oy = grid.y0 * TILE;
      for (let j = 0; j < vy; j++) {
        for (let i = 0; i < vx; i++) {
          const k = j * vx + i;
          const px = ox + (i / (vx - 1)) * w, py = oy + (j / (vy - 1)) * h;
          const [x, z] = this.frameGeo.toLocal(px, py);
          pos[k * 3] = x;
          pos[k * 3 + 2] = z;
          this.heights[k] = hf.at(px, py);
          uv[k * 2] = i / (vx - 1);
          uv[k * 2 + 1] = 1 - j / (vy - 1);
        }
      }
      const index = [];
      for (let j = 0; j < vy - 1; j++) {
        for (let i = 0; i < vx - 1; i++) {
          const a = j * vx + i, b = a + 1, c = a + vx, d = c + 1;
          index.push(a, c, b, b, c, d);
        }
      }
      const geo = new THREE.BufferGeometry();
      geo.setAttribute("position", new THREE.BufferAttribute(pos, 3));
      geo.setAttribute("uv", new THREE.BufferAttribute(uv, 2));
      geo.setIndex(index);
      const mat = texture ? new THREE.MeshLambertMaterial({ map: texture })
        : new THREE.MeshLambertMaterial({ color: 0xc9c2a8 });
      this.terrain = new THREE.Mesh(geo, mat);
      this.root.add(this.terrain);
      this.terrainSize = { vx, vy };
      this.sides = new THREE.Mesh(new THREE.BufferGeometry(),
                                  new THREE.MeshLambertMaterial({ color: BASE, side: THREE.DoubleSide }));
      this.root.add(this.sides);
      this.applyHeights();
    },

    // y of every terrain vertex for the current exaggeration, and the sides along the edges
    applyHeights() {
      const pos = this.terrain.geometry.attributes.position;
      for (let k = 0; k < this.heights.length; k++) pos.array[k * 3 + 1] = this.y(this.heights[k]);
      pos.needsUpdate = true;
      this.terrain.geometry.computeVertexNormals();
      this.terrain.geometry.computeBoundingSphere();
      const { vx, vy } = this.terrainSize;
      const edge = [];
      for (let i = 0; i < vx; i++) edge.push(i); // north
      for (let j = 1; j < vy; j++) edge.push(j * vx + vx - 1); // east
      for (let i = vx - 2; i >= 0; i--) edge.push((vy - 1) * vx + i); // south
      for (let j = vy - 2; j >= 0; j--) edge.push(j * vx); // west
      this.bottom = -this.frameGeo.width * 0.015;
      const sp = new Float32Array(edge.length * 6), idx = [];
      edge.forEach((k, e) => {
        sp.set([pos.array[k * 3], pos.array[k * 3 + 1], pos.array[k * 3 + 2],
                pos.array[k * 3], this.bottom, pos.array[k * 3 + 2]], e * 6);
        if (e) idx.push((e - 1) * 2, (e - 1) * 2 + 1, e * 2, e * 2, (e - 1) * 2 + 1, e * 2 + 1);
      });
      const g = this.sides.geometry;
      g.setAttribute("position", new THREE.BufferAttribute(sp, 3));
      g.setIndex(idx);
      g.computeVertexNormals();
      g.computeBoundingSphere();
    },

    // model y (local metres) for an elevation
    y(ele) {
      return (ele - this.minEle) * this.exaggeration;
    },

    // a point on the terrain surface (the DEM, not the GPS elevation: no floating)
    pointAt(lon, lat, lift) {
      const [px, py] = lonLatToPx(lon, lat, this.grid.z);
      const [x, z] = this.frameGeo.toLocal(px, py);
      return new THREE.Vector3(x, this.y(this.hf.at(px, py)) + lift, z);
    },

    linePositions(t) {
      const out = new Float32Array(t.x.length * 3);
      for (let k = 0; k < t.x.length; k++) {
        out[k * 3] = t.x[k];
        out[k * 3 + 1] = this.y(t.ground[k]) + this.lift;
        out[k * 3 + 2] = t.z[k];
      }
      return out;
    },

    // lines with a fixed width in pixels: thin on a big area, and at any zoom
    buildLines() {
      this.lineMaterials = [];
      for (const t of this.tourData) {
        if (t.x.length < 2) continue;
        const geo = new LineGeometry();
        geo.setPositions(this.linePositions(t));
        const mat = new LineMaterial({ color: t.color, linewidth: LINE_PX, worldUnits: false, transparent: true });
        t.line = new Line2(geo, mat);
        t.line.userData.tourId = t.id;
        this.root.add(t.line);
        this.lineMaterials.push(mat);
      }
      this.highlight();
    },

    buildDot() {
      this.dot = new THREE.Group();
      const ball = new THREE.Mesh(new THREE.SphereGeometry(1, 20, 14),
                                  new THREE.MeshLambertMaterial({ color: 0xffffff, emissive: 0xffffff, emissiveIntensity: 0.4 }));
      const pin = new THREE.Mesh(new THREE.CylinderGeometry(0.15, 0.15, 6, 8),
                                 new THREE.MeshBasicMaterial({ color: 0x1f2937 }));
      pin.position.y = 3;
      this.dot.add(ball, pin);
      this.dot.visible = false;
      this.root.add(this.dot);
    },

    // the chosen tour stands out, the others step back
    highlight() {
      for (const t of this.tourData) {
        if (!t.line) continue;
        const on = !this.current || this.current.id === t.id;
        t.line.material.opacity = on ? 1 : 0.45;
        t.line.material.linewidth = this.current && on ? LINE_PX + 2 : on ? LINE_PX : LINE_PX - 1;
        t.line.renderOrder = this.current && on ? 2 : 1;
        t.line.visible = !this.solo || !this.current || on;
      }
    },

    // ------------------------------------------------------------------ placement

    // the model on screen: centred, the camera looking at it from the south, a bit above
    placeForScreen() {
      this.baseScale = MODEL_SIZE / this.size;
      this.root.scale.setScalar(this.baseScale);
      this.root.position.set(0, 0, 0);
      this.root.rotation.set(0, 0, 0);
      this.root.visible = true;
      const k = Math.max(1, 1.4 / this.camera.aspect); // narrow (phone upright): further back
      this.camera.position.set(0, 0.75 * k, 1.05 * k);
      this.controls.target.set(0, 0.05, 0);
      this.controls.update();
    },

    // in the headset: in front of the user at table height
    placeForXR() {
      this.baseScale = MODEL_SIZE / this.size;
      this.root.scale.setScalar(this.baseScale);
      this.root.position.set(0, TABLE.y, TABLE.z);
      this.root.rotation.set(0, 0, 0);
      this.root.visible = true;
    },

    // phone AR: on the surface under the ring (or in front of the phone), facing the user
    placeOnDesk() {
      const cam = this.renderer.xr.getCamera();
      const head = new THREE.Vector3().setFromMatrixPosition(cam.matrixWorld);
      const target = new THREE.Vector3();
      if (this.reticle.visible) {
        target.setFromMatrixPosition(this.reticle.matrix);
      } else {
        const dir = new THREE.Vector3(0, 0, -1).applyQuaternion(new THREE.Quaternion().setFromRotationMatrix(cam.matrixWorld));
        target.copy(head).addScaledVector(dir, 0.6).add(new THREE.Vector3(0, -0.25, 0));
      }
      this.baseScale = DESK_SIZE / this.size;
      this.root.scale.setScalar(this.baseScale);
      this.root.position.copy(target).add(new THREE.Vector3(0, -this.bottom * this.baseScale, 0));
      this.root.rotation.set(0, this.yawOf(cam), 0);
      this.root.visible = true;
      this.placing = false;
      this.hintOn = true; // how to move it, for a few seconds
      clearTimeout(this.hintTimer);
      this.hintTimer = setTimeout(() => { this.hintOn = false; }, 7000);
    },

    // where a finger points on the table the model stands on (phone AR)
    fingerOnTable(clientX, clientY) {
      const cam = this.renderer.xr.getCamera().cameras?.[0];
      if (!cam) return null;
      const rect = this.$refs.ui.getBoundingClientRect();
      const ndc = new THREE.Vector2(((clientX - rect.left) / rect.width) * 2 - 1,
                                    -((clientY - rect.top) / rect.height) * 2 + 1);
      const ray = new THREE.Raycaster();
      ray.setFromCamera(ndc, cam);
      const tableY = this.root.position.y + this.bottom * this.root.scale.x;
      return ray.ray.intersectPlane(new THREE.Plane(Y_AXIS, -tableY), new THREE.Vector3());
    },

    resetView() {
      this.resetLayout();
      if (this.arPhone) this.placing = true;
      else if (this.renderer.xr.isPresenting) this.placeForXR();
      else this.placeForScreen();
    },

    scaleModel(k) {
      const s = Math.max(this.baseScale * 0.2, Math.min(1, this.root.scale.x * k));
      this.root.scale.setScalar(s);
    },

    turnModel(a) {
      this.root.quaternion.premultiply(yawQ(a));
    },

    async enter(mode) {
      const ui = this.$refs.ui;
      try {
        const session = await navigator.xr.requestSession(mode, {
          optionalFeatures: ["local-floor", "bounded-floor", "hit-test", "dom-overlay"],
          domOverlay: { root: ui },
        });
        const floor = !session.enabledFeatures || session.enabledFeatures.includes("local-floor");
        this.renderer.xr.setReferenceSpaceType(floor ? "local-floor" : "local");
        await this.renderer.xr.setSession(session);
        this.xrMode = mode;
        // a phone shows our page over the camera image (DOM overlay): taps instead of controllers
        this.arPhone = mode === "immersive-ar" && !!session.domOverlayState;
        this.scene.background = mode === "immersive-ar" ? null : new THREE.Color(SKY);
        if (this.arPhone) {
          this.root.visible = false;
          this.placing = true;
        } else {
          this.placeForXR();
        }
        if (mode === "immersive-ar" && session.requestHitTestSource) {
          session.requestReferenceSpace("viewer")
            .then((space) => session.requestHitTestSource({ space }))
            .then((src) => { this.hitSource = src; })
            .catch(() => {});
        }
        session.addEventListener("end", () => {
          this.xrMode = null;
          this.arPhone = false;
          this.placing = false;
          this.hitSource = null;
          this.reticle.visible = false;
          this.scene.background = new THREE.Color(SKY);
          this.placeForScreen();
          this.onResize();
        });
      } catch (e) {
        this.status = tr`VR nicht möglich: ${e.message || e}`;
      }
    },

    // ------------------------------------------------------------------ the simulation

    selectTour(id, fromStart) {
      const t = this.tourData.find((x) => x.id === id);
      if (!t) return;
      const changed = this.tour !== t;
      this.current = Object.freeze({ id: t.id, name: t.name, date: t.date });
      this.tour = t;
      if (fromStart) this.simT = 0;
      if (changed) {
        this.speed = speedFor(t.tl.duration);
        this.simDuration = t.tl.duration;
        this.metricOptions = METRICS.filter((m) => t.streams[m.key]?.some((v) => v != null))
          .map((m) => ({ value: m.key, label: m.label }));
        if (!this.metricOptions.some((o) => o.value === this.metric)) {
          this.metric = this.metricOptions[0]?.value ?? "ele";
        }
        this.buildProfile();
      }
      this.dot.visible = true;
      this.highlight();
      this.updateDot(true);
    },

    // the scrubber: jump to a moment of the tour (also while it plays)
    seek(v) {
      if (!this.tour) return;
      this.simT = Math.max(0, Math.min(this.tour.tl.duration, v));
      this.updateDot(true);
    },

    // only the selected tour on the model, or all again
    toggleSolo() {
      this.solo = !this.solo;
      this.highlight();
    },

    nextTour() {
      if (!this.tourData.length) return;
      const k = this.tourData.findIndex((t) => t.id === this.current?.id);
      this.selectTour(this.tourData[(k + 1) % this.tourData.length].id, true);
    },

    togglePlay() {
      if (!this.tour) return;
      if (this.simT >= this.tour.tl.duration) this.simT = 0;
      this.playing = !this.playing;
    },

    nextSpeed() {
      const k = SPEEDS.indexOf(this.speed);
      this.speed = SPEEDS[(k + 1) % SPEEDS.length];
    },

    nextMetric() {
      const opts = this.metricOptions.map((o) => o.value);
      if (opts.length) this.metric = opts[(opts.indexOf(this.metric) + 1) % opts.length];
    },

    // only y changes: terrain heights and line points from stored ground values (fast)
    nextExaggeration() {
      const k = EXAGGERATIONS.indexOf(this.exaggeration);
      this.exaggeration = EXAGGERATIONS[(k + 1) % EXAGGERATIONS.length];
      this.applyHeights();
      for (const t of this.tourData) if (t.line) t.line.geometry.setPositions(this.linePositions(t));
      this.updateDot(true);
    },

    // the running profile of the selected tour (as in the simulation in the details)
    buildProfile() {
      const t = this.tour, m = METRICS.find((x) => x.key === this.metric);
      if (!t || !m) { this.profile = null; return; }
      const values = t.streams[m.key] || [];
      const prof = profilePaths(t.tl, values, PROFILE_W, PROFILE_H);
      if (!prof) { this.profile = null; return; }
      const r = prof.range, total = t.tl.dist[t.tl.n - 1] || 1;
      const fmtV = (v) => (m.key === "speed" ? num(v, 1) : String(Math.round(v)));
      this.profile = Object.freeze({
        w: PROFILE_W, h: PROFILE_H, line: prof.line, area: prof.area, pts: prof.pts, filled: !!m.filled,
        stroke: m.stroke, unit: m.unit, hi: fmtV(r.max), lo: fmtV(r.min), total: `${num(total / 1000, 1)} km`,
      });
    },

    updateDot(now = false) {
      const t = this.tour;
      if (!t) return;
      const st = stateAt(t.tl, this.simT);
      if (st.lon == null || st.lat == null) return;
      this.dot.position.copy(this.pointAt(st.lon, st.lat, this.lift));
      this.state = st;
      const ts = performance.now();
      if (now || ts - (this.uiAt || 0) > 200) { // the overlay: a few updates a second suffice
        this.uiAt = ts;
        this.rows = simRows(t.tl, t.streams, st, { pace: t.pace, ranges: t.ranges });
        this.simShown = this.simT;
        this.clockLabel = `${fmtClock(st.tReal)} / ${fmtClock(t.tl.tReal[t.tl.n - 1])}`;
        this.cursorX = ((st.dist / (t.tl.dist[t.tl.n - 1] || 1)) * PROFILE_W).toFixed(1);
      }
    },

    // ------------------------------------------------------------------ picking

    pickAt(clientX, clientY, camera) {
      const rect = this.renderer.domElement.getBoundingClientRect();
      const ndc = new THREE.Vector2(((clientX - rect.left) / rect.width) * 2 - 1,
                                    -((clientY - rect.top) / rect.height) * 2 + 1);
      const ray = new THREE.Raycaster();
      ray.setFromCamera(ndc, camera);
      return this.pickRay(ray.ray);
    },

    // the tour point closest to the ray (by angle, so it works at any distance and scale)
    pickRay(ray) {
      this.root.updateMatrixWorld();
      const p = new THREE.Vector3(), to = new THREE.Vector3();
      let best = null, bestA = 0.03; // ~1.7°
      for (const t of this.tourData) {
        const step = Math.max(1, Math.floor(t.x.length / 600));
        for (let k = 0; k < t.x.length; k += step) {
          p.set(t.x[k], this.y(t.ground[k]) + this.lift, t.z[k]).applyMatrix4(this.root.matrixWorld);
          to.subVectors(p, ray.origin);
          const along = to.dot(ray.direction);
          if (along <= 0) continue;
          const a = ray.distanceToPoint(p) / along;
          if (a < bestA) { bestA = a; best = [t, k]; }
        }
      }
      if (!best) return false;
      const [t, k] = best;
      this.selectTour(t.id, false);
      this.simT = t.tl.tPlay[t.idx[k]] ?? 0; // the dot starts where you pointed
      this.updateDot(true);
      return true;
    },

    // ------------------------------------------------------------------ phone AR gestures

    gDown(e) {
      this.touches ??= new Map();
      this.touches.set(e.pointerId, { x: e.clientX, y: e.clientY });
      e.target.setPointerCapture?.(e.pointerId);
      this.gesture = this.gestureStart();
    },

    gestureStart() {
      const pts = [...this.touches.values()];
      const g = { n: pts.length, scale: this.root.scale.x, quat: this.root.quaternion.clone(), moved: 0,
                  t0: performance.now() };
      if (pts.length >= 2) {
        g.d = Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y);
        g.a = Math.atan2(pts[1].y - pts[0].y, pts[1].x - pts[0].x);
      } else if (pts.length === 1) {
        g.x = pts[0].x;
        g.y = pts[0].y;
        g.p0 = this.root.visible ? this.fingerOnTable(g.x, g.y) : null;
        g.r0 = this.root.position.clone();
      }
      return g;
    },

    gMove(e) {
      const p = this.touches?.get(e.pointerId);
      if (!p) return;
      p.x = e.clientX;
      p.y = e.clientY;
      const pts = [...this.touches.values()], g = this.gesture;
      if (pts.length >= 2 && g.n >= 2) {
        const d = Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y);
        const a = Math.atan2(pts[1].y - pts[0].y, pts[1].x - pts[0].x);
        this.root.scale.setScalar(Math.max(this.baseScale * 0.2, Math.min(1, g.scale * (d / Math.max(10, g.d)))));
        this.root.quaternion.copy(g.quat).premultiply(yawQ(-(a - g.a)));
        g.moved = 99;
      } else if (pts.length === 1 && g.n === 1) {
        g.moved = Math.max(g.moved, Math.hypot(p.x - g.x, p.y - g.y));
        const at = g.moved > 8 && g.p0 ? this.fingerOnTable(p.x, p.y) : null;
        if (at) { // one finger slides the model over the table
          this.root.position.x = g.r0.x + at.x - g.p0.x;
          this.root.position.z = g.r0.z + at.z - g.p0.z;
        }
      }
    },

    gUp(e) {
      if (!this.touches?.has(e.pointerId)) return;
      const g = this.gesture;
      this.touches.delete(e.pointerId);
      const tap = g && g.n === 1 && g.moved <= 8 && performance.now() - g.t0 < 500;
      this.gesture = this.gestureStart();
      if (!tap) return;
      if (this.placing || !this.root.visible) this.placeOnDesk();
      else this.pickAt(e.clientX, e.clientY, this.renderer.xr.getCamera().cameras?.[0] ?? this.camera);
    },

    // ------------------------------------------------------------------ headset input

    setupControllers() {
      this.hands = [];
      this.grips = {}; // handedness -> grip space
      this.panelHand = "left"; // the hand carrying the values (the legend sits on the other)
      const r = this.renderer;
      const models = new XRControllerModelFactory();
      models.path = "/static/vendor/webxr-profiles"; // Quest controllers, served by us
      for (let i = 0; i < 2; i++) {
        const c = r.xr.getController(i);
        c.userData = { pressed: [], grab: null };
        const grip = r.xr.getControllerGrip(i);
        grip.add(models.createControllerModel(grip));
        this.scene.add(grip);
        c.addEventListener("connected", (e) => {
          c.userData.source = e.data;
          c.userData.hand = e.data.handedness;
          c.userData.screen = e.data.targetRayMode === "screen";
          if (e.data.targetRayMode !== "tracked-pointer") return;
          c.userData.grip = grip;
          this.grips[c.userData.hand] = grip;
          this.dockPanels();
        });
        c.addEventListener("disconnected", () => { c.userData.source = null; });
        c.addEventListener("selectstart", () => this.onTrigger(c));
        c.addEventListener("squeezestart", () => this.grabStart(c));
        c.addEventListener("squeezeend", () => this.grabEnd(c));
        const ray = new THREE.Line(
          new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(), new THREE.Vector3(0, 0, -1)]),
          new THREE.LineBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.6 }));
        ray.scale.z = 3;
        ray.visible = false;
        c.userData.ray = ray;
        c.add(ray);
        c.addEventListener("connected", (e) => { ray.visible = e.data.targetRayMode === "tracked-pointer"; });
        this.scene.add(c);
        this.hands.push(c);
      }
    },

    onTrigger(c) {
      if (c.userData.screen) { // a phone without DOM overlay: taps arrive as XR "select"
        if (this.placing || !this.root.visible) this.placeOnDesk();
        return;
      }
      const ray = new THREE.Ray();
      ray.origin.setFromMatrixPosition(c.matrixWorld);
      ray.direction.set(0, 0, -1).applyMatrix4(new THREE.Matrix4().extractRotation(c.matrixWorld));
      if (this.pickRay(ray) && !this.playing) this.togglePlay();
    },

    // grip near a panel (that is not on this hand): take the panel. Otherwise the model: one
    // hand moves and turns it, two hands also scale and tilt it - around the user's head, so
    // the landscape can also stand upright in front of the eyes.
    grabStart(c) {
      const p = new THREE.Vector3().setFromMatrixPosition(c.matrixWorld);
      const panel = this.panelNear(c, p);
      if (panel) {
        c.userData.panelGrab = panel;
        (c.userData.grip || c).attach(panel.mesh); // follows the hand, keeps where it is
        return;
      }
      c.userData.grab = { p, yaw: this.yawOf(c), pos: this.root.position.clone(),
                          quat: this.root.quaternion.clone() };
      this.startTwoHand();
    },

    startTwoHand() {
      const both = this.hands.filter((h) => h.userData.grab);
      if (both.length !== 2) return;
      const [a, b] = both.map((h) => new THREE.Vector3().setFromMatrixPosition(h.matrixWorld));
      const [qa, qb] = both.map((h) => new THREE.Quaternion().setFromRotationMatrix(h.matrixWorld));
      const cam = this.renderer.xr.getCamera();
      this.twoHand = {
        a, b, qa, qb, mid: a.clone().add(b).multiplyScalar(0.5),
        head: new THREE.Vector3().setFromMatrixPosition(cam.matrixWorld),
        pos: this.root.position.clone(), quat: this.root.quaternion.clone(), scale: this.root.scale.x,
      };
    },

    grabEnd(c) {
      if (c.userData.panelGrab) {
        this.releasePanel(c, c.userData.panelGrab);
        c.userData.panelGrab = null;
        return;
      }
      c.userData.grab = null;
      this.twoHand = null;
      for (const h of this.hands) if (h.userData.grab) this.grabStart(h); // the other hand goes on
    },

    // a panel within reach of this controller that this hand does not carry already
    panelNear(c, p) {
      for (const panel of [this.tablet, this.legend]) {
        if (!panel || panel.mesh.parent === c.userData.grip) continue;
        const at = new THREE.Vector3().setFromMatrixPosition(panel.mesh.matrixWorld);
        if (at.distanceTo(p) < PANEL_REACH) return panel;
      }
      return null;
    },

    // let go near the other hand: it docks there (and the hands swap); elsewhere: it stays
    // in the room where it was put
    releasePanel(c, panel) {
      const at = new THREE.Vector3().setFromMatrixPosition(panel.mesh.matrixWorld);
      for (const [hand, grip] of Object.entries(this.grips)) {
        if (grip === c.userData.grip) continue;
        if (at.distanceTo(new THREE.Vector3().setFromMatrixPosition(grip.matrixWorld)) < PANEL_REACH * 1.4) {
          if (panel === this.tablet) this.panelHand = hand;
          else this.panelHand = hand === "left" ? "right" : "left";
          panel.docked = true;
          this.dockPanels();
          return;
        }
      }
      panel.docked = false;
      this.scene.attach(panel.mesh); // floats in the room
    },

    // panels onto their hands: the values on ``panelHand``, the legend on the other
    dockPanels() {
      const other = this.panelHand === "left" ? "right" : "left";
      for (const [key, hand] of [["tablet", this.panelHand], ["legend", other]]) {
        const grip = this.grips[hand];
        if (!grip) continue;
        if (!this[key]) this[key] = key === "tablet" ? canvasPlane(1024, 760, 0.22) : canvasPlane(640, 260, 0.13);
        const panel = this[key];
        if (panel.docked === false) continue; // put somewhere in the room: stays there
        const d = DOCK[key];
        grip.add(panel.mesh);
        panel.mesh.position.set(...d.pos);
        panel.mesh.rotation.set(d.rx, 0, 0);
        panel.docked = true;
      }
    },

    // Y held: the values to the other hand (and back home if they were put in the room)
    swapHands() {
      this.panelHand = this.panelHand === "left" ? "right" : "left";
      if (this.tablet) this.tablet.docked = true;
      if (this.legend) this.legend.docked = true;
      this.dockPanels();
    },

    yawOf(obj) {
      const e = new THREE.Euler().setFromQuaternion(
        new THREE.Quaternion().setFromRotationMatrix(obj.matrixWorld), "YXZ");
      return e.y;
    },

    updateGrab() {
      const both = this.hands.filter((h) => h.userData.grab);
      if (both.length === 2 && this.twoHand) {
        const g = this.twoHand;
        const [a, b] = both.map((h) => new THREE.Vector3().setFromMatrixPosition(h.matrixWorld));
        const [qa, qb] = both.map((h) => new THREE.Quaternion().setFromRotationMatrix(h.matrixWorld));
        const v0 = g.b.clone().sub(g.a), v1 = b.clone().sub(a);
        const axis = v1.clone().normalize();
        // the hands' line turning (swing) plus both wrists tilting about that line (twist)
        const swing = new THREE.Quaternion().setFromUnitVectors(v0.clone().normalize(), axis);
        const da = qa.clone().multiply(g.qa.clone().invert()), db = qb.clone().multiply(g.qb.clone().invert());
        const d = da.slerp(db, 0.5);
        const along = new THREE.Vector3(d.x, d.y, d.z).projectOnVector(axis);
        const twist = new THREE.Quaternion(along.x, along.y, along.z, d.w);
        if (twist.lengthSq() < 1e-9) twist.identity();
        else twist.normalize();
        const q = twist.multiply(swing);
        const s = Math.max(this.baseScale * 0.2, Math.min(1, g.scale * (v1.length() / Math.max(1e-3, v0.length()))));
        const k = s / g.scale;
        const mid = a.clone().add(b).multiplyScalar(0.5);
        // turn and scale around the head, and follow the hands
        this.root.position.copy(g.pos).sub(g.head).multiplyScalar(k).applyQuaternion(q).add(g.head)
          .add(mid.sub(g.mid));
        this.root.quaternion.copy(g.quat).premultiply(q);
        this.root.scale.setScalar(s);
        return;
      }
      if (both.length !== 1) return;
      const c = both[0], g = c.userData.grab;
      const p = new THREE.Vector3().setFromMatrixPosition(c.matrixWorld);
      const dyaw = this.yawOf(c) - g.yaw;
      const off = g.pos.clone().sub(g.p).applyAxisAngle(Y_AXIS, dyaw); // turn around the hand
      this.root.position.copy(p).add(off);
      this.root.quaternion.copy(g.quat).premultiply(yawQ(dyaw));
    },

    // the head's height above the model surface below it (room metres): sets the flying speed
    // (along the model's own "up", so it also works with the landscape tilted)
    heightAboveGround(head) {
      const local = this.root.worldToLocal(head.clone());
      const [px, py] = this.frameGeo.toPx(local.x, local.z);
      return (local.y - this.y(this.hf.at(px, py))) * this.root.scale.x;
    },

    // Google Earth VR style: the left stick flies where you look (forward/back, sideways), the
    // right stick turns around you and zooms (the world gets bigger/smaller around your head).
    // Buttons (Quest Touch): right A play/pause, B next tour, stick press tempo;
    // left X exaggeration, Y reset, stick press diagram metric.
    updateSticks(dt) {
      const cam = this.renderer.xr.getCamera();
      const head = new THREE.Vector3().setFromMatrixPosition(cam.matrixWorld);
      const q = new THREE.Quaternion().setFromRotationMatrix(cam.matrixWorld);
      const forward = new THREE.Vector3(0, 0, -1).applyQuaternion(q);
      const right = new THREE.Vector3(1, 0, 0).applyQuaternion(q);
      right.y = 0;
      right.normalize();
      const dead = (v) => (Math.abs(v) < 0.15 ? 0 : (v - Math.sign(v) * 0.15) / 0.85);
      for (const c of this.hands) {
        const gp = c.userData.source?.gamepad;
        if (!gp || c.userData.screen) continue;
        const ax = dead(gp.axes[2] ?? 0), ay = dead(gp.axes[3] ?? 0);
        if (c.userData.hand === "left") {
          if (ax || ay) {
            // faster high above the ground, slow close to it
            const speed = Math.min(400, Math.max(0.15, Math.abs(this.heightAboveGround(head)) * 1.2));
            const move = forward.clone().multiplyScalar(-ay).addScaledVector(right, ax).multiplyScalar(speed * dt);
            this.root.position.sub(move); // flying = the world moving the other way
          }
        } else {
          if (ax) { // turn yourself: the world turns the other way around your head
            const a = ax * dt * 1.4;
            this.root.position.sub(head).applyAxisAngle(Y_AXIS, a).add(head);
            this.root.quaternion.premultiply(yawQ(a));
          }
          if (ay) { // stick forward: zoom in (the world grows around you)
            const s0 = this.root.scale.x;
            const s = Math.max(this.baseScale * 0.2, Math.min(1, s0 * Math.exp(-ay * dt * 1.5)));
            this.root.position.sub(head).multiplyScalar(s / s0).add(head);
            this.root.scale.setScalar(s);
          }
        }
        const was = c.userData.pressed;
        const now = gp.buttons.map((b) => b.pressed);
        const hit = (i) => now[i] && !was[i];
        if (c.userData.hand === "right") {
          if (hit(4)) this.togglePlay();
          if (hit(5)) this.nextTour();
          if (hit(3)) this.nextSpeed();
        } else {
          if (hit(4)) this.nextExaggeration();
          if (hit(3)) this.nextMetric();
          // Y: short = reset, held = the panels change hands
          if (hit(5)) c.userData.yDown = { t: performance.now(), done: false };
          const y = c.userData.yDown;
          if (y && now[5] && !y.done && performance.now() - y.t > LONG_PRESS * 1000) {
            y.done = true;
            this.swapHands();
          }
          if (y && !now[5]) {
            if (!y.done) this.resetView();
            c.userData.yDown = null;
          }
        }
        c.userData.pressed = now;
      }
    },

    // ------------------------------------------------------------------ panels in the headset

    // the values panel (on a hand or in the room): like the simulation overlay - title, values,
    // running profile, button hints
    drawTablet() {
      const p = this.tablet;
      if (!p) return;
      const t = this.tour, rows = this.rows;
      const key = [t?.id, this.speed, this.exaggeration, this.metric, this.playing,
                   rows.map((r) => r.value).join(), this.cursorX].join("|");
      if (key === p.last) return;
      p.last = key;
      const ctx = p.canvas.getContext("2d"), W = 1024;
      ctx.clearRect(0, 0, W, 760);
      roundBox(ctx, 0, 0, W, 760, 40);
      ctx.textBaseline = "top";
      ctx.fillStyle = "#1f2937";
      ctx.font = "600 46px Inter, sans-serif";
      ctx.fillText((t?.name || tr("Trigger auf eine Tour")).slice(0, 34), 36, 30);
      ctx.font = "32px Inter, sans-serif";
      ctx.fillStyle = "#6E685E";
      ctx.fillText(t ? tr`${t.date} · ${this.playing ? tr("läuft") : "Pause"} · ${this.speed}× · Überhöhung ${this.exaggerationLabel}` : "", 36, 88);
      rows.forEach((r, j) => {
        const x = 36 + (j % 3) * 320, y = 150 + Math.floor(j / 3) * 92;
        ctx.fillStyle = r.color || "#6E685E";
        ctx.font = '44px "Material Icons"';
        ctx.fillText(r.icon, x, y + 10);
        ctx.fillStyle = "#6E685E";
        ctx.font = "24px Inter, sans-serif";
        ctx.fillText(r.label.toUpperCase(), x + 58, y);
        ctx.fillStyle = "#1f2937";
        ctx.font = "600 38px Inter, sans-serif";
        ctx.fillText(r.value, x + 58, y + 30);
      });
      const prof = this.profile;
      if (prof) {
        // below the last row of values (3 rows with heart rate), down to the hints
        const y0 = 150 + Math.ceil(rows.length / 3) * 92 + 16;
        const x0 = 36, w = W - 72, h = Math.max(110, 585 - y0), sx = w / PROFILE_W, sy = h / PROFILE_H;
        ctx.fillStyle = "rgba(110, 104, 94, 0.08)";
        ctx.fillRect(x0, y0, w, h);
        const path = () => {
          ctx.beginPath();
          prof.pts.forEach((q, j) => (j ? ctx.lineTo(x0 + q[0] * sx, y0 + q[1] * sy) : ctx.moveTo(x0 + q[0] * sx, y0 + q[1] * sy)));
        };
        if (prof.filled) {
          path();
          ctx.lineTo(x0 + prof.pts[prof.pts.length - 1][0] * sx, y0 + h);
          ctx.lineTo(x0 + prof.pts[0][0] * sx, y0 + h);
          ctx.closePath();
          ctx.fillStyle = "rgba(110, 104, 94, 0.2)";
          ctx.fill();
        }
        path();
        ctx.strokeStyle = prof.stroke;
        ctx.lineWidth = 5;
        ctx.stroke();
        const cx = x0 + this.cursorX * sx;
        ctx.beginPath();
        ctx.moveTo(cx, y0);
        ctx.lineTo(cx, y0 + h);
        ctx.strokeStyle = "#1f2937";
        ctx.lineWidth = 4;
        ctx.stroke();
        ctx.fillStyle = "#1f2937";
        ctx.font = "600 26px Inter, sans-serif";
        ctx.fillText(prof.hi, x0 + 8, y0 + 6);
        ctx.textBaseline = "bottom";
        ctx.fillText(prof.lo, x0 + 8, y0 + h - 6);
        ctx.textAlign = "right";
        ctx.fillStyle = "#6E685E";
        ctx.font = "26px Inter, sans-serif";
        ctx.fillText(`${prof.unit} · ${prof.total}`, x0 + w - 8, y0 + h - 6);
        ctx.textAlign = "left";
        ctx.textBaseline = "top";
      }
      ctx.fillStyle = "#6E685E";
      ctx.font = "28px Inter, sans-serif";
      ctx.fillText(tr("Links: X Überhöhung · Y zurück (halten: Tafel-Hand tauschen)"), 36, 600);
      ctx.fillText(tr("Stick: fliegen, wohin du schaust · drücken: Diagramm"), 36, 645);
      ctx.fillText(tr("Tafel mit der anderen Hand greifen: im Raum abstellen"), 36, 690);
      p.tex.needsUpdate = true;
    },

    drawLegend() {
      const p = this.legend;
      if (!p) return;
      const key = `${this.speed}|${this.playing}`;
      if (key === p.last) return;
      p.last = key;
      const ctx = p.canvas.getContext("2d");
      ctx.clearRect(0, 0, 640, 260);
      roundBox(ctx, 0, 0, 640, 260, 30);
      ctx.textBaseline = "top";
      ctx.fillStyle = "#1f2937";
      ctx.font = "600 34px Inter, sans-serif";
      ctx.fillText(tr`Rechts: A ${this.playing ? "Pause" : "Start"} · B nächste`, 26, 22);
      ctx.font = "30px Inter, sans-serif";
      ctx.fillStyle = "#6E685E";
      ctx.fillText(tr("Stick ↔ drehen · ↕ zoomen"), 26, 82);
      ctx.fillText(tr`Stick drücken: Tempo (${this.speed}×)`, 26, 132);
      ctx.fillText(tr("Trigger: Tour · Griff (beide): kippen"), 26, 182);
      p.tex.needsUpdate = true;
    },

    // ------------------------------------------------------------------ the loop

    frame(xrFrame) {
      const dt = Math.min(0.1, this.clock.getDelta());
      const r = this.renderer;
      if (r.xr.isPresenting) {
        this.updateSticks(dt);
        this.updateGrab();
        if (xrFrame && this.hitSource) { // phone AR: where a tap would put the model
          const hits = xrFrame.getHitTestResults(this.hitSource);
          const pose = hits[0]?.getPose(r.xr.getReferenceSpace());
          this.reticle.visible = !!pose && (this.placing || !this.root.visible);
          if (pose) this.reticle.matrix.fromArray(pose.transform.matrix);
        }
      } else {
        this.controls.update();
      }
      if (this.playing && this.tour) {
        const tl = this.tour.tl;
        this.simT = Math.min(tl.duration, this.simT + dt * this.speed);
        if (this.simT >= tl.duration) this.playing = false;
        this.updateDot();
      }
      if (this.dot) this.dot.scale.setScalar(DOT_ROOM / this.root.scale.x); // same size at any zoom
      // line widths in pixels need the size of what is drawn (one eye in the headset)
      if (r.xr.isPresenting) {
        const layer = r.xr.getSession()?.renderState.baseLayer;
        const eyes = r.xr.getCamera().cameras?.length || 1;
        if (layer) this.lineSize.set(layer.framebufferWidth / eyes, layer.framebufferHeight);
      } else {
        r.getDrawingBufferSize(this.lineSize);
      }
      for (const m of this.lineMaterials || []) m.resolution.copy(this.lineSize);
      this.panelTick = (this.panelTick || 0) + dt;
      if (this.panelTick > 0.2 && r.xr.isPresenting) {
        this.panelTick = 0;
        this.drawTablet();
        this.drawLegend();
      }
      r.render(this.scene, this.camera);
    },
  },
};
