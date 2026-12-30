// Detail view of one item: full-resolution map + linked ECharts (hover <-> marker,
// zoom range <-> highlighted segment) and the one-time map screenshot for the thumbnail.
import * as maplibregl from "/static/vendor/maplibre/maplibre-gl.mjs";
import {
  LAYERS_DEFAULT, applyLayers, darkBasemap, layerMenu, loadStyle, setTerrain, setupOverlays,
} from "/static/js/pathifier_style.js";
import { setupKnown } from "/static/js/pathifier_known.js";
import { ensurePhotoImage, layoutPhotos } from "/static/js/pathifier_photos.js";
import { onThemeChange, palette, sunCss } from "/static/js/pathifier_theme.js";
import { skySymbols, sunLabel, sunPhase, sunStrip } from "/static/js/pathifier_data.js";
import {
  GRADES, SPEEDS, bearing, fmtClock, fmtPace, gradeAt, gradeClass, indexAt, metricGradient, profilePaths, scaleColor,
  simRows, stateAt, timeline, turnTowards, valueRange,
} from "/static/js/pathifier_sim.js";
import {
  baseStyle, canCopy, canShareFile, compose, copyImage, download, fileName, gradeShares, layoutFor, orientation,
  profileImage, profileOf, renderMap, shareFile, toBlob,
} from "/static/js/pathifier_share.js";
import { DEC, LOCALE, tr, tpl, SHORT_MONTH } from "/static/js/pathifier_i18n.js";

const CLOCK = new Intl.DateTimeFormat(LOCALE, { hour: "2-digit", minute: "2-digit" });
// what the simulation can colour the route by (and show in its running profile)
const SIM_METRICS = [
  { key: "ele", label: tr("Höhe"), icon: "landscape" },
  { key: "hr", label: tr("Puls"), icon: "favorite" },
  { key: "speed", label: tr("Tempo"), icon: "speed" },
];
const PROFILE_W = 260, PROFILE_H = 54;
// the simulation camera: lower and further away than before - steep terrain clipped the view
const SIM_CAM = { pitch: 55, zoom: 14.8 };
const SIM_CAM_KEY = "pf-sim-cam";
function loadSimCam() {
  try {
    const v = JSON.parse(localStorage.getItem(SIM_CAM_KEY) || "null");
    if (v && Number.isFinite(v.pitch) && Number.isFinite(v.zoom)) return { pitch: v.pitch, zoom: v.zoom };
  } catch { /* private mode */ }
  return { ...SIM_CAM };
}

const METRICS = [
  { key: "ele", label: tr("Höhe"), unit: "m", color: "#6E685E", area: true },
  { key: "speed", label: tr("Tempo"), unit: "km/h", color: "#1D4ED8" },
  { key: "hr", label: tr("Puls"), unit: "bpm", color: "#DC2626" },
  { key: "cadence", label: tr("Kadenz"), unit: "rpm", color: "#0F766E" },
  { key: "power", label: tr("Leistung"), unit: "W", color: "#C77700" },
];
// the same metrics on a dark background: lighter tones of the same hues (elevation: muted)
const DARK_METRIC = { speed: "#6F9BF2", hr: "#F07A7A", cadence: "#3DBFAE", power: "#E5A443" };
const THUMB_W = 480, THUMB_H = 320;
// the share picture's choices, per device
function loadShareOpts() {
  const d = { base: "map", relief: true, contours: false, photos: true, sky: true };
  try { return { ...d, ...JSON.parse(localStorage.getItem("pf-share-tour") || "{}") }; } catch { return d; }
}
// photos for the picture: spread over the tour (the order is the tour's)
function spread(list, n) {
  if (list.length <= n) return list;
  return Array.from({ length: n }, (_, k) => list[Math.round((k * (list.length - 1)) / (n - 1))]);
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

// hours on the time axis as 1:30
function fmtHours(h) {
  const m = Math.round(h * 60);
  return `${Math.floor(m / 60)}:${String(m % 60).padStart(2, "0")}`;
}

function fmtDuration(s) {
  const t = Math.round(s / 60), h = Math.floor(t / 60), m = t % 60; // 3 h 59.8 min = 4 h 00
  return h ? `${h} h ${String(m).padStart(2, "0")} min` : `${m} min`;
}

export default {
  template: tpl(`
  <div class="pf-detail column q-gutter-y-md">
    <div ref="frame" class="pf-detail-map"><div ref="map" style="position:absolute; inset:0"></div>
      <div v-if="hasDem || offer.satellite || canSim" class="pf-map-tools pf-map-tools--detail">
        <q-btn v-if="canSim" round dense unelevated size="sm" :color="sim ? 'primary' : 'white'" :text-color="sim ? 'white' : 'grey-9'"
               :icon="sim ? 'stop' : 'play_arrow'" @click="sim ? stopSim() : startSim()" aria-label="Simulation"
               class="pf-sim-start"><q-tooltip>{{ sim ? 'Simulation beenden' : 'Simulation (Nachfahren in 3D)' }}</q-tooltip></q-btn>
        <!-- 3D: the terrain on this map, or the tour as a 3D model (also in VR) -->
        <q-btn v-if="hasDem || canSim" round dense unelevated size="sm" :color="threeD ? 'primary' : 'white'"
               :text-color="threeD ? 'white' : 'grey-9'" icon="view_in_ar" aria-label="3D" class="pf-tool-3d">
          <q-tooltip>3D-Gelände, 3D-Modell und VR</q-tooltip>
          <q-menu anchor="top left" self="top right" :offset="[6, 0]">
            <div class="pf-layer-menu column q-pa-sm pf-3d-menu">
              <q-toggle v-if="hasDem" dense size="sm" label="3D-Gelände auf der Karte" :model-value="threeD"
                        @update:model-value="toggle3d" class="pf-3d-terrain" />
              <q-btn v-if="canSim" flat dense no-caps align="left" icon="view_in_ar" label="3D-Modell / VR öffnen"
                     class="pf-tool-vr" :class="{ 'q-mt-sm': hasDem }" v-close-popup @click="openVr" />
              <div v-if="canSim" class="pf-menu-note">Die Tour als 3D-Modell – auch in VR/MR (Meta Quest)</div>
            </div>
          </q-menu>
        </q-btn>
        ${layerMenu("sm")}
      </div>
      <div v-if="sim" class="pf-sim-stats">
        <div v-for="r in sim.rows" :key="r.key" class="pf-sim-stat">
          <q-icon :name="r.icon" size="16px" :style="{ color: r.color || '#6E685E' }" />
          <div><span>{{ r.label }}</span><b>{{ r.value }}</b></div>
        </div>
      </div>
      <div v-if="sim && simProfile" class="pf-sim-profile">
        <div class="row items-center no-wrap q-gutter-x-xs">
          <q-btn-toggle v-model="simMetric" :options="simMetricOptions" no-caps unelevated dense rounded
                        size="xs" toggle-color="primary" color="white" text-color="grey-8" />
          <q-space />
          <span class="pf-sim-range">{{ simProfile.unit }}</span>
        </div>
        <div class="pf-sim-plot">
        <div class="pf-sim-yaxis"><span>{{ simProfile.hi }}</span><span>{{ simProfile.lo }}</span></div>
        <svg :viewBox="'0 0 ' + simProfile.w + ' ' + simProfile.h" preserveAspectRatio="none" class="pf-sim-chart">
          <path v-if="simProfile.filled" :d="simProfile.area" fill="rgba(110, 104, 94, 0.18)" />
          <path :d="simProfile.line" fill="none" :stroke="simProfile.stroke" stroke-width="2"
                vector-effect="non-scaling-stroke" />
          <line :x1="sim.x" :x2="sim.x" y1="0" :y2="simProfile.h" stroke="currentColor" stroke-width="1.5"
                vector-effect="non-scaling-stroke" />
        </svg>
        </div>
        <div class="pf-sim-xaxis"><span>0 km</span><span>Distanz</span><span>{{ simProfile.total }}</span></div>
      </div>
      <div v-if="sim" class="pf-sim-bar">
        <q-btn round dense unelevated size="sm" color="primary" :icon="sim.playing ? 'pause' : 'play_arrow'"
               @click="togglePlay" :aria-label="sim.playing ? 'Pause' : 'Abspielen'" class="pf-sim-play" />
        <!-- the scrubber; the two red markers on it set the part a video covers -->
        <div ref="scrub" class="pf-sim-scrub">
          <div class="pf-rec-span" :style="{ left: pct(recRange.min) + '%', width: (pct(recRange.max) - pct(recRange.min)) + '%' }"></div>
          <q-slider :model-value="sim.t" :min="0" :max="sim.duration" :step="0" dense color="primary"
                    class="pf-sim-seek" @update:model-value="seek" />
          <div class="pf-rec-mark" :style="{ left: pct(recRange.min) + '%' }" @pointerdown.stop.prevent="dragMark('min', $event)">
            <q-tooltip>Video ab hier (ziehen)</q-tooltip></div>
          <div class="pf-rec-mark pf-rec-mark--end" :style="{ left: pct(recRange.max) + '%' }" @pointerdown.stop.prevent="dragMark('max', $event)">
            <q-tooltip>Video bis hier (ziehen)</q-tooltip></div>
        </div>
        <q-btn-dropdown flat dense no-caps size="sm" icon="videocam" class="pf-sim-cam">
          <div class="q-px-md q-pt-sm q-pb-xs" style="width: 220px">
            <div class="text-caption">Neigung <span class="pf-muted">{{ simCam.pitch }}°</span></div>
            <q-slider v-model="simCam.pitch" :min="0" :max="80" :step="1" dense color="primary"
                      @update:model-value="camChanged" class="pf-sim-pitch" />
            <div class="text-caption">Abstand</div>
            <q-slider :model-value="18 - simCam.zoom" :min="1" :max="6" :step="0.1" dense color="primary"
                      @update:model-value="(v) => { simCam.zoom = 18 - v; camChanged(); }" class="pf-sim-dist" />
            <template v-if="threeD">
              <div class="text-caption">Überhöhung <span class="pf-muted">{{ exaggeration.toFixed(1).replace('.', DEC) }}×</span></div>
              <q-slider v-model="exaggeration" :min="1" :max="3" :step="0.1" dense color="primary"
                        @update:model-value="setExaggeration" />
            </template>
            <q-btn flat dense no-caps size="sm" label="Standard" icon="restart_alt" @click="resetCam" />
          </div>
          <q-tooltip>Kamera: Neigung, Abstand{{ threeD ? ", Überhöhung" : "" }} – auch Mausrad, rechte Maustaste ziehen, zwei Finger</q-tooltip>
        </q-btn-dropdown>
        <q-btn flat round dense size="sm" icon="fiber_manual_record" class="text-negative pf-sim-rec"
               @click="startRecording" :disable="!!exporting" aria-label="Video aufnehmen">
          <q-tooltip>Markierten Teil als Video aufnehmen (1080p, 30 fps, {{ recLabel }}) – die Simulation spielt ihn dabei ab. Handy hochkant: Hochformat-Video, quer: Querformat</q-tooltip></q-btn>
        <q-btn flat dense no-caps size="sm" :label="sim.speed + '×'" class="pf-sim-speed" @click="nextSpeed">
          <q-tooltip>Tempo der Wiedergabe (antippen: schneller)</q-tooltip></q-btn>
      </div>
      <div v-if="exporting" class="pf-sim-export">
        <q-circular-progress :value="exporting.progress" size="30px" :thickness="0.2" color="negative" show-value
                             font-size="9px" />
        <div class="pf-sim-export-text">
          <b>Aufnahme läuft</b> – die Simulation spielt den markierten Teil jetzt ab und wird dabei
          aufgenommen. Bitte den Browser im Vordergrund lassen, bis das Video gespeichert ist.
          Das Diagramm (Höhe/Puls/Tempo) lässt sich währenddessen umschalten.
          <span v-if="exporting.portrait">Hochformat-Video – für Querformat das Handy vor dem Start quer halten.</span>
        </div>
        <q-btn flat dense no-caps size="sm" label="Abbrechen" @click="cancelRecording" />
      </div>
      <div v-if="recNote" class="pf-sim-export pf-sim-export--note">
        <q-icon :name="recNote.ok ? 'check_circle' : 'error'" size="20px" :class="recNote.ok ? 'text-positive' : 'text-negative'" />
        <div class="pf-sim-export-text">{{ recNote.text }}</div>
        <q-btn flat round dense size="sm" icon="close" @click="recNote = null" />
      </div>
    </div>
    <div v-if="metrics.length" class="column q-gutter-y-xs">
      <div class="row items-center q-gutter-sm">
        <q-btn-toggle v-model="metric" :options="metrics" no-caps unelevated dense rounded size="sm"
                      toggle-color="primary" color="white" text-color="grey-8" class="pf-metric-toggle" />
        <q-space />
        <!-- the x axis: along the distance (default) or over the time (recorded tours only) -->
        <q-btn-toggle v-if="hasTime" v-model="xMode" no-caps unelevated dense rounded size="sm"
                      toggle-color="primary" color="white" text-color="grey-8" class="pf-x-toggle"
                      :options="[{ label: 'Distanz', value: 'dist' }, { label: 'Zeit', value: 'time' }]" />
        <div v-if="segment" class="text-caption pf-muted">
          Auswahl: {{ segment }}
          <q-btn flat dense round size="xs" icon="close" @click="resetZoom" aria-label="Auswahl aufheben" />
        </div>
      </div>
      <div ref="chart" class="pf-detail-chart"></div>
    </div>
    <!-- day and night during the tour: the sky from a little before the start to a little after
         the end (the filter's strip, zoomed in), start / end lines, sunrise and sunset -->
    <div v-if="sky" class="pf-sky" data-pf="sky">
      <div class="pf-sky-head">
        <q-icon name="wb_twilight" size="18px" class="pf-muted" />
        <span class="pf-sky-title">Tag &amp; Nacht</span>
        <span class="pf-muted pf-sky-summary">{{ sky.summary }}</span>
      </div>
      <!-- pointer on the strip = a moment of the tour: cursor on the map and in the chart
           (and the other way round, see setCursor) -->
      <div ref="skyFrame" class="pf-sky-frame" @pointerdown="skyDown" @pointermove="skyMove" @pointerleave="skyLeave">
        <div class="pf-sky-strip" :style="{ background: sky.css }">
          <q-icon v-for="m in sky.symbols" :key="m.x" :name="m.icon" size="16px" class="pf-sun-mark"
                  :class="'pf-sun-mark--' + m.tone" :style="{ left: (m.x * 100) + '%' }" />
          <!-- before the start / after the end: a thinner, paler band -->
          <div class="pf-sky-trim" :style="{ left: 0, width: sky.startX + '%' }"></div>
          <div class="pf-sky-trim" :style="{ left: sky.endX + '%', right: 0 }"></div>
        </div>
        <div v-for="e in sky.events" :key="e.t" class="pf-sky-event" :class="['pf-sky-event--' + e.key, 'pf-sky-at--' + e.align]"
             :style="{ left: e.x + '%' }">
          <span v-if="e.shown" class="pf-sky-event-label"><q-icon :name="e.icon" size="14px" />{{ e.text }}</span>
          <q-tooltip>{{ e.label }} {{ e.text }}</q-tooltip>
        </div>
        <div v-for="m in sky.marks" :key="m.key" class="pf-sky-mark" :class="'pf-sky-mark--' + m.side" :style="{ left: m.x + '%' }">
          <span class="pf-sky-mark-label">{{ m.label }} {{ m.text }}</span>
        </div>
        <div v-if="skyCursor" class="pf-sky-cursor" :class="'pf-sky-at--' + skyCursor.align" :style="{ left: skyCursor.x + '%' }">
          <span class="pf-sky-cursor-label">{{ skyCursor.text }}</span>
        </div>
      </div>
    </div>
    <div v-if="error" class="text-negative">{{ error }}</div>
    <!-- the tour as one picture (header "Teilen"): preview right away, follows every option -->
    <q-dialog v-model="shareOpen" class="pf-share-dialog" @hide="closeShare">
      <q-card class="pf-share-card">
        <q-card-section class="q-pb-none"><div class="text-h6">Tour teilen</div>
          <div class="pf-muted text-sm">Ein Bild mit Karte, Kennzahlen und Höhenprofil – zum Weiterschicken.</div></q-card-section>
        <q-card-section class="q-pb-none">
          <div class="pf-share-frame" :class="{ 'pf-share-frame--busy': shareBusy }">
            <img v-if="shareImage" :src="shareImage.url" class="pf-share-preview" alt="Vorschau" @click="shareViewer = true" title="Groß ansehen" />
            <div v-else class="pf-share-placeholder pf-muted text-sm">{{ shareBusy ? 'Bild entsteht …' : '' }}</div>
            <q-spinner v-if="shareBusy" size="34px" color="primary" class="pf-share-spinner" />
          </div>
        </q-card-section>
        <q-card-section>
          <q-input dense outlined v-model="shareTitle" label="Titel im Bild" maxlength="80" class="q-mb-md pf-share-title"
                   @update:model-value="shareOptsChanged" />
          <div class="pf-muted text-xs q-mb-xs">Karte</div>
          <q-option-group dense inline v-model="shareOpts.base" :options="shareBases" class="pf-share-base" />
          <template v-if="offer.dem">
            <div class="pf-muted text-xs q-mt-md q-mb-xs">Gelände</div>
            <q-checkbox dense v-model="shareOpts.relief" label="Relief" class="pf-share-relief" />
            <q-checkbox dense v-model="shareOpts.contours" label="Höhenlinien" class="q-ml-md pf-share-contours" />
          </template>
          <template v-if="photos.length || sky">
            <div class="pf-muted text-xs q-mt-md q-mb-xs">Dazu</div>
            <q-checkbox v-if="photos.length" dense v-model="shareOpts.photos" label="Fotos der Tour" class="pf-share-photos q-mr-md" />
            <q-checkbox v-if="sky" dense v-model="shareOpts.sky" label="Tag & Nacht" class="pf-share-sky" />
          </template>
          <div v-if="shareError" class="text-negative text-sm q-mt-sm">{{ shareError }}</div>
          <div v-if="shareNote" class="text-positive text-sm q-mt-sm">{{ shareNote }}</div>
        </q-card-section>
        <q-card-actions align="right" class="pf-share-actions">
          <q-btn flat no-caps label="Schließen" v-close-popup />
          <q-btn v-if="shareCopy" flat no-caps icon="content_copy" label="Kopieren" :disable="!shareImage || shareBusy" @click="copyShareImage" class="pf-share-copy" />
          <q-btn flat no-caps icon="download" label="Speichern" :disable="!shareImage || shareBusy" @click="downloadImage" class="pf-share-download" />
          <q-btn v-if="shareCan" unelevated no-caps color="primary" icon="ios_share" label="Teilen" :disable="!shareImage || shareBusy" @click="sendImage" class="pf-share-send" />
        </q-card-actions>
      </q-card>
    </q-dialog>
    <q-dialog v-model="shareViewer" maximized class="pf-share-viewer">
      <div class="pf-share-viewer-box" :class="{ 'pf-share-viewer-box--full': shareFull }" @click.self="shareViewer = false">
        <img v-if="shareImage" :src="shareImage.url" alt="Bild" @click="shareFull = !shareFull" />
        <q-btn round unelevated icon="close" color="white" text-color="black" class="pf-share-viewer-close" @click="shareViewer = false" aria-label="Schließen" />
      </div>
    </q-dialog>
  </div>`),

  props: {
    itemId: Number,
    mapConfig: Object, // {basemap, dem}: see app/maps.py
    color: { type: String, default: "#2F6B4F" },
    needsThumbnail: Boolean,
    photos: { type: Array, default: () => [] }, // [{id, lon, lat}] of the viewer's Immich photos
    pace: { type: Boolean, default: false }, // tempo as min/km (runners) instead of km/h
    // cadence on foot: steps per minute (the watch records strides - one foot - per minute)
    steps: { type: Boolean, default: false },
    title: { type: String, default: "" }, // name and date, shown in the simulation video
    // saved segments this tour rides A -> B: [{id, name, label, start (unix at A), elapsed_s}]
    known: { type: Array, default: () => [] },
    daylight: { type: Boolean, default: false }, // a recorded tour: show day and night during it
  },

  emits: ["thumbnail", "photo", "segment"],

  data() {
    return { DEC, metrics: [], metric: "ele", xMode: "dist", hasTime: false, segment: "", error: "", hasDem: false, threeD: false,
      canSim: false, sim: null, speeds: SPEEDS, exaggeration: 1.5, simCam: loadSimCam(),
      simMetric: "ele", simMetricOptions: [], simProfile: null, exporting: null, recNote: null,
      recRange: { min: 0, max: 1 },
      offer: { satellite: false, dem: false }, layers: { ...LAYERS_DEFAULT },
      shareOpen: false, shareOpts: loadShareOpts(), shareBusy: false, shareError: "", shareNote: "", shareImage: null,
      shareCan: false, shareCopy: canCopy(), shareViewer: false, shareFull: false, shareToken: 0, shareTitle: "",
      sky: null, skyCursor: null };
  },

  computed: {
    shareBases() {
      return [{ label: tr("Karte"), value: "map" }, ...(this.offer.satellite ? [{ label: tr("Satellit"), value: "satellite" }] : [])];
    },
    // the marked part and how long its video will be at the current tempo
    recLabel() {
      const v = (this.recRange.max - this.recRange.min) / (this.sim?.speed || 1);
      return tr`${fmtClock(v)} Min.`;
    },
  },

  watch: {
    simMetric() { if (this.sim) this.colorBy(); },
    metric() { this.renderChart(); },
    xMode() { this.renderChart(); },
    pace() { this.renderChart(); },
    known() { this.drawKnown(); },
    shareOpts: { deep: true, handler() { this.shareOptsChanged(); } },
  },

  async mounted() {
    const [style, streams] = await Promise.all([
      loadStyle(this.mapConfig).then((r) => r.style),
      fetch(`/api/items/${this.itemId}`, { credentials: "same-origin" })
        .then((r) => (r.ok ? r.json() : Promise.reject(new Error(r.statusText))))
        .catch((e) => {
          this.error = tr("Detaildaten konnten nicht geladen werden.");
          return null;
        }),
    ]);
    this.streams = streams;
    if (streams && this.daylight) this.sky = this.skyInfo(streams);
    this.map = new maplibregl.Map({
      container: this.$refs.map,
      style,
      center: [10.5, 47.8],
      zoom: 6,
      attributionControl: { compact: true },
      // the screenshot (thumbnail) and the video read the canvas: MapLibre >= 5 takes it here
      canvasContextAttributes: { preserveDrawingBuffer: true },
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
      this.metrics = METRICS.filter((m) => streams[m.key]?.some((v) => v != null))
        .map((m) => ({ label: this.metricOf(m.key).label, value: m.key }));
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
        this.knownReady = true; // ... and without the segment hints
        this.drawKnown();
      });
    } else {
      this.drawPhotos();
      this.knownReady = true;
      this.drawKnown();
    }
  },

  unmounted() {
    if (this.photoFrame) cancelAnimationFrame(this.photoFrame);
    this.offTheme?.();
    if (this.rec) this.finishRecording(null, true);
    if (this.simFrame) cancelAnimationFrame(this.simFrame);
    if (this.onStripHover) document.removeEventListener("pf-photo-hover", this.onStripHover);
    this.resizeObserver?.disconnect();
    this.chart?.dispose();
    this.map?.remove();
  },

  methods: {
    // ---------------------------------------------------------------- share as a picture
    // info from Python (detail._share_info): title, kicker, when, stats, notes, gear, created
    openShare(info) {
      if (!this.streams?.lat?.length || !this.map) return;
      this.shareInfo = info || {};
      this.shareTitle = this.shareInfo.title || "";
      if (this.shareOpts.base === "satellite" && !this.offer.satellite) this.shareOpts.base = "map";
      this.dropShareImage();
      this.shareError = "";
      this.shareNote = "";
      this.shareOpen = true;
      this.makeShareImage();
    },
    closeShare() {
      this.shareToken++; // a picture still being made is dropped
      this.shareBusy = false;
      this.dropShareImage();
    },
    shareOptsChanged() {
      try { localStorage.setItem("pf-share-tour", JSON.stringify(this.shareOpts)); } catch { /* private mode */ }
      if (!this.shareOpen) return;
      clearTimeout(this.shareTimer);
      this.shareTimer = setTimeout(() => this.makeShareImage(), 250);
    },
    dropShareImage() {
      if (this.shareImage) URL.revokeObjectURL(this.shareImage.url);
      this.shareImage = null;
    },
    async makeShareImage() {
      const token = ++this.shareToken;
      this.shareBusy = true;
      this.shareError = "";
      try {
        const blob = await this.buildShareImage();
        if (token !== this.shareToken) return; // options changed meanwhile: a newer one comes
        const name = fileName(this.shareTitle || this.shareInfo.title || "Tour");
        this.dropShareImage();
        this.shareImage = Object.freeze({ blob, name, url: URL.createObjectURL(blob) });
        this.shareCan = canShareFile(blob, name);
      } catch (e) {
        if (token !== this.shareToken) return;
        console.error(e);
        this.shareError = tr`Bild fehlgeschlagen: ${e.message || e}`;
      } finally {
        if (token === this.shareToken) this.shareBusy = false;
      }
    },
    downloadImage() { if (this.shareImage) download(this.shareImage.blob, this.shareImage.name); },
    async sendImage() {
      try {
        await shareFile(this.shareImage.blob, this.shareImage.name, this.shareTitle || "Tour");
      } catch (e) {
        if (e?.name !== "AbortError") this.shareError = tr`Teilen nicht möglich: ${e.message || e}`;
      }
    },
    async copyShareImage() {
      try {
        await copyImage(this.shareImage.blob);
        this.shareNote = tr("Bild in der Zwischenablage");
      } catch (e) {
        this.shareError = tr`Kopieren nicht möglich: ${e.message || e}`;
      }
    },
    // the picture: the map (landscape or portrait after the tour's shape) with the tour,
    // the figures, equipment, a few photos and the profile coloured by grade
    async buildShareImage() {
      const s = this.streams, info = this.shareInfo;
      const coords = [];
      for (let i = 0; i < s.lat.length; i++) if (s.lat[i] != null && s.lon[i] != null) coords.push([s.lon[i], s.lat[i]]);
      if (coords.length < 2) throw new Error(tr("Keine Strecke"));
      const first = coords[0], last = coords[coords.length - 1];
      const loop = Math.hypot(first[0] - last[0], (first[1] - last[1]) * 1.5) < 0.002; // ~150 m
      const points = loop ? [{ lon: first[0], lat: first[1], kind: "end" }]
        : [{ lon: first[0], lat: first[1], kind: "start" }, { lon: last[0], lat: last[1], kind: "end" }];
      const prof = profileOf(s);
      const photoIds = this.shareOpts.photos ? spread(this.photos.map((p) => p.id), 5) : [];
      const gear = info.gear || [];
      const layout = layoutFor(orientation(coords), {
        gear: gear.length > 0, photos: photoIds.length, surfaces: false, profile: prof.length > 1, stats: (info.stats || []).length,
        sky: !!(this.sky && this.shareOpts.sky),
      });
      const top = layout.kind === "landscape" ? 210 : 230; // the title sits on the map
      const [mapCanvas, echarts] = await Promise.all([
        renderMap(baseStyle(this.map), {
          coords, points, box: layout.map, pad: { top, bottom: 70, left: 60, right: 60 }, config: this.mapConfig,
          layers: { base: this.shareOpts.base, relief: !!this.shareOpts.relief && this.offer.dem,
                    contours: !!this.shareOpts.contours && this.offer.dem },
        }),
        prof.length > 1 ? loadEcharts() : null,
      ]);
      const profilePng = echarts && layout.profile ? profileImage(echarts, prof, layout.profile.w, layout.profile.h) : null;
      const canvas = await compose(layout, mapCanvas, {
        title: this.shareTitle.trim() || info.title || "Tour", kicker: info.kicker || "", when: info.when || "",
        stats: info.stats || [], notes: info.notes || [], gear,
        photos: photoIds.map((id) => `/api/immich/preview/${id}`),
        profile: profilePng, grades: gradeShares(prof), surfaces: [], stops: [], sky: this.sky,
        created: info.created || new Intl.DateTimeFormat(LOCALE, { day: "numeric", month: SHORT_MONTH, year: "numeric" }).format(new Date()),
      });
      return toBlob(canvas);
    },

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
      const dark = darkBasemap(this.mapConfig);
      const outline = dark ? "#ECE6DA" : "#1f2937";
      this.map.addLayer({ id: "track-casing", type: "line", source: "track",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": dark ? "#12110E" : "#ffffff", "line-width": 7, "line-opacity": 0.8 } });
      this.map.addLayer({ id: "track", type: "line", source: "track",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": this.color, "line-width": 4 } });
      this.map.addLayer({ id: "segment", type: "line", source: "segment",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": outline, "line-width": 6 } });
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
      this.knownLayer = setupKnown(this.map, { before: "track-casing",
        onActivate: (id) => this.$emit("segment", { id }) });
      this.map.on("click", (e) => {
        if (this.map.getLayer("photos") && this.map.queryRenderedFeatures(e.point, { layers: ["photos"] }).length) return;
        this.knownLayer.click(e);
      });

      // map hover -> chart tooltip
      this.map.on("mousemove", (e) => {
        if (!this.chart || this.sim) return; // during the simulation: no hover search (lag)
        const idx = this.nearestIndex(e.lngLat, e.point);
        if (idx == null) {
          this.chart.dispatchAction({ type: "hideTip" });
          this.setCursor(null);
          return;
        }
        this.setCursor(idx);
        this.showTipAt(idx);
      });
    },

    // ------------------------------------------------------------ simulation

    // Light on purpose (phones): the dot is a DOM marker (no GeoJSON re-tiling per frame),
    // the trail is a gradient on the existing track line (GPU only), and the Vue overlay
    // (slider, stats) is updated a few times a second, not every frame.
    // the simulation camera: tilt and distance, kept in this browser; wheel/pinch and tilting
    // gestures on the map change it too
    camChanged() {
      try { localStorage.setItem(SIM_CAM_KEY, JSON.stringify(this.simCam)); } catch { /* private mode */ }
      if (this.sim && !this.sim.playing) this.drawSim(true);
    },

    resetCam() {
      this.simCam = { ...SIM_CAM };
      this.camChanged();
    },


    // during the simulation the camera follows the dot every frame (MapLibre's own wheel/pinch
    // would be cancelled by that): our own gestures set distance and tilt instead -
    // wheel or pinch = distance, right-drag or two fingers up/down = tilt
    camGestures(on) {
      const el = this.map.getCanvasContainer();
      const handlers = [this.map.scrollZoom, this.map.touchZoomRotate, this.map.touchPitch];
      if (!on) {
        for (const [type, fn] of this.camHandlers || []) el.removeEventListener(type, fn);
        this.camHandlers = null;
        handlers.forEach((h) => h.enable());
        return;
      }
      handlers.forEach((h) => h.disable());
      const clamp = () => {
        this.simCam.zoom = Math.round(Math.max(12, Math.min(17, this.simCam.zoom)) * 100) / 100;
        this.simCam.pitch = Math.round(Math.max(0, Math.min(80, this.simCam.pitch)));
        if (this.sim && !this.sim.playing) this.drawSim(true);
        clearTimeout(this.camSaveTimer);
        this.camSaveTimer = setTimeout(() => this.camChanged(), 400);
      };
      let touch = null;
      const two = (e) => {
        const [a, b] = [e.touches[0], e.touches[1]];
        return { d: Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY), y: (a.clientY + b.clientY) / 2 };
      };
      const list = [
        ["wheel", (e) => { e.preventDefault(); this.simCam.zoom -= e.deltaY * 0.0025; clamp(); }],
        ["touchstart", (e) => { if (e.touches.length === 2) touch = { ...two(e), zoom: this.simCam.zoom, pitch: this.simCam.pitch }; }],
        ["touchmove", (e) => {
          if (!touch || e.touches.length !== 2) return;
          e.preventDefault();
          const now = two(e);
          this.simCam.zoom = touch.zoom + Math.log2(now.d / Math.max(1, touch.d));
          this.simCam.pitch = touch.pitch - (now.y - touch.y) * 0.4;
          clamp();
        }],
        ["touchend", () => { touch = null; }],
        ["contextmenu", (e) => e.preventDefault()],
        ["mousedown", (e) => {
          if (e.button !== 2) return;
          // the moves of a drag go to the document (the map captures the pointer)
          const doc = e.target.ownerDocument, y0 = e.clientY, p0 = this.simCam.pitch;
          const move = (ev) => { this.simCam.pitch = p0 - (ev.clientY - y0) * 0.4; clamp(); };
          const up = () => {
            doc.removeEventListener("mousemove", move);
            doc.removeEventListener("mouseup", up);
          };
          doc.addEventListener("mousemove", move);
          doc.addEventListener("mouseup", up);
        }],
      ];
      for (const [type, fn] of list) el.addEventListener(type, fn, { passive: false });
      this.camHandlers = list;
    },

    startSim() {
      this.tl ??= timeline(this.streams);
      if (!this.tl.n) return;
      this.simT = 0;
      this.sim = { playing: true, t: 0, speed: 30, duration: this.tl.duration, rows: [], x: 0 };
      this.knownLayer?.visible(false);
      // always with aerial imagery and 2x exaggeration; stopSim restores the previous view
      this.simWas = { threeD: this.threeD, base: this.layers.base, exaggeration: this.exaggeration };
      if (this.offer.satellite && this.layers.base !== "satellite") this.setLayer("base", "satellite");
      this.setExaggeration(2);
      if (this.hasDem && !this.threeD) this.toggle3d();
      this.camGestures(true);
      if (!this.map.getLayer("track-sim-trail")) {
        this.map.addLayer({ id: "track-sim-trail", type: "line", source: "track",
          layout: { "line-cap": "round", "line-join": "round" },
          paint: { "line-width": 5, "line-gradient": this.trailGradient(0) } });
      }
      if (!this.map.getSource("sim-dot")) {
        this.map.addSource("sim-dot", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
        this.map.addLayer({ id: "track-sim-dot", type: "circle", source: "sim-dot",
          paint: { "circle-radius": 8, "circle-color": this.color, "circle-stroke-color": "#ffffff",
                   "circle-stroke-width": 3, "circle-pitch-alignment": "map" } });
      }
      this.recRange = { min: 0, max: this.tl.duration };
      this.simMetricOptions = SIM_METRICS
        .filter((m) => (m.key !== "speed" || this.tl.timed) && this.streams[m.key]?.some((v) => v != null))
        .map((m) => ({ label: m.label, value: m.key, icon: m.icon }));
      if (!this.simMetricOptions.find((m) => m.value === this.simMetric)) {
        this.simMetric = this.simMetricOptions[0]?.value ?? "ele";
      }
      // the value rows are coloured on their own scale each (blue = low .. red = high)
      this.simRanges = { ele: valueRange(this.streams.ele || []), hr: valueRange(this.streams.hr || []),
                         speed: valueRange(this.streams.speed || []) };
      this.colorBy();
      const first = [this.tl.lon[0], this.tl.lat[0]];
      this.simBearing = bearing(first, this.lookAhead(0));
      this.simLast = null;
      this.simStatsAt = this.simTrailAt = this.simTipAt = this.simUiAt = 0;
      this.drawSim(true);
      const step = (ts) => {
        if (!this.sim) return;
        const dt = this.simLast == null ? 0 : Math.min(0.25, (ts - this.simLast) / 1000);
        this.simLast = ts;
        if (this.rec) {
          this.recordStep(ts);
        } else if (this.sim.playing) {
          this.simT = Math.min(this.sim.duration, this.simT + dt * this.sim.speed);
          if (this.simT >= this.sim.duration) this.sim.playing = false;
          this.drawSim(false, dt, ts);
        }

        this.simFrame = requestAnimationFrame(step);
      };
      this.simFrame = requestAnimationFrame(step);
    },

    // the part still ahead is veiled; the covered part shows the route's colours
    trailGradient(frac) {
      const f = Math.min(0.999999, Math.max(1e-6, frac));
      return ["step", ["line-progress"], "rgba(255, 255, 255, 0)", f, "rgba(255, 255, 255, 0.6)"];
    },

    simValues(key) {
      return key === "speed" && this.pace
        ? this.streams.speed.map((v) => (v != null && v >= 2 ? 60 / v : null)) : this.streams[key] || [];
    },

    fmtMetric(key, v) {
      if (v == null) return "–";
      if (key === "ele") return `${Math.round(v)} m`;
      if (key === "hr") return `${Math.round(v)} bpm`;
      return this.pace ? fmtPace(v) : `${v.toFixed(1).replace(".", DEC)} km/h`;
    },

    // the route coloured by the chosen metric (blue = low .. red = high) + the running profile
    colorBy() {
      const key = this.simMetric, values = this.streams[key] || [];
      const grad = metricGradient(this.tl, values);
      this.map.setPaintProperty("track", "line-gradient", grad ? grad.expr : null);
      this.simRange = grad?.range ?? null;
      const shown = this.simValues(key); // pace: min/km, the scale turned round
      const prof = profilePaths(this.tl, shown, PROFILE_W, PROFILE_H);
      if (!prof || !grad) { this.simProfile = null; return; }
      const r = grad.range, total = this.tl.dist[this.tl.n - 1] || 1;
      const stops = [];
      for (let s = 0; s <= 40; s++) {
        const i = Math.round((s / 40) * (this.tl.n - 1));
        stops.push([this.tl.dist[i] / total, scaleColor(values[i], r.lo, r.hi)]);
      }
      const lo = key === "speed" && this.pace ? r.max : r.min, hi = key === "speed" && this.pace ? r.min : r.max;
      this.simProfile = {
        w: PROFILE_W, h: PROFILE_H, line: prof.line, area: prof.area, stops, pts: prof.pts,
        filled: key === "ele", stroke: { ele: "#6E685E", hr: "#E34948", speed: "#2A78D6" }[key],
        lo: this.fmtMetric(key, key === "speed" && this.pace ? 60 / lo : lo),
        hi: this.fmtMetric(key, key === "speed" && this.pace ? 60 / hi : hi),
        unit: { ele: tr("Höhe (m)"), hr: tr("Puls (bpm)"), speed: this.pace ? tr("Tempo (min/km)") : tr("Tempo (km/h)") }[key],
        total: `${(total / 1000).toFixed(1).replace(".", DEC)} km`,
        loColor: scaleColor(r.lo, r.lo, r.hi), hiColor: scaleColor(r.hi, r.lo, r.hi),
      };
      if (this.sim) this.drawSim(true);
    },

    nextSpeed() {
      if (this.rec) return;
      const k = SPEEDS.indexOf(this.sim.speed);
      this.sim.speed = SPEEDS[(k + 1) % SPEEDS.length];
    },

    togglePlay() {
      if (!this.sim || this.rec) return;
      if (!this.sim.playing && this.simT >= this.sim.duration) this.simT = 0; // from the start
      this.sim.playing = !this.sim.playing;
    },

    seek(v) {
      if (!this.sim || this.rec) return; // the recording runs on its own clock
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
      this.map.getSource("sim-dot")?.setData({ type: "Feature", properties: {},
        geometry: { type: "Point", coordinates: pos } });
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
        center: pos, bearing: this.simBearing, pitch: this.simCam.pitch, zoom: this.simCam.zoom,
        padding: { top: Math.round(h * 0.35), bottom: 0, left: 0, right: 0 },
      });
      if (jump || ts - this.simStatsAt > 200) {
        this.simStatsAt = ts;
        this.sim.rows = this.simRows(st);
        this.sim.x = ((st.dist / (tl.dist[tl.n - 1] || 1)) * PROFILE_W).toFixed(1);
      }
      if (this.chart && (jump || ts - this.simTipAt > 250)) {  // the chart follows along
        this.simTipAt = ts;
        this.showTipAt(st.i);
      }
    },

    // the values at one state (screen overlay and video)
    simRows(st) {
      return simRows(this.tl, this.streams, st, { pace: this.pace, ranges: this.simRanges });
    },

    // ------------------------------------------------------------ video

    pct(t) {
      return this.sim?.duration ? (100 * t) / this.sim.duration : 0;
    },

    // drag a video marker along the scrubber
    dragMark(which, e) {
      const rect = this.$refs.scrub.getBoundingClientRect();
      const doc = e.target.ownerDocument;
      const move = (ev) => {
        const f = Math.min(1, Math.max(0, (ev.clientX - rect.left) / rect.width));
        const t = f * this.sim.duration;
        this.recRange = which === "min"
          ? { min: Math.min(t, this.recRange.max - 1), max: this.recRange.max }
          : { min: this.recRange.min, max: Math.max(t, this.recRange.min + 1) };
        this.seek(this.recRange[which]); // the map shows where the marker sits
      };
      const up = () => {
        doc.removeEventListener("pointermove", move);
        doc.removeEventListener("pointerup", up);
      };
      doc.addEventListener("pointermove", move);
      doc.addEventListener("pointerup", up);
    },

    // Recording: the visible simulation plays the marked part; every frame it draws becomes
    // exactly one video frame (timestamps k/30 s), so the video is smooth even if the screen
    // stutters. Map + overlays are composed onto a 1920 x 1080 canvas and encoded in the
    // browser (WebCodecs H.264, else VP9/AV1, in MP4) - nothing goes to the server.
    async startRecording() {
      if (this.rec) return;
      this.recNote = null;
      // the phone's orientation decides: held upright -> 9:16 video, sideways (or a desktop) -> 16:9
      const portrait = window.innerHeight > window.innerWidth;
      const W = portrait ? 1080 : 1920, H = portrait ? 1920 : 1080, FPS = 30;
      // what the browser says it supports is not always what works (a GPU H.264 encoder may
      // still fail with "The given encoding is not supported"): test-encode one frame each
      const found = await this.probeEncoder(W, H, FPS);
      if (!found) {
        this.recNote = { ok: false, text: tr("Dieser Browser kann keine Videos erstellen – bitte ein aktuelles Chrome, Edge, Safari oder Firefox verwenden.") };
        return;
      }
      const [config, muxCodec] = found;
      let Muxer, ArrayBufferTarget;
      try {
        ({ Muxer, ArrayBufferTarget } = await import("/static/vendor/mp4-muxer/mp4-muxer.mjs"));
      } catch (e) {
        this.recNote = { ok: false, text: tr`Video-Modul nicht ladbar: ${e.message || e}` };
        return;
      }
      const muxer = new Muxer({ target: new ArrayBufferTarget(), fastStart: "in-memory",
                                video: { codec: muxCodec, width: W, height: H } });
      const rec = { muxer, k: 0, failed: null, FPS, pending: null, ratio: this.map.getPixelRatio(),
                    codec: { avc: "H.264", vp9: "VP9", av1: "AV1" }[muxCodec] };
      rec.encoder = new VideoEncoder({
        output: (chunk, meta) => muxer.addVideoChunk(chunk, meta),
        error: (e) => { rec.failed = e; },
      });
      rec.encoder.configure(config);
      rec.out = document.createElement("canvas");
      rec.out.width = W;
      rec.out.height = H;
      // while recording the map itself has the video's shape (cropping would move the dot -
      // kept in the lower part of the view - off the spot), and it is drawn sharper
      await this.shapeMap(W / H);
      const h = this.$refs.map.clientHeight || 400;
      this.map.setPixelRatio(Math.min(3, Math.max(window.devicePixelRatio || 1, H / h)));
      this.rec = rec;
      this.exporting = { progress: 0, portrait };
      this.simT = this.recRange.min;
      this.sim.playing = true;
      this.drawSim(true);
      rec.pending = this.recState();
    },

    // the first encoder setup that really encodes a 1080p frame: H.264 (hardware, then
    // software), then VP9, then AV1 - all of them go into MP4
    async probeEncoder(W, H, FPS) {
      if (!window.VideoEncoder) return null;
      const base = { width: W, height: H, bitrate: 10_000_000, framerate: FPS };
      const candidates = [
        [{ ...base, codec: "avc1.640028", avc: { format: "avc" } }, "avc"],
        [{ ...base, codec: "avc1.640028", avc: { format: "avc" }, hardwareAcceleration: "prefer-software" }, "avc"],
        [{ ...base, codec: "avc1.42E028", avc: { format: "avc" }, hardwareAcceleration: "prefer-software" }, "avc"],
        [{ ...base, codec: "vp09.00.40.08" }, "vp9"],
        [{ ...base, codec: "vp09.00.40.08", hardwareAcceleration: "prefer-software" }, "vp9"],
        [{ ...base, codec: "av01.0.08M.08" }, "av1"],
      ];
      const test = document.createElement("canvas");
      test.width = W;
      test.height = H;
      test.getContext("2d").fillRect(0, 0, W, H);
      for (const [config, mux] of candidates) {
        let enc = null;
        try {
          if (!(await VideoEncoder.isConfigSupported(config)).supported) continue;
          let failed = null, got = 0;
          enc = new VideoEncoder({ output: () => { got++; }, error: (e) => { failed = e; } });
          enc.configure(config);
          const vf = new VideoFrame(test, { timestamp: 0 });
          enc.encode(vf, { keyFrame: true });
          vf.close();
          await enc.flush();
          if (!failed && got > 0) return [config, mux];
        } catch (e) {
          /* this one does not work here: the next */
        } finally {
          if (enc && enc.state !== "closed") enc.close();
        }
      }
      return null;
    },

    // gives the map the aspect ratio ``a`` (null: back to normal): the frame grows to fit it
    // (at most ~85 % of the screen height), the map is centred in it, the rest stays empty
    async shapeMap(a) {
      const frame = this.$refs.frame, el = this.$refs.map;
      if (!frame || !el) return;
      if (a == null) {
        frame.style.height = "";
        frame.classList.remove("pf-recording");
        el.style.inset = "0";
        el.style.width = el.style.height = el.style.left = el.style.top = "";
        this.map.resize();
        return;
      }
      if (document.fullscreenElement !== frame) {
        const fit = Math.min(frame.clientWidth / a, window.innerHeight * 0.85);
        frame.style.height = `${Math.round(Math.max(fit, frame.clientHeight))}px`;
      }
      frame.classList.add("pf-recording");
      await this.$nextTick();
      const fw = frame.clientWidth, fh = frame.clientHeight;
      const w = Math.min(fw, fh * a), hh = w / a;
      Object.assign(el.style, { inset: "auto", width: `${Math.round(w)}px`, height: `${Math.round(hh)}px`,
                                left: `${Math.round((fw - w) / 2)}px`, top: `${Math.round((fh - hh) / 2)}px` });
      this.map.resize();
      frame.scrollIntoView?.({ block: "nearest" });
    },

    recState() {
      const st = stateAt(this.tl, this.simT);
      return { rows: this.simRows(st), x: (st.dist / (this.tl.dist[this.tl.n - 1] || 1)) * PROFILE_W };
    },

    // one recording step per animation frame: the map now shows the state set last frame -
    // compose and encode it, then move on by exactly 1/30 s of video
    async recordStep(ts) {
      const rec = this.rec;
      if (!rec || rec.busy) return;
      if (rec.failed) return this.finishRecording(tr`Aufnahme fehlgeschlagen: ${rec.failed.message || rec.failed}`);
      if (rec.encoder.encodeQueueSize > 6) return; // let the encoder catch up
      rec.busy = true;
      try {
        this.composeFrame(rec.out, this.map.getCanvas(), rec.pending.rows, rec.pending.x);
        const vf = new VideoFrame(rec.out, { timestamp: Math.round((rec.k * 1e6) / rec.FPS),
                                             duration: Math.round(1e6 / rec.FPS) });
        rec.encoder.encode(vf, { keyFrame: rec.k % (rec.FPS * 2) === 0 });
        vf.close();
        rec.k++;
        const { min, max } = this.recRange;
        if (this.simT >= max) return this.finishRecording();
        this.simT = Math.min(max, this.simT + this.sim.speed / rec.FPS);
        this.drawSim(false, 1 / rec.FPS, ts);
        rec.pending = this.recState();
        this.exporting.progress = Math.round((100 * (this.simT - min)) / Math.max(1, max - min));
      } catch (e) {
        return this.finishRecording(tr`Aufnahme fehlgeschlagen: ${e.message || e}`);
      } finally {
        rec.busy = false;
      }
    },

    cancelRecording() {
      this.finishRecording(null, true);
    },

    async finishRecording(error = null, cancelled = false) {
      const rec = this.rec;
      if (!rec) return;
      this.rec = null;
      this.exporting = null;
      if (this.sim) this.sim.playing = false;
      this.map.setPixelRatio(rec.ratio);
      this.shapeMap(null);
      if (this.sim) this.drawSim(true);
      try {
        if (!error && !cancelled) {
          await rec.encoder.flush();
          rec.muxer.finalize();
          const blob = new Blob([rec.muxer.target.buffer], { type: "video/mp4" });
          const a = document.createElement("a");
          a.href = URL.createObjectURL(blob);
          a.download = `${(this.title || "pathifier-simulation").replace(/[^\p{L}\p{N} ._-]+/gu, "_")}.mp4`;
          document.body.appendChild(a);
          a.click();
          a.remove();
          setTimeout(() => URL.revokeObjectURL(a.href), 60000);
          this.recNote = { ok: true, text: tr`Video gespeichert (${Math.round(rec.k / rec.FPS)} s, MP4/${rec.codec}) – siehe Downloads.` };
        } else if (error) {
          this.recNote = { ok: false, text: error };
        }
      } catch (e) {
        this.recNote = { ok: false, text: tr`Video fehlgeschlagen: ${e.message || e}` };
      } finally {
        if (rec.encoder.state !== "closed") rec.encoder.close();
      }
    },

    // one video frame: the map (with route and dot) and the overlays, laid out for 960 x 540
    composeFrame(out, src, rows, profileX) {
      const ctx = out.getContext("2d");
      // the overlays' units: CSS px of a 960 x 540 (or 540 x 960) frame
      const k = Math.min(out.width, out.height) / 540;
      // the map, cropped to fill the frame
      const sc = Math.max(out.width / src.width, out.height / src.height);
      const sw = out.width / sc, sh = out.height / sc;
      ctx.drawImage(src, (src.width - sw) / 2, (src.height - sh) / 2, sw, sh, 0, 0, out.width, out.height);
      const box = (x, y, w, h) => {
        ctx.fillStyle = "rgba(255, 255, 255, 0.93)";
        ctx.beginPath();
        ctx.roundRect(x, y, w, h, 12 * k);
        ctx.fill();
      };
      if (this.title) {  // name and date of the tour, top centre
        ctx.font = `600 ${22 * k}px Inter, sans-serif`;
        let tw = ctx.measureText(this.title).width;
        const room = out.width - 64 * k;
        if (tw > room) {  // a long name on a portrait video: smaller
          ctx.font = `600 ${Math.max(12, (22 * k * room) / tw)}px Inter, sans-serif`;
          tw = ctx.measureText(this.title).width;
        }
        box((out.width - tw) / 2 - 18 * k, 14 * k, tw + 36 * k, 42 * k);
        ctx.fillStyle = "#1f2937";
        ctx.textBaseline = "middle";
        ctx.textAlign = "center";
        ctx.fillText(this.title, out.width / 2, 35 * k);
        ctx.textAlign = "left";
      }
      // the values, two columns
      const colW = 150 * k, rowH = 46 * k, pad = 12 * k, top = 70 * k;
      const nRows = Math.ceil(rows.length / 2);
      box(14 * k, top, colW * 2 + pad * 2, nRows * rowH + pad * 2 - 6 * k);
      rows.forEach((r, j) => {
        const x = 14 * k + pad + (j % 2) * colW, y = top + pad + Math.floor(j / 2) * rowH;
        ctx.textBaseline = "top";
        ctx.fillStyle = r.color || "#6E685E";
        ctx.font = `${24 * k}px "Material Icons"`;
        ctx.fillText(r.icon, x, y + 6 * k);
        ctx.fillStyle = "#6E685E";
        ctx.font = `${12 * k}px Inter, sans-serif`;
        ctx.fillText(r.label.toUpperCase(), x + 32 * k, y);
        ctx.fillStyle = "#1f2937";
        ctx.font = `600 ${19 * k}px Inter, sans-serif`;
        ctx.fillText(r.value, x + 32 * k, y + 15 * k);
      });
      // the running profile, bottom left
      const prof = this.simProfile;
      if (prof) {
        const sx = 340 / PROFILE_W, w = 340 * k, h = 80 * k, x0 = 26 * k, y0 = out.height - h - 26 * k;
        const px = (p) => x0 + p[0] * sx * k, py = (p) => y0 + (p[1] / PROFILE_H) * h;
        box(x0 - 12 * k, y0 - 12 * k, w + 24 * k, h + 24 * k);
        const path = () => {
          ctx.beginPath();
          prof.pts.forEach((p, j) => (j ? ctx.lineTo(px(p), py(p)) : ctx.moveTo(px(p), py(p))));
        };
        if (prof.filled) {
          path();
          ctx.lineTo(px(prof.pts[prof.pts.length - 1]), y0 + h);
          ctx.lineTo(px(prof.pts[0]), y0 + h);
          ctx.closePath();
          ctx.fillStyle = "rgba(110, 104, 94, 0.2)";
          ctx.fill();
        }
        path();
        ctx.strokeStyle = prof.stroke;
        ctx.lineWidth = 2.5 * k;
        ctx.stroke();
        ctx.font = `600 ${12 * k}px Inter, sans-serif`;
        ctx.fillStyle = "#1f2937";
        ctx.textBaseline = "top";
        ctx.fillText(prof.hi, x0 + 4 * k, y0 + 2 * k);
        ctx.textBaseline = "bottom";
        ctx.fillText(prof.lo, x0 + 4 * k, y0 + h - 2 * k);
        ctx.font = `${12 * k}px Inter, sans-serif`;
        ctx.fillStyle = "#6E685E";
        ctx.textAlign = "right";
        ctx.fillText(`${prof.unit} · ${prof.total}`, x0 + w, y0 + h - 2 * k);
        ctx.textAlign = "left";
        const cx = x0 + profileX * sx * k;
        ctx.beginPath();
        ctx.moveTo(cx, y0);
        ctx.lineTo(cx, y0 + h);
        ctx.strokeStyle = "#1f2937";
        ctx.lineWidth = 2 * k;
        ctx.stroke();
      }
    },

    openVr() {
      window.open(`/vr?ids=${this.itemId}&sim=1`, "_blank");
    },

    stopSim() {
      this.camGestures(false);
      if (this.rec) this.finishRecording(); // what was recorded so far is saved
      if (this.simFrame) cancelAnimationFrame(this.simFrame);
      this.simFrame = null;
      this.sim = null;
      this.knownLayer?.visible(true);
      if (this.map.getLayer("track-sim-trail")) this.map.removeLayer("track-sim-trail");
      this.map.setPaintProperty("track", "line-gradient", null);
      this.simProfile = null;
      if (this.map.getLayer("track-sim-dot")) this.map.removeLayer("track-sim-dot");
      if (this.map.getSource("sim-dot")) this.map.removeSource("sim-dot");
      const was = this.simWas;
      if (was) {
        if (this.layers.base !== was.base) this.setLayer("base", was.base);
        this.setExaggeration(was.exaggeration);
        if (this.threeD && !was.threeD) this.toggle3d();
        this.simWas = null;
      }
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

    // the stretch of each known segment on this tour: by time, so a lap or the way back is not it
    drawKnown() {
      const s = this.streams;
      if (!this.knownLayer || !this.knownReady || s?.kind !== "track" || s.start == null) return;
      const features = [];
      for (const k of this.known) {
        const t0 = k.start - s.start, t1 = t0 + k.elapsed_s;
        const coords = [];
        for (let i = 0; i < s.time.length; i++) {
          const t = s.time[i];
          if (t != null && t >= t0 - 1 && t <= t1 + 1) coords.push(this.coords[i]);
        }
        if (coords.length >= 2) features.push({ id: k.id, name: k.name, label: k.label, coords });
      }
      this.knownLayer.set(features);
      if (this.sim) this.knownLayer.visible(false);
    },

    // the viewer's photos as round mini thumbnails; one hovered in the strip pops out
    // the viewer's photos as round mini thumbnails; one hovered in the strip pops out. A batch
    // (many photos on a few metres) becomes a short column beside its spot, each thumbnail
    // with a line to a dot where it was taken, the rest of a big batch in a collector
    // (``layoutPhotos``) - laid out again in screen space while the map moves.
    drawPhotos() {
      if (!this.photos.length || this.map.getSource("photos")) return;
      const empty = { type: "FeatureCollection", features: [] };
      this.map.addSource("photo-leaders", { type: "geojson", data: empty });
      this.map.addSource("photo-dots", { type: "geojson", data: empty });
      this.map.addSource("photos", { type: "geojson", data: empty });
      const dark = darkBasemap(this.mapConfig);
      this.map.addLayer({ id: "photos-leaders", type: "line", source: "photo-leaders",
        paint: { "line-color": dark ? "#ECE6DA" : "#1f2937", "line-width": 1.2, "line-opacity": 0.55 } });
      this.map.addLayer({ id: "photos-dots", type: "circle", source: "photo-dots",
        paint: { "circle-radius": 3.5, "circle-color": dark ? "#ECE6DA" : "#1f2937",
                 "circle-stroke-color": dark ? "#12110E" : "#ffffff", "circle-stroke-width": 1.5 } });
      // in a column each later thumbnail lies on top of the one above (they overlap a little)
      this.map.addLayer({ id: "photos", type: "symbol", source: "photos",
        layout: { "icon-image": ["get", "icon"], "icon-allow-overlap": true, "icon-size": 0.85,
                  "symbol-sort-key": ["get", "z"] } });
      this.map.addLayer({ id: "photos-hover", type: "symbol", source: "photos", filter: ["==", ["get", "id"], -1],
        layout: { "icon-image": ["get", "icon"], "icon-allow-overlap": true, "icon-size": 1.45 } });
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
        if (f) this.$emit("photo", { id: f.properties.id }); // a collector: its first photo
      });
      // in time order: a batch keeps the order it was taken in
      this.photoOrder = [...this.photos];
      this.map.on("move", () => {
        if (this.photoFrame) return;
        this.photoFrame = requestAnimationFrame(() => {
          this.photoFrame = null;
          this.layoutPhotoMarkers();
        });
      });
      this.layoutPhotoMarkers();
      // hovering a photo in the strip (pathifier photo strip, plain DOM event)
      this.onStripHover = (e) => this.highlightPhoto(e.detail);
      document.addEventListener("pf-photo-hover", this.onStripHover);
    },

    layoutPhotoMarkers() {
      if (!this.map?.getSource("photos")) return;
      const pts = this.photoOrder.map((p) => {
        const q = this.map.project([p.lon, p.lat]);
        return { id: p.id, x: q.x, y: q.y };
      });
      const at = (x, y) => this.map.unproject([x, y]).toArray();
      const markers = [], dots = [], leaders = [];
      for (const m of layoutPhotos(pts)) {
        const icon = m.kind === "more" ? `pcl-${m.ids[0]}-${m.ids[1] ?? m.ids[0]}-${m.ids.length}` : `pth-${m.id}`;
        const pos = at(m.x, m.y);
        markers.push({ type: "Feature", geometry: { type: "Point", coordinates: pos }, properties: { id: m.id, icon, z: m.z } });
        for (const [x, y] of m.from) {
          const spot = at(x, y);
          dots.push({ type: "Feature", geometry: { type: "Point", coordinates: spot }, properties: {} });
          leaders.push({ type: "Feature", geometry: { type: "LineString", coordinates: [spot, pos] }, properties: {} });
        }
      }
      this.photoData = { type: "FeatureCollection", features: markers };
      this.map.getSource("photos").setData(this.photoData);
      this.map.getSource("photo-dots").setData({ type: "FeatureCollection", features: dots });
      this.map.getSource("photo-leaders").setData({ type: "FeatureCollection", features: leaders });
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

    setCursor(idx, fromSky = false) {
      if (this.sim) idx = null; // the simulation's own dot shows the position
      if (!fromSky) this.skyCursor = idx == null ? null : this.skyMoment(idx);
      const src = this.map.getSource("cursor");
      if (!src) return;
      src.setData(idx == null ? { type: "FeatureCollection", features: [] }
        : { type: "Feature", geometry: { type: "Point", coordinates: this.coords[idx] }, properties: {} });
    },

    // the chart's tooltip at point idx - by position: the line is LTTB-sampled, a dataIndex of a
    // point the sampling dropped shows nothing
    showTipAt(idx) {
      const x = this.x?.[idx];
      if (!this.chart || x == null) return;
      const px = this.chart.convertToPixel({ xAxisIndex: 0 }, x);
      if (!Number.isFinite(px)) return;
      this.chart.dispatchAction({ type: "showTip", x: px, y: this.chart.getHeight() / 2 });
    },

    // the moment of point idx on the day/night strip, or null (no times)
    skyMoment(idx) {
      if (!this.sky || !this.tl?.timed) return null;
      return this.skyLabel(this.sky.start + this.tl.tReal[idx]);
    },

    skyLabel(t) {
      const sky = this.sky, x = ((t - sky.t0) / (sky.t1 - sky.t0)) * 100;
      const text = `${CLOCK.format(new Date(t * 1000))} · ${sunLabel(sunPhase(t, sky.lat, sky.lon))}`;
      return { x, text, align: x < 12 ? "left" : x > 88 ? "right" : "mid" };
    },

    // pointer on the strip -> that moment; on the tour: the point at that time on the map and
    // in the chart (exactly like hovering the chart); before the start / after the end only the
    // strip's own cursor
    skyAt(e) {
      const sky = this.sky, r = this.$refs.skyFrame?.getBoundingClientRect();
      if (!sky || !r?.width || this.sim) return;
      const f = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width));
      const t = sky.t0 + f * (sky.t1 - sky.t0);
      this.skyCursor = this.skyLabel(t);
      const idx = this.tl?.timed && t >= sky.start && t <= sky.end
        ? Math.min(this.tl.n - 1, lowerBound(this.tl.tReal, t - sky.start)) : null;
      this.setCursor(idx, true);
      if (!this.chart) return;
      if (idx == null) this.chart.dispatchAction({ type: "hideTip" });
      else this.showTipAt(idx);
    },

    skyDown(e) {
      // touch: keep following the finger while it slides along the strip
      if (e.pointerType !== "mouse") e.currentTarget.setPointerCapture?.(e.pointerId);
      this.skyAt(e);
    },

    skyMove(e) {
      if (e.pointerType === "mouse" || e.currentTarget.hasPointerCapture?.(e.pointerId)) this.skyAt(e);
    },

    skyLeave(e) {
      if (e.pointerType !== "mouse") return; // a tap stays, like the chart's tooltip
      this.skyCursor = null;
      this.setCursor(null);
      this.chart?.dispatchAction({ type: "hideTip" });
    },

    // a metric as shown: cadence on foot in steps per minute (x2), on a bike in U/min
    // the sky during the tour (see sunStrip): from a little before the start to a little after
    // the end, at the start point -> {css, startX, endX, marks, events, summary} or null
    skyInfo(s) {
      if (s.kind !== "track" || s.start == null) return null;
      let last = 0;
      for (const t of s.time) if (t != null && t > last) last = t;
      const k = s.lat.findIndex((v, i) => v != null && s.lon[i] != null);
      if (k < 0) return null;
      const lat = s.lat[k], lon = s.lon[k], start = s.start, end = s.start + last;
      const pad = Math.max(20 * 60, (end - start) * 0.15);
      const t0 = start - pad, t1 = end + pad, x = (t) => ((t - t0) / (t1 - t0)) * 100;
      const align = (v) => (v < 12 ? "left" : v > 88 ? "right" : "mid");
      const clock = (t) => CLOCK.format(new Date(t * 1000));
      const { stops, events, runs } = sunStrip(t0, t1, lat, lon);
      const ICONS = { dawn: "wb_twilight", sunrise: "wb_sunny", sunset: "wb_twilight", dusk: "dark_mode" };
      let lastShown = -Infinity;
      const evs = events.map((e) => {
        const v = e.x * 100;
        const main = e.key === "sunrise" || e.key === "sunset";
        const shown = main || v - lastShown > 18; // dawn / dusk only where there is room
        if (shown) lastShown = v;
        return { ...e, x: v, align: align(v), text: clock(e.t), icon: ICONS[e.key], shown };
      });
      const a = sunLabel(sunPhase(start, lat, lon)), b = sunLabel(sunPhase(end, lat, lon));
      const inside = x(end) - x(start) > 34;
      return {
        css: sunCss(stops), startX: x(start), endX: x(end), events: evs, stops, runs,
        // symbols only on the tour's own part (the margins are thin)
        symbols: skySymbols(runs.map((r) => ({ ...r, from: Math.max(r.from, x(start) / 100), to: Math.min(r.to, x(end) / 100) }))
          .filter((r) => r.to > r.from)),
        start, end, lat, lon, t0, t1,
        // labels inside the tour's span; a short tour has no room there: outside
        marks: [{ key: "start", label: "Start", text: clock(start), x: x(start), side: inside ? "after" : "before" },
                { key: "end", label: tr("Ende"), text: clock(end), x: x(end), side: inside ? "before" : "after" }],
        summary: a === b ? tr`ganz: ${a}` : tr`${a} bis ${b}`,
      };
    },

    metricOf(key) {
      const m = METRICS.find((mm) => mm.key === key);
      if (key !== "cadence") return { ...m, scale: 1 };
      return this.steps ? { ...m, label: tr("Schrittfrequenz"), unit: tr("Schritte/min"), scale: 2 }
        : { ...m, label: tr("Trittfrequenz"), unit: tr("U/min"), scale: 1 };
    },

    // x per point: km along the track, or hours since the start (the replay timeline's real
    // time - gaps interpolated, never decreasing, so the cursor search stays valid)
    xValues() {
      if (this.xMode === "time" && this.hasTime) return Array.from(this.tl.tReal, (t) => t / 3600);
      return this.streams.dist.map((d) => (d ?? 0) / 1000);
    },

    initChart() {
      this.tl ??= timeline(this.streams);
      this.hasTime = this.tl.timed;
      this.chart = window.echarts.init(this.$refs.chart, null, { renderer: "canvas" });
      this.chart.on("updateAxisPointer", (e) => {
        const info = e.axesInfo && e.axesInfo[0];
        if (!info) return;
        this.setCursor(lowerBound(this.x, info.value));
      });
      this.chart.on("globalout", () => this.setCursor(null));
      this.chart.on("datazoom", () => this.onZoom());
      this.offTheme ??= onThemeChange(() => this.renderChart());
      this.renderChart();
    },

    renderChart() {
      if (!this.chart) return;
      const m = this.metricOf(this.metric);
      // dark mode: the same hues, lighter (dark blue or grey would sink into the background)
      const th = palette();
      const color = th.dark ? (DARK_METRIC[m.key] || th.muted) : m.color;
      const axis = { axisLine: { lineStyle: { color: th.border } }, axisLabel: { color: th.muted } };
      this.x = this.xValues();
      const byTime = this.xMode === "time" && this.hasTime;
      // pace: minutes per km; below 2 km/h (standing) it would shoot to infinity - left out
      const pace = m.key === "speed" && this.pace;
      const toPace = (v) => (v != null && v >= 2 ? 60 / v : null);
      const values = pace ? this.streams.speed.map(toPace)
        : m.scale !== 1 ? this.streams[m.key].map((v) => (v == null ? null : v * m.scale)) : this.streams[m.key];
      const data = this.x.map((x, i) => [x, values[i]]);
      this.chart.setOption({
        animation: false,
        grid: { left: 44, right: 12, top: 10, bottom: 48 },
        tooltip: {
          trigger: "axis",
          axisPointer: { type: "line", lineStyle: { color: th.ink } },
          backgroundColor: th.surface, borderColor: th.border, textStyle: { color: th.ink },
          formatter: (p) => {
            const i = p[0].dataIndex, s = this.streams;
            const lines = [`<b>${((s.dist[i] ?? 0) / 1000).toFixed(2)} km</b>`];
            if (s.time[i] != null) {
              // elapsed and the time of day there (in the browser's zone, like all charts)
              const clock = s.start != null ? tr` · ${CLOCK.format((s.start + s.time[i]) * 1000)} Uhr` : "";
              lines.push(fmtDuration(s.time[i]) + clock);
            }
            for (const base of METRICS) {
              const mm = this.metricOf(base.key);
              if (s[mm.key]?.[i] == null) continue;
              if (mm.key === "speed" && this.pace) lines.push(`${mm.label}: ${fmtPace(toPace(s.speed[i]))}`);
              else lines.push(`${mm.label}: ${Math.round(s[mm.key][i] * mm.scale)} ${mm.unit}`);
              if (mm.key === "ele") { // the incline there (over about ±50 m, as in the simulation)
                const g = gradeAt(this.tl ??= timeline(s), s.dist[i] ?? 0);
                if (g != null) lines.push(tr`Steigung: ${g > 0.05 ? "+" : ""}${g.toFixed(1).replace(".", DEC)} %`);
              }
            }
            return lines.join("<br>");
          },
        },
        xAxis: { type: "value", min: 0, max: this.x[this.x.length - 1], ...axis, splitLine: { show: false },
                 axisLabel: { color: th.muted, formatter: byTime ? (v) => `${fmtHours(v)} h`
                   : (v) => `${Number(v.toFixed(1)).toLocaleString(LOCALE)} km` } },
        yAxis: { type: "value", scale: true, name: pace ? "min/km" : m.unit, nameGap: 6,
                 nameTextStyle: { align: "right", color: th.muted }, inverse: pace, ...axis,
                 axisLabel: pace ? { color: th.muted, formatter: (v) => fmtPace(v, false) } : { color: th.muted },
                 splitLine: { lineStyle: { color: th.grid } } },
        dataZoom: [
          { type: "inside", xAxisIndex: 0, filterMode: "none" },
          { type: "slider", xAxisIndex: 0, height: 18, bottom: 6, filterMode: "none",
            fillerColor: th.accentFill, borderColor: th.border, showDetail: false,
            dataBackground: { lineStyle: { color: th.muted }, areaStyle: { color: th.grid } } },
        ],
        series: [{
          type: "line", data, showSymbol: false, sampling: "lttb", connectNulls: false, z: 3,
          lineStyle: { color, width: 1.6 }, itemStyle: { color },
          areaStyle: m.area && !this.gradeClasses() ? { color: th.dark ? "rgba(166,158,144,.16)" : "rgba(110,104,94,.15)" } : undefined,
        }, ...(m.key === "ele" ? this.gradeSeries(data, th) : [])],
      }, true);
      this.onZoom();
    },

    // the elevation's area coloured by the incline (as in the planner and the picture): one
    // series per grade class, each only where the stretch has that grade
    gradeClasses() {
      const s = this.streams;
      if (!s?.ele?.some((v) => v != null)) return null;
      if (this.gradeCls?.streams === s) return this.gradeCls.cls;
      const tl = (this.tl ??= timeline(s));
      const cls = s.dist.map((d) => {
        const g = d == null ? null : gradeAt(tl, d);
        return g == null ? null : gradeClass(g);
      });
      this.gradeCls = Object.freeze({ streams: s, cls });
      return cls;
    },
    gradeSeries(data, th) {
      const cls = this.gradeClasses();
      if (!cls) return [];
      const used = new Set(cls.filter((c) => c != null));
      return GRADES.map((gr, k) => ({
        type: "line", silent: true, showSymbol: false, connectNulls: false, z: 2, tooltip: { show: false },
        lineStyle: { width: 0 }, itemStyle: { color: gr.color }, areaStyle: { color: gr.color, opacity: th.dark ? 0.42 : 0.5 },
        data: data.map(([x, y], i) => [x, cls[i] === k || (i > 0 && cls[i - 1] === k) ? y : null]),
      })).filter((_, k) => used.has(k));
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
      const parts = [`${(((s.dist[i1] ?? 0) - (s.dist[i0] ?? 0)) / 1000).toFixed(2)} km`];
      if (s.ele[i0] != null) parts.push(tr`${Math.round(up)} hm ↑`);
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
