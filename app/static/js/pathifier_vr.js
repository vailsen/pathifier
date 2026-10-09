// 3D/VR view of tours on terrain (three.js + WebXR, e.g. in the Meta Quest browser): the terrain
// as a table model from the DEM and imagery the maps use, the tours as tubes, a simulation dot.
// Without a headset it is a normal 3D view (drag to turn, scroll to zoom).
import * as THREE from "/static/vendor/three/three.module.min.js";
import { OrbitControls } from "/static/vendor/three/OrbitControls.js";
import { loadScript } from "/static/js/pathifier_style.js";
import { fmtClock, stateAt, timeline } from "/static/js/pathifier_sim.js";
import {
  EXAGGERATIONS, HeightField, TILE, decodeHeights, imageZoom, localFrame, lonLatToPx, pickGrid,
  thinIndices, trackBounds,
} from "/static/js/pathifier_vrgeo.js";

const MODEL_SIZE = 1.2; // m: the longer side of the table model
const TABLE = { y: 0.85, z: -0.75 }; // where the model appears in VR/MR (in front, table height)
const SIM_SECONDS = 60; // a tour replays in one minute
const SKY = 0xdfe8ee;
const BASE = 0x6b5b4b; // the model's sides
const MAX_POINTS = 800; // per tube
const absolute = (url) => (url.startsWith("/") ? location.origin + url : url);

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

export default {
  template: `
  <div class="pf-vr">
    <div ref="stage" class="pf-vr-stage"></div>
    <div class="pf-vr-bar">
      <q-btn flat round dense icon="arrow_back" @click="$emit('back')" aria-label="Zurück zur Karte" />
      <div class="pf-vr-title">
        <div class="pf-vr-heading">{{ heading }}</div>
        <div class="pf-vr-status">{{ status }}</div>
      </div>
      <q-space />
      <q-btn v-if="ready && modes.vr" unelevated no-caps color="primary" icon="view_in_ar" label="VR"
             class="pf-vr-enter" @click="enter('immersive-vr')" />
      <q-btn v-if="ready && modes.ar" unelevated no-caps color="primary" icon="table_restaurant"
             label="Auf den Tisch (MR)" class="pf-vr-enter" @click="enter('immersive-ar')" />
    </div>
    <div v-if="ready" class="pf-vr-panel">
      <div class="row items-center no-wrap q-gutter-x-xs">
        <q-btn round dense unelevated size="sm" color="primary" :icon="playing ? 'pause' : 'play_arrow'"
               @click="togglePlay" :disable="!current" aria-label="Simulation" />
        <div class="pf-vr-now">{{ nowLabel }}</div>
        <q-space />
        <q-btn flat dense no-caps size="sm" icon="height" :label="exaggerationLabel" @click="nextExaggeration">
          <q-tooltip>Überhöhung</q-tooltip></q-btn>
        <q-btn flat round dense size="sm" icon="center_focus_strong" @click="resetView" aria-label="Ansicht zurücksetzen" />
      </div>
      <div class="pf-vr-list">
        <div v-for="t in tours" :key="t.id" class="pf-vr-tour" :class="{ 'pf-vr-tour--on': current && current.id === t.id }"
             @click="selectTour(t.id, true)">
          <span class="pf-vr-swatch" :style="{ background: t.color }"></span>
          <span class="ellipsis">{{ t.name }}</span>
          <span class="pf-vr-date">{{ t.date }}</span>
        </div>
      </div>
      <div class="pf-vr-help">
        Mit Brille: <b>Griff</b> packt das Modell (beide Hände: größer/kleiner), <b>Sticks</b> drehen,
        zoomen und verschieben, <b>Trigger</b> auf eine Tour wählt sie, <b>A</b> Start/Pause, <b>B</b> nächste Tour,
        <b>X</b> Überhöhung, <b>Y</b> zurücksetzen.
      </div>
    </div>
  </div>`,

  props: {
    items: Array, // [{id, name, color, date}]
    mapConfig: Object,
    simId: Number, // start the simulation of this tour
    heading: String,
  },

  data() {
    return { status: "Lade Touren …", ready: false, modes: { vr: false, ar: false }, tours: [],
             current: null, playing: false, simT: 0, exaggeration: 1.5, nowLabel: "" };
  },

  computed: {
    exaggerationLabel() { return `${String(this.exaggeration).replace(".", ",")}×`; },
  },

  async mounted() {
    this.setupRenderer();
    if (navigator.xr) {
      const [vr, ar] = await Promise.all(["immersive-vr", "immersive-ar"].map(
        (m) => navigator.xr.isSessionSupported(m).catch(() => false)));
      this.modes = { vr, ar };
    }
    try {
      await this.build();
    } catch (e) {
      this.status = `Fehler: ${e.message || e}`;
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
    setupRenderer() {
      const el = this.$refs.stage;
      const r = new THREE.WebGLRenderer({ antialias: true, alpha: true });
      r.setPixelRatio(Math.min(2, window.devicePixelRatio || 1));
      r.setSize(el.clientWidth, el.clientHeight);
      r.xr.enabled = true;
      r.xr.setReferenceSpaceType("local-floor");
      el.appendChild(r.domElement);
      this.renderer = r;
      const scene = new THREE.Scene();
      scene.background = new THREE.Color(SKY);
      scene.add(new THREE.HemisphereLight(0xffffff, 0x8a7f70, 1.6));
      const sun = new THREE.DirectionalLight(0xffffff, 1.8);
      sun.position.set(-1, 2, 1); // from the north-west, like map hillshading
      scene.add(sun);
      this.scene = scene;
      this.camera = new THREE.PerspectiveCamera(50, el.clientWidth / el.clientHeight, 0.01, 100);
      this.controls = new OrbitControls(this.camera, r.domElement);
      this.controls.enableDamping = true;
      this.root = new THREE.Group(); // the model: scaled, moved and turned as a whole
      scene.add(this.root);
      this.onResize = () => {
        if (r.xr.isPresenting) return;
        this.camera.aspect = el.clientWidth / el.clientHeight;
        this.camera.updateProjectionMatrix();
        r.setSize(el.clientWidth, el.clientHeight);
      };
      window.addEventListener("resize", this.onResize);
      r.domElement.addEventListener("click", (e) => this.pickAt(e));
      this.clock = new THREE.Clock();
      this.setupControllers();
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
      if (!tours.length) throw new Error("keine Tour mit Strecke");
      const bounds = trackBounds(tours.map((t) => t.streams));
      if (!bounds) throw new Error("keine Positionen");

      // 2. the terrain: DEM tiles -> one height field
      this.status = "Lade Gelände …";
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

      // 3. imagery for the surface (satellite if there is one)
      this.status = "Lade Luftbild …";
      const texture = await this.loadImagery(grid);

      // 4. meshes
      this.status = "Baue Modell …";
      this.buildTerrain(texture);
      // the heavy part (streams, meshes) stays outside Vue's reactivity; the list gets a copy
      this.tourData = tours.map((t) => ({ ...t, tl: timeline(t.streams) }));
      this.tours = this.tourData.map((t) => ({ id: t.id, name: t.name, color: t.color, date: t.date }));
      this.buildTubes();
      this.placeForScreen();
      const area = `${(this.frameGeo.width / 1000).toFixed(1)} × ${(this.frameGeo.depth / 1000).toFixed(1)} km`;
      this.status = `${tours.length} ${tours.length === 1 ? "Tour" : "Touren"} · ${area}`
        + (this.items.length > tours.length ? ` · ${this.items.length - tours.length} ohne Strecke` : "");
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
      const bottom = -this.frameGeo.width * 0.015;
      const sp = new Float32Array(edge.length * 6), idx = [];
      edge.forEach((k, e) => {
        sp.set([pos.array[k * 3], pos.array[k * 3 + 1], pos.array[k * 3 + 2],
                pos.array[k * 3], bottom, pos.array[k * 3 + 2]], e * 6);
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

    // a point of a tour on the terrain surface (the DEM, not the GPS elevation: no floating)
    pointAt(lon, lat, lift) {
      const [px, py] = lonLatToPx(lon, lat, this.grid.z);
      const [x, z] = this.frameGeo.toLocal(px, py);
      return new THREE.Vector3(x, this.y(this.hf.at(px, py)) + lift, z);
    },

    buildTubes() {
      for (const t of this.tourData) {
        if (t.mesh) {
          this.root.remove(t.mesh);
          t.mesh.geometry.dispose();
        }
      }
      const size = Math.max(this.frameGeo.width, this.frameGeo.depth);
      this.radius = size / 450;
      for (const t of this.tourData) {
        const s = t.streams;
        const idx = thinIndices(s.lat, s.lon, MAX_POINTS);
        if (idx.length < 2) continue;
        const pts = idx.map((i) => this.pointAt(s.lon[i], s.lat[i], this.radius));
        const curve = new THREE.CatmullRomCurve3(pts, false, "centripetal");
        const geo = new THREE.TubeGeometry(curve, Math.min(2000, pts.length * 2), this.radius, 6, false);
        const mat = new THREE.MeshLambertMaterial({ color: t.color, emissive: t.color, emissiveIntensity: 0.35 });
        t.mesh = new THREE.Mesh(geo, mat);
        t.mesh.userData.tourId = t.id;
        this.root.add(t.mesh);
      }
      if (!this.dot) {
        this.dot = new THREE.Group();
        const ball = new THREE.Mesh(new THREE.SphereGeometry(1, 20, 14),
                                    new THREE.MeshLambertMaterial({ color: 0xffffff, emissive: 0xffffff, emissiveIntensity: 0.4 }));
        const pin = new THREE.Mesh(new THREE.CylinderGeometry(0.18, 0.18, 8, 8),
                                   new THREE.MeshBasicMaterial({ color: 0x1f2937 }));
        pin.position.y = 4;
        this.dot.add(ball, pin);
        this.dot.visible = false;
        this.root.add(this.dot);
      }
      this.dot.scale.setScalar(this.radius * 2.6);
      this.highlight();
    },

    // the chosen tour stands out, the others step back
    highlight() {
      for (const t of this.tourData) {
        if (!t.mesh) continue;
        const on = !this.current || this.current.id === t.id;
        t.mesh.material.transparent = !on;
        t.mesh.material.opacity = on ? 1 : 0.45;
        t.mesh.scale.setScalar(1);
      }
    },

    // the model on screen: centred, the camera looking at it from the south, a bit above
    placeForScreen() {
      const s = MODEL_SIZE / Math.max(this.frameGeo.width, this.frameGeo.depth);
      this.baseScale = s;
      this.root.scale.setScalar(s);
      this.root.position.set(0, 0, 0);
      this.root.rotation.set(0, 0, 0);
      const k = Math.max(1, 1.4 / this.camera.aspect); // narrow (phone upright): further back
      this.camera.position.set(0, 0.75 * k, 1.05 * k);
      this.controls.target.set(0, 0.05, 0);
      this.controls.update();
    },

    // in the headset: in front of the user at table height
    placeForXR() {
      const s = MODEL_SIZE / Math.max(this.frameGeo.width, this.frameGeo.depth);
      this.baseScale = s;
      this.root.scale.setScalar(s);
      this.root.position.set(0, TABLE.y, TABLE.z);
      this.root.rotation.set(0, 0, 0);
    },

    resetView() {
      if (this.renderer.xr.isPresenting) this.placeForXR();
      else this.placeForScreen();
    },

    async enter(mode) {
      try {
        const session = await navigator.xr.requestSession(mode, {
          requiredFeatures: ["local-floor"], optionalFeatures: ["bounded-floor"],
        });
        await this.renderer.xr.setSession(session);
        this.scene.background = mode === "immersive-ar" ? null : new THREE.Color(SKY);
        this.placeForXR();
        session.addEventListener("end", () => {
          this.scene.background = new THREE.Color(SKY);
          this.placeForScreen();
          this.onResize();
        });
      } catch (e) {
        this.status = `VR nicht möglich: ${e.message || e}`;
      }
    },

    selectTour(id, fromStart) {
      const t = this.tourData.find((x) => x.id === id);
      if (!t) return;
      this.current = Object.freeze({ id: t.id, name: t.name, date: t.date });
      this.tour = t;
      if (fromStart) this.simT = 0;
      this.dot.visible = true;
      this.highlight();
      this.updateDot();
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

    nextExaggeration() {
      const k = EXAGGERATIONS.indexOf(this.exaggeration);
      this.exaggeration = EXAGGERATIONS[(k + 1) % EXAGGERATIONS.length];
      this.applyHeights();
      this.buildTubes();
      this.updateDot();
    },

    updateDot() {
      const t = this.tour;
      if (!t) return;
      const st = stateAt(t.tl, this.simT);
      if (st.lon == null || st.lat == null) return;
      this.dot.position.copy(this.pointAt(st.lon, st.lat, this.radius * 2.6));
      const km = ((st.dist ?? 0) / 1000).toFixed(1).replace(".", ",");
      this.nowLabel = `${t.name} · ${km} km · ${fmtClock(st.tReal)}`;
      this.panelText = [t.name, t.date, `${km} km · ${fmtClock(st.tReal)}`
        + (st.ele != null ? ` · ${Math.round(st.ele)} m` : "")];
    },

    // clicks on screen: pick a tour under the pointer
    pickAt(e) {
      const rect = this.renderer.domElement.getBoundingClientRect();
      const ndc = new THREE.Vector2(((e.clientX - rect.left) / rect.width) * 2 - 1,
                                    -((e.clientY - rect.top) / rect.height) * 2 + 1);
      const ray = new THREE.Raycaster();
      ray.setFromCamera(ndc, this.camera);
      this.pickWith(ray);
    },

    pickWith(ray) {
      const meshes = this.tourData.map((t) => t.mesh).filter(Boolean);
      const hit = ray.intersectObjects(meshes, false)[0];
      if (!hit) return false;
      const t = this.tourData.find((x) => x.id === hit.object.userData.tourId);
      // start the dot where the ray hit the tour
      const local = this.root.worldToLocal(hit.point.clone());
      const s = t.streams;
      let best = 0, bestD = Infinity;
      for (let i = 0; i < s.lat.length; i += Math.max(1, Math.floor(s.lat.length / 2000))) {
        if (s.lat[i] == null) continue;
        const p = this.pointAt(s.lon[i], s.lat[i], 0);
        const d = (p.x - local.x) ** 2 + (p.z - local.z) ** 2;
        if (d < bestD) { bestD = d; best = i; }
      }
      this.selectTour(t.id, false);
      this.simT = t.tl.tPlay[best] ?? 0;
      this.updateDot();
      return true;
    },

    // ------------------------------------------------------------------ headset input

    setupControllers() {
      this.hands = [];
      const r = this.renderer;
      for (let i = 0; i < 2; i++) {
        const c = r.xr.getController(i);
        c.userData = { pressed: [], grab: null };
        c.addEventListener("connected", (e) => {
          c.userData.source = e.data;
          c.userData.hand = e.data.handedness;
          if (c.userData.hand === "left") this.attachPanel(c);
        });
        c.addEventListener("disconnected", () => { c.userData.source = null; });
        c.addEventListener("selectstart", () => this.onTrigger(c));
        c.addEventListener("squeezestart", () => this.grabStart(c));
        c.addEventListener("squeezeend", () => this.grabEnd(c));
        const ray = new THREE.Line(
          new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(), new THREE.Vector3(0, 0, -1)]),
          new THREE.LineBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.6 }));
        ray.scale.z = 3;
        c.add(ray);
        this.scene.add(c);
        this.hands.push(c);
      }
    },

    onTrigger(c) {
      const ray = new THREE.Raycaster();
      const m = new THREE.Matrix4().extractRotation(c.matrixWorld);
      ray.ray.origin.setFromMatrixPosition(c.matrixWorld);
      ray.ray.direction.set(0, 0, -1).applyMatrix4(m);
      if (this.pickWith(ray) && !this.playing) this.togglePlay();
    },

    // grip: the model follows the hand (position and turn); both grips: scale with the distance
    grabStart(c) {
      const p = new THREE.Vector3().setFromMatrixPosition(c.matrixWorld);
      c.userData.grab = { p, yaw: this.yawOf(c), pos: this.root.position.clone(), rot: this.root.rotation.y };
      const both = this.hands.filter((h) => h.userData.grab);
      if (both.length === 2) {
        const [a, b] = both.map((h) => new THREE.Vector3().setFromMatrixPosition(h.matrixWorld));
        this.twoHand = { d: a.distanceTo(b), scale: this.root.scale.x };
      }
    },

    grabEnd(c) {
      c.userData.grab = null;
      this.twoHand = null;
      // the other hand continues from here
      for (const h of this.hands) if (h.userData.grab) this.grabStart(h);
    },

    yawOf(obj) {
      const e = new THREE.Euler().setFromQuaternion(
        new THREE.Quaternion().setFromRotationMatrix(obj.matrixWorld), "YXZ");
      return e.y;
    },

    updateGrab() {
      const both = this.hands.filter((h) => h.userData.grab);
      if (both.length === 2 && this.twoHand) {
        const [a, b] = both.map((h) => new THREE.Vector3().setFromMatrixPosition(h.matrixWorld));
        const k = a.distanceTo(b) / Math.max(1e-3, this.twoHand.d);
        this.root.scale.setScalar(Math.max(this.baseScale * 0.2, Math.min(this.baseScale * 60, this.twoHand.scale * k)));
        return;
      }
      if (both.length !== 1) return;
      const c = both[0], g = c.userData.grab;
      const p = new THREE.Vector3().setFromMatrixPosition(c.matrixWorld);
      const dyaw = this.yawOf(c) - g.yaw;
      // turn around the hand, then follow it
      const off = g.pos.clone().sub(g.p).applyAxisAngle(new THREE.Vector3(0, 1, 0), dyaw);
      this.root.position.copy(p).add(off);
      this.root.rotation.y = g.rot + dyaw;
    },

    // thumbsticks and buttons (Quest Touch: axes 2/3, A/X = 4, B/Y = 5)
    updateSticks(dt) {
      const head = this.renderer.xr.getCamera();
      const yaw = this.yawOf(head);
      for (const c of this.hands) {
        const gp = c.userData.source?.gamepad;
        if (!gp) continue;
        const ax = gp.axes[2] ?? 0, ay = gp.axes[3] ?? 0;
        const dead = (v) => (Math.abs(v) < 0.15 ? 0 : v);
        if (c.userData.hand === "right") {
          this.root.rotation.y -= dead(ax) * dt * 1.2;
          const k = Math.exp(-dead(ay) * dt * 1.2);
          this.root.scale.setScalar(Math.max(this.baseScale * 0.2, Math.min(this.baseScale * 60, this.root.scale.x * k)));
        } else {
          // move the model like moving oneself: forward brings the far part closer
          const v = new THREE.Vector3(-dead(ax), 0, -dead(ay)).applyAxisAngle(new THREE.Vector3(0, 1, 0), yaw);
          this.root.position.addScaledVector(v, dt * 0.6);
        }
        const was = c.userData.pressed;
        const now = gp.buttons.map((b) => b.pressed);
        const hit = (i) => now[i] && !was[i];
        if (c.userData.hand === "right") {
          if (hit(4)) this.togglePlay();
          if (hit(5)) this.nextTour();
        } else {
          if (hit(4)) this.nextExaggeration();
          if (hit(5)) this.resetView();
        }
        c.userData.pressed = now;
      }
    },

    // a small panel on the left controller: the tour and where the dot is
    attachPanel(c) {
      if (this.panel) return;
      const canvas = document.createElement("canvas");
      canvas.width = 512;
      canvas.height = 192;
      const tex = new THREE.CanvasTexture(canvas);
      tex.colorSpace = THREE.SRGBColorSpace;
      const mesh = new THREE.Mesh(new THREE.PlaneGeometry(0.16, 0.06),
                                  new THREE.MeshBasicMaterial({ map: tex, transparent: true }));
      mesh.position.set(0, 0.06, -0.05);
      mesh.rotation.x = -0.6;
      c.add(mesh);
      this.panel = { canvas, tex, last: "" };
    },

    drawPanel() {
      const p = this.panel;
      if (!p) return;
      const lines = this.panelText || ["Trigger auf eine Tour", "A: Start/Pause · B: nächste", "X: Überhöhung · Y: zurück"];
      const key = lines.join("|");
      if (key === p.last) return;
      p.last = key;
      const ctx = p.canvas.getContext("2d");
      ctx.clearRect(0, 0, 512, 192);
      ctx.fillStyle = "rgba(255,255,255,0.92)";
      ctx.beginPath();
      ctx.roundRect(0, 0, 512, 192, 28);
      ctx.fill();
      ctx.fillStyle = "#1f2937";
      ctx.font = "600 40px Inter, sans-serif";
      ctx.fillText(lines[0].slice(0, 24), 24, 60);
      ctx.font = "32px Inter, sans-serif";
      ctx.fillStyle = "#6E685E";
      lines.slice(1).forEach((l, i) => ctx.fillText(l.slice(0, 30), 24, 112 + i * 44));
      p.tex.needsUpdate = true;
    },

    // ------------------------------------------------------------------ the loop

    frame() {
      const dt = Math.min(0.1, this.clock.getDelta());
      if (this.renderer.xr.isPresenting) {
        this.updateSticks(dt);
        this.updateGrab();
      } else {
        this.controls.update();
      }
      if (this.playing && this.tour) {
        const tl = this.tour.tl;
        this.simT = Math.min(tl.duration, this.simT + (dt * tl.duration) / SIM_SECONDS);
        if (this.simT >= tl.duration) this.playing = false;
        this.updateDot();
      }
      this.panelTick = (this.panelTick || 0) + dt;
      if (this.panelTick > 0.25) {
        this.panelTick = 0;
        this.drawPanel();
      }
      this.renderer.render(this.scene, this.camera);
    },
  },
};
