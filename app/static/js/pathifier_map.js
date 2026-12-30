// Overview map: MapLibre + client-side filters, result list and IndexedDB cache.
// Everything interactive happens here; Python only receives "select"/"open" events and
// sends small commands (flyToItem, select, refresh).
import * as maplibregl from "/static/vendor/maplibre/maplibre-gl.mjs";
import {
  LAYERS_DEFAULT, applyLayers, darkBasemap, layerMenu, loadPrefs, loadStyle, savePrefs, setTerrain,
  setupOverlays,
} from "/static/js/pathifier_style.js";
import {
  OverviewStore, decodePolyline, formatDate, formatDuration, matchesFilter, monthIndex, monthLabel, niceTop,
  pickChip, tempoOf, tourShade,
  saveLastFilter, typeInfo, WEATHER, weatherText, timeSpans, sunLabel, clockText, SUN_GRADIENT, TIME_MODES,
} from "/static/js/pathifier_data.js";
import { ensurePhotoImage } from "/static/js/pathifier_photos.js";
import { StopsLayer, isPreferred } from "/static/js/pathifier_stops.js";
import { flowGradient } from "/static/js/pathifier_sim.js";
import { sunCss } from "/static/js/pathifier_theme.js";
import { locateHint } from "/static/js/pathifier_locate.js";
import {
  DEFAULT_DIAMETER, SLIDER_MAX, circlePolygon, circleStats, diameterToSlider, distanceM, formatDiameter,
  localProjection, sliderToDiameter, toursInCircle, zoomForCircle,
} from "/static/js/pathifier_circle.js";
import {
  gridLines, lineTiles, maxCluster, maxSquare, nextSquare, tileBounds, tileX, tileY,
} from "/static/js/pathifier_explore.js";
import { DEC, LOCALE, tr, tpl } from "/static/js/pathifier_i18n.js";

const ACCENT = "#2F6B4F";
// the visibility card at the top of the filter (prefs.hidden_sources)
// the day-and-night strip (one solar day, see SUN_AXIS in pathifier_data.js) and its presets
const SUN_MARKS = [
  { at: 0.11, icon: "dark_mode", tone: "night" }, { at: 0.28, icon: "wb_twilight", tone: "twilight" },
  { at: 0.5, icon: "light_mode", tone: "day" }, { at: 0.72, icon: "wb_twilight", tone: "twilight" },
  { at: 0.89, icon: "dark_mode", tone: "night" },
];
// sunrise / sunset are moments: the tours under way then (in every time mode but "inside")
const SUN_PRESETS = [
  { label: tr("Sonnenaufgang"), icon: "wb_twilight", from: 0.32, to: 0.32 },
  { label: tr("Sonnenuntergang"), icon: "wb_twilight", from: 0.68, to: 0.68 },
  { label: tr("Tagsüber"), icon: "wb_sunny", from: 0.32, to: 0.68 },
  { label: tr("Nachts"), icon: "dark_mode", from: 0.78, to: 1.22 }, // end of dusk to start of dawn
];
// how a tour has to sit in the time windows (pathifier_data.inWindow)
const TIME_MODE_OPTS = [
  { value: "touch", label: tr("unterwegs") },
  { value: "inside", label: tr("ganz darin") },
  { value: "cover", label: tr("durchgehend") },
];
const TIME_MODE_HINTS = {
  touch: tr("Irgendwann im Fenster unterwegs – beide Griffe auf einer Stelle: genau in diesem Moment."),
  inside: tr("Im Fenster losgegangen und angekommen."),
  cover: tr("Das ganze Fenster über unterwegs: vorher los, danach angekommen."),
};
// the MapLibre twin of pathifier_data.inWindow: s0 / len are expressions, the window numbers
function windowExpr(s0, len, from, to, period, mode) {
  const w = to - from, eps = 1e-6 * period;
  const d = ["%", ["+", ["-", from, s0], period], period]; // tour start -> window start
  const e = ["%", ["+", ["-", s0, from], period], period]; // window start -> tour start
  const wrap = (x) => ["case", [">", x, period - eps], 0, x];
  if (mode === "cover") return ["<=", ["+", wrap(d), w], ["+", len, eps]];
  if (mode === "inside") return ["<=", ["+", wrap(e), len], w + eps];
  return ["any", ["<=", wrap(d), ["+", len, eps]], ["<=", wrap(e), w + eps]];
}
const SUN_CSS = sunCss(SUN_GRADIENT.map(([at, tone]) => ({ x: at, a: tone, b: tone, f: 0 })));
const FILTER_GROUPS = ["size", "effort", "time", "weather", "gear"];

const SOURCE_BUTTONS = [
  { key: "library", label: tr("Bibliothek"), icon: "folder" },
  { key: "garmin", label: "Garmin", icon: "watch" },
  { key: "plans", label: tr("Routen"), icon: "alt_route" },
];
const NUM_DE = new Intl.NumberFormat(LOCALE);
const PATTERNS = ["solid", "dash", "dot"];
const SHEET_CLOSE_PX = 110; // filter sheet (phone) dragged lower than this: it snaps away
const WIDE = window.matchMedia("(min-width: 800px)"); // same breakpoint as the CSS
const PHOTO_DATE = new Intl.DateTimeFormat(LOCALE, { day: "2-digit", month: "long", year: "numeric",
                                                      hour: "2-digit", minute: "2-digit" });
const MIN_VIEW_MONTHS = 6; // the zoomed time slider never shows less than half a year
// The time-of-day strips zoom in only for short windows (under ZOOM_BELOW of what they show):
// then the window takes FIT_SHARE of the strip, down to MIN_CLOCK_SPAN minutes / MIN_SUN_SPAN of
// the solar day (few landmarks there). Dragged out beyond ZOOM_ABOVE they widen again.
const ZOOM_BELOW = 0.25;
const ZOOM_ABOVE = 0.9;
const FIT_SHARE = 0.5;
const MIN_CLOCK_SPAN = 120;
const MIN_SUN_SPAN = 0.5;
const DASHES = { dash: [2.2, 1.6], dot: [0.1, 1.9] };
// POI markers: a Material Icons glyph on a white disc, drawn once per icon name
// drawn synchronously: MapLibre needs the image in the same tick as "styleimagemissing",
// otherwise the POI stays without icon (invisible, not clickable) until its tile reloads.
// Without the icon font yet, only the disc is drawn; the glyph follows via updateImage.
function poiImage(icon, color = ACCENT) {
  const size = 56, ratio = 2;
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

// place search result icons by OSM type
const PLACE_ICONS = {
  peak: "landscape", volcano: "landscape", saddle: "landscape", ridge: "landscape",
  city: "location_city", town: "location_city", village: "home_work", hamlet: "home_work", suburb: "home_work",
  alpine_hut: "cabin", wilderness_hut: "cabin", hut: "cabin", shelter: "cabin",
  lake: "water", water: "water", reservoir: "water", river: "water",
  parking: "local_parking", station: "train", halt: "train", bus_stop: "directions_bus",
  restaurant: "restaurant", cafe: "local_cafe", guest_house: "hotel", hotel: "hotel",
};
const PROVIDER_NAMES = { photon: "Photon", nominatim: "OpenStreetMap Nominatim" };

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

const VR_MAX = 60; // tours in the 3D/VR view (as in app/ui/pages/vr.py)
const PHOTO_QUICK = 10; // photo search: the best hits shown first, the full page follows
// the streak along a selected tour: one pass start -> finish, a few passes, then it rests
const FLOW_MS = 2400, FLOW_PASSES = 3;
const REDUCED_MOTION = typeof matchMedia === "function" ? matchMedia("(prefers-reduced-motion: reduce)") : null;

const HANDOFF_KEY = "pf-map-handoff";
// the previous page's camera and snapshot, if it just left for this one (read once)
function takeHandoff() {
  try {
    const h = JSON.parse(sessionStorage.getItem(HANDOFF_KEY) || "null");
    sessionStorage.removeItem(HANDOFF_KEY);
    return h && Date.now() - h.t < 15000 && Array.isArray(h.center) ? h : null;
  } catch (e) {
    return null;
  }
}

// an entry in a map popup: icon + text, the look of the planner's click menu (flat, black on white)
function menuButton(icon, label, cls, handler) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = `pf-menu-item ${cls}`;
  const i = document.createElement("i");
  i.className = "material-icons";
  i.textContent = icon;
  b.append(i, document.createTextNode(label));
  b.addEventListener("click", handler);
  return b;
}

export default {
  template: tpl(`
  <div class="pf-map-root">
    <div ref="map" class="pf-map-canvas"></div>

    <div v-if="loading" class="pf-map-status"><q-spinner size="16px" color="primary" /> Lade Karte…</div>
    <div v-else-if="!hasItems" class="pf-map-status">Noch keine Tracks – Dateien über die Bibliothek hochladen.</div>
    <div v-if="basemapMissing" class="pf-map-note">Kartenhintergrund nicht erreichbar</div>
    <div v-if="stopsNote" class="pf-map-note pf-stops-note">{{ stopsNote }}</div>
    <!-- not in the planner: there it collides with the planner's own bars -->
    <div v-if="prefs.explore && exploreInfo && !planMode" class="pf-explore-info" @click="flyToSquare" role="button">
      <q-icon name="grid_on" size="16px" />
      <span><b>{{ fmtNum(exploreInfo.tiles) }}</b> Kacheln</span>
      <span>· Quadrat <b>{{ exploreInfo.square }}×{{ exploreInfo.square }}</b></span>
      <span>· Cluster <b>{{ fmtNum(exploreInfo.cluster) }}</b></span>
      <span v-if="exploreInfo.next" class="pf-explore-next">· für {{ exploreInfo.next }}×{{ exploreInfo.next }}
        fehlen <b>{{ exploreInfo.missing }}</b></span>
      <q-tooltip max-width="300px">Kacheln der Zoomstufe 14 (in Mitteleuropa ~1,6 km), durch die eine der gefilterten
        Touren führt (grün; dunkler: der größte Cluster – Kacheln, deren vier Nachbarn auch besucht sind).
        Orange umrandet: das größte vollständig besuchte Quadrat, orange gefüllt: die Kacheln, die für das
        nächstgrößere fehlen. Antippen: zum Quadrat.</q-tooltip>
    </div>

    <div class="pf-search" :class="{ 'pf-search--beside': panelOpen && !planMode, 'pf-search--plan': planMode, 'pf-search--plan-beside': planMode && panelOpen }" @keydown.down.prevent="moveHit(1)"
         @keydown.up.prevent="moveHit(-1)" @keydown.esc="clearSearch">
      <q-input v-model="query" dense outlined rounded bg-color="white" class="pf-search-input"
               :placeholder="geocoder === 'off' ? 'Tour suchen' : 'Ort oder Tour suchen'"
               @update:model-value="onQuery" @keydown.enter.prevent="submitSearch"
               @focus="onSearchFocus" @blur="closeSearchSoon" aria-label="Suche">
        <template v-slot:prepend><q-icon name="search" /></template>
        <template v-slot:append>
          <q-spinner v-if="searching" size="16px" color="primary" />
          <q-icon v-else-if="query" name="close" class="cursor-pointer" @click="clearSearch" aria-label="Suche leeren" />
        </template>
      </q-input>
      <div v-if="searchOpen && query && query.trim().length >= 2" class="pf-search-results" @mousedown.prevent>
        <template v-if="tourHits.length">
          <div class="pf-search-group">Deine Touren</div>
          <q-item v-for="(h, i) in tourHits" :key="'t' + h.id" clickable dense :active="hitIndex === i"
                  active-class="pf-list-active" @click="pickTour(h)">
            <q-item-section avatar class="pf-list-avatar"><q-icon :name="h.icon" :style="{ color: h.color }" size="20px" /></q-item-section>
            <q-item-section><q-item-label lines="1">{{ h.name || 'Ohne Titel' }}</q-item-label>
              <q-item-label caption lines="1">{{ h.caption }}</q-item-label></q-item-section>
          </q-item>
        </template>
        <template v-if="placeHits.length">
          <div class="pf-search-group">Orte</div>
          <q-item v-for="(p, i) in placeHits" :key="'p' + i" clickable dense :active="hitIndex === tourHits.length + i"
                  active-class="pf-list-active" @click="pickPlace(p)">
            <q-item-section avatar class="pf-list-avatar"><q-icon :name="placeIcon(p)" color="grey-8" size="20px" /></q-item-section>
            <q-item-section><q-item-label lines="1">{{ p.name }}</q-item-label>
              <q-item-label caption lines="1">{{ p.detail }}</q-item-label></q-item-section>
            <q-item-section side>
              <q-btn flat round dense size="sm" icon="radar" color="primary" class="pf-place-circle"
                     @click.stop="circleAtPlace(p)" aria-label="Umkreis hier">
                <q-tooltip>Umkreis hier: welche Touren hier durchführen</q-tooltip></q-btn>
            </q-item-section>
          </q-item>
        </template>
        <div class="pf-search-group">Auswerten</div>
        <q-item clickable dense @click="searchOpen = false; startCircle()" class="pf-search-circle">
          <q-item-section avatar class="pf-list-avatar"><q-icon name="radar" color="grey-8" size="20px" /></q-item-section>
          <q-item-section><q-item-label lines="1">Umkreis in der Kartenmitte</q-item-label>
            <q-item-label caption lines="1">Welche Touren durch einen Kreis führen – auch nur eine Straße breit</q-item-label></q-item-section>
        </q-item>
        <template v-if="photosUrl">
          <div class="pf-search-group">Fotos (Immich)</div>
          <q-item clickable dense :active="hitIndex === tourHits.length + placeHits.length"
                  active-class="pf-list-active" @click="photoSearch(query)" class="pf-photo-search">
            <q-item-section avatar class="pf-list-avatar"><q-icon name="image_search" color="grey-8" size="20px" /></q-item-section>
            <q-item-section><q-item-label lines="1">„{{ query.trim() }}“ in deinen Fotos suchen</q-item-label>
              <q-item-label caption lines="1">Passende Fotos und ihre Touren zeigen (Inhaltssuche von Immich)</q-item-label></q-item-section>
          </q-item>
        </template>
        <div v-if="searchNote" class="pf-search-note">{{ searchNote }}</div>
        <div v-if="placeHits.length" class="pf-search-note">Suche: {{ providerName }} · © OpenStreetMap-Mitwirkende</div>
      </div>
    </div>

    <div class="pf-map-tools">
      ${layerMenu("md", { vary: true, poiNames: true, stops: true })}
      <!-- tours as lines, as a heatmap or as discovered tiles (both replace the lines) -->
      <q-btn round dense unelevated :color="overlay !== 'lines' ? 'primary' : 'white'"
             :text-color="overlay !== 'lines' ? 'white' : 'grey-9'" :icon="overlay === 'explore' ? 'grid_on' : 'local_fire_department'"
             class="pf-tool-overlay" aria-label="Heatmap und Kacheln">
        <q-tooltip>Heatmap / entdeckte Kacheln</q-tooltip>
        <q-menu anchor="top left" self="top right" :offset="[6, 0]">
          <div class="pf-layer-menu column q-pa-sm">
            <div class="pf-filter-label">Gefilterte Touren als</div>
            <q-radio dense size="sm" val="lines" label="Linien" :model-value="overlay" @update:model-value="setOverlay" class="pf-overlay-lines" />
            <q-radio dense size="sm" val="heat" label="Heatmap" :model-value="overlay" @update:model-value="setOverlay" class="pf-overlay-heat" />
            <q-radio dense size="sm" val="explore" label="Entdeckte Kacheln" :model-value="overlay" @update:model-value="setOverlay" class="pf-overlay-explore" />
            <div class="pf-menu-note">{{ planMode ? 'Kacheln: ~1,6 km – alle, die du je erreicht hast (ohne Filter)'
              : 'Kacheln: ~1,6 km – wo du mit den gefilterten Touren schon warst' }}</div>
          </div>
        </q-menu>
      </q-btn>
      <!-- Immich photos: on/off and which ones (not a filter: they never narrow the tours) -->
      <q-btn v-if="photosUrl && !planMode" round dense unelevated :color="photosOn ? 'primary' : 'white'"
             :text-color="photosOn ? 'white' : 'grey-9'" :icon="photoKind === 'all' ? 'photo_library' : 'photo_camera'"
             class="pf-tool-photos" aria-label="Fotos">
        <q-tooltip>Fotos (Immich)</q-tooltip>
        <q-menu anchor="top left" self="top right" :offset="[6, 0]">
          <div class="pf-layer-menu column q-pa-sm pf-photo-menu">
            <q-toggle dense size="sm" label="Fotos auf der Karte" :model-value="photosOn" @update:model-value="setPhotosOn" class="pf-photos-on" />
            <!-- buttons, not q-btn-toggle: a tap on the chosen kind while off must switch photos on -->
            <div class="row no-wrap q-gutter-x-xs q-mt-sm pf-photos-kind">
              <q-btn v-for="k in [['tours', 'Touren-Fotos'], ['all', 'Alle Fotos']]" :key="k[0]" dense no-caps unelevated
                     size="sm" class="col" :class="'pf-photos-' + k[0]" :label="k[1]"
                     :color="photosOn && photoKind === k[0] ? 'primary' : 'grey-3'"
                     :text-color="photosOn && photoKind === k[0] ? 'white' : 'grey-9'" @click="setPhotoKind(k[0])" />
            </div>
            <div class="pf-menu-note">{{ photoKind === 'all' ? 'Alle Fotos mit Ort, auch ohne Tour – es filtert nur der Zeitraum'
              : 'Fotos der gefilterten Touren' }}<span v-if="photosOn && photoCount != null"> · {{ photoCount }} Fotos</span></div>
          </div>
        </q-menu>
      </q-btn>
      <q-btn v-if="!planMode" round dense unelevated :color="circle ? 'primary' : 'white'" :text-color="circle ? 'white' : 'grey-9'"
             icon="radar" class="pf-tool-circle" @click="circle ? closeCircle() : startCircle()" aria-label="Umkreis">
        <q-tooltip>Umkreis: welche Touren durch einen Kreis führen – Kreis ziehen und in der Größe ändern</q-tooltip></q-btn>
      <!-- 3D: the terrain on this map, or the tours in view as a 3D model (also in VR) -->
      <q-btn v-if="!planMode" round dense unelevated :color="prefs.threeD && hasDem ? 'primary' : 'white'"
             :text-color="prefs.threeD && hasDem ? 'white' : 'grey-9'" icon="view_in_ar" class="pf-tool-3d" aria-label="3D">
        <q-tooltip>3D-Gelände, 3D-Modell und VR</q-tooltip>
        <q-menu anchor="top left" self="top right" :offset="[6, 0]">
          <div class="pf-layer-menu column q-pa-sm pf-3d-menu">
            <template v-if="hasDem">
              <q-toggle dense size="sm" label="3D-Gelände auf der Karte" :model-value="prefs.threeD" @update:model-value="toggle('threeD')" class="pf-3d-terrain" />
              <div v-if="prefs.threeD" class="pf-exaggeration-row">
                <div class="pf-filter-label">Überhöhung <span>{{ prefs.exaggeration.toFixed(1).replace('.', DEC) }}×</span></div>
                <q-slider v-model="prefs.exaggeration" :min="1" :max="3" :step="0.1" dense color="primary"
                          @update:model-value="applyExaggeration" />
              </div>
            </template>
            <q-btn flat dense no-caps align="left" icon="view_in_ar" label="3D-Modell / VR öffnen" class="pf-tool-vr"
                   :class="{ 'q-mt-sm': hasDem }" v-close-popup @click="openVr" />
            <div class="pf-menu-note">Die Touren im Kartenausschnitt (höchstens {{ vrMax }}) – auch in VR/MR (Meta Quest)</div>
          </div>
        </q-menu>
      </q-btn>
    </div>

    <q-btn v-if="!panelOpen" class="pf-panel-toggle" :class="{ 'pf-panel-toggle--plan': planMode }" color="primary" rounded icon="tune"
           :label="planMode && !toursOn ? 'Filter · aus' : 'Filter · ' + filteredCount" no-caps @click="panelOpen = true" />

    <div ref="panel" class="pf-panel" :class="{ 'pf-panel--open': panelOpen, 'pf-panel--plan': planMode }">
      <div class="pf-panel-grip" aria-hidden="true"></div>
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
        <!-- planner: the own tours are orientation only, they can go away completely -->
        <q-toggle v-if="planMode" dense size="sm" label="Meine Touren auf der Karte zeigen" :model-value="toursOn"
                  @update:model-value="setToursOn" class="q-mb-sm pf-tours-on" />
        <!-- what is on the map at all: library, Garmin, planned routes (per user, all devices) -->
        <div v-if="!planMode" class="pf-sources" role="group" aria-label="Auf der Karte">
          <button v-for="s in SOURCE_BUTTONS" :key="s.key" type="button" class="pf-source-btn"
                  :class="['pf-source-btn--' + s.key, { 'pf-source-btn--off': hiddenSources.includes(s.key) }]"
                  :aria-pressed="!hiddenSources.includes(s.key)" @click="toggleSource(s.key)">
            <q-icon :name="hiddenSources.includes(s.key) ? 'visibility_off' : s.icon" size="20px" />
            <span class="pf-source-label">{{ s.label }}</span>
            <span class="pf-source-count">{{ hiddenSources.includes(s.key) ? 'aus' : sourceCounts[s.key] }}</span>
          </button>
        </div>
        <q-input v-model="text" dense outlined clearable placeholder="Titel suchen" debounce="120">
          <template v-slot:prepend><q-icon name="search" /></template>
        </q-input>

        <div v-if="months.length > 1" class="pf-filter-block">
          <div class="pf-filter-label">Zeitraum <span>{{ dateLabel }}
            <q-btn v-if="zoomed" flat round dense size="xs" icon="zoom_out_map" class="pf-date-zoomout"
                   @click="zoomOutDates" aria-label="Ganzen Zeitraum zeigen"><q-tooltip>Ganzen Zeitraum zeigen</q-tooltip></q-btn></span></div>
          <!-- after a drag the selection fills 3/4 of the slider: finer steps inside, the grey
               margins left and right lead back out (drag a handle into them) -->
          <svg class="pf-histogram" :viewBox="'0 0 ' + (view.max - view.min + 1) + ' 30'" preserveAspectRatio="none">
            <!-- "Alle Fotos": photo density per month behind the tours (own scale, own colour) -->
            <template v-if="photoBars">
              <rect v-for="c in visibleBars" :key="'p' + c.i" :x="c.i - view.min + 0.1" :width="0.8"
                    :y="30 - c.p" :height="c.p"
                    :class="(c.i >= dateRange.min && c.i <= dateRange.max) ? 'pf-bar-photo-in' : 'pf-bar-photo-out'" />
            </template>
            <rect v-for="c in visibleBars" :key="c.i" :x="c.i - view.min + (photoBars ? 0.28 : 0.1)"
                  :width="photoBars ? 0.44 : 0.8" :y="30 - c.h" :height="c.h"
                  :class="(c.i >= dateRange.min && c.i <= dateRange.max) ? 'pf-bar-in' : 'pf-bar-out'" />
          </svg>
          <div v-if="photoBars" class="pf-histogram-legend">
            <span><i class="pf-bar-in"></i>Touren</span><span><i class="pf-bar-photo-in"></i>Fotos</span>
          </div>
          <!-- keyed by the view: Quasar keeps the handles at their old ratio when only min/max
               change, so after zooming they no longer matched the bars -->
          <q-range :key="view.min + '-' + view.max" v-model="dateRange" :min="view.min" :max="view.max" :step="1" dense
                   color="primary" class="pf-range" :class="{ 'pf-range--zoomed': zoomed }" @change="fitView" />
        </div>

        <div class="pf-filter-block">
          <div class="pf-filter-label">Typ
            <q-btn v-if="presentTypes.length > 1" flat dense no-caps class="pf-types-all"
                   :label="activeTypes.length === presentTypes.length ? 'Keine' : 'Alle'" @click="toggleAllTypes" /></div>
          <div class="pf-chips">
            <!-- ink text + colour swatch: white on the light type colours would be unreadable -->
            <q-chip v-for="t in presentTypes" :key="t.key" clickable dense size="md"
                    class="pf-type-chip" :class="{ 'pf-type-chip--off': !activeTypes.includes(t.key) }"
                    :aria-pressed="activeTypes.includes(t.key)" @click="toggleType(t.key)">
              <span class="pf-swatch" :style="{ background: t.color }"></span>
              <q-icon :name="t.icon" size="16px" class="q-mr-xs" :style="{ color: t.color }" />{{ t.name }}
            </q-chip>
            <!-- recorded / planned / POIs are no activity types: set apart by a thin line -->
            <div v-if="(planCount && planCount < trackCount) || poiCount" class="pf-chip-break" aria-hidden="true"></div>
            <template v-if="planCount && planCount < trackCount">
              <q-chip clickable dense size="md" class="pf-type-chip pf-rec-chip" :class="{ 'pf-type-chip--off': !showRecorded }"
                      :aria-pressed="showRecorded" @click="showRecorded = !showRecorded">
                <q-icon name="gps_fixed" size="16px" class="q-mr-xs" />Aufgezeichnet
                <q-tooltip>Touren mit Aufzeichnung (Zeit, ggf. Puls …)</q-tooltip>
              </q-chip>
              <q-chip clickable dense size="md" class="pf-type-chip pf-plan-chip" :class="{ 'pf-type-chip--off': !showPlanned }"
                      :aria-pressed="showPlanned" @click="showPlanned = !showPlanned">
                <q-icon name="edit_road" size="16px" class="q-mr-xs" />Geplant
                <q-tooltip>Geplante Routen ohne Aufzeichnung – auf der Karte hohl gezeichnet</q-tooltip>
              </q-chip>
            </template>
            <q-chip v-if="poiCount" clickable dense size="md" :outline="!showPois"
                    :style="showPois ? { background: 'var(--pf-accent)', color: 'var(--pf-on-accent)' } : { color: 'var(--pf-accent)' }"
                    @click="showPois = !showPois">
              <q-icon name="place" size="16px" class="q-mr-xs" />POIs
            </q-chip>
          </div>
        </div>

        <!-- the other filters in groups: a row each (icon, name, what it is set to), opened on
             demand - so equipment or the time of day are as easy to find as length -->
        <div class="pf-fgroups">
        <div v-for="g in filterGroups" :key="g.key" class="pf-fgroup" :data-group="g.key"
             :class="{ 'pf-fgroup--open': openGroups.includes(g.key), 'pf-fgroup--active': g.active }">
          <div class="pf-fgroup-head" role="button" tabindex="0" :aria-expanded="openGroups.includes(g.key)"
               @click="toggleGroup(g.key)" @keydown.enter.prevent="toggleGroup(g.key)" @keydown.space.prevent="toggleGroup(g.key)">
            <q-icon :name="g.icon" size="20px" class="pf-fgroup-icon" />
            <span class="pf-fgroup-title">{{ g.label }}</span>
            <span class="pf-fgroup-summary">{{ g.summary }}</span>
            <q-btn v-if="g.active" flat round dense size="xs" icon="close" class="pf-fgroup-reset"
                   @click.stop="resetGroup(g.key)" :aria-label="g.label + ' zurücksetzen'"><q-tooltip>Zurücksetzen</q-tooltip></q-btn>
            <q-icon name="expand_more" size="20px" class="pf-fgroup-chevron" />
          </div>
          <div v-show="openGroups.includes(g.key)" class="pf-fgroup-body">
            <template v-if="g.key === 'size'">
              <div class="pf-filter-block">
                <div class="pf-filter-label">Länge <span>{{ distRange.min }}–{{ distRange.max }} km</span></div>
                <q-range v-model="distRange" :min="0" :max="distMax" :step="distStep" dense color="primary" class="pf-range" />
              </div>
              <div class="pf-filter-block">
                <div class="pf-filter-label">Dauer <span>{{ durRange.min }}–{{ durRange.max }} h</span></div>
                <q-range v-model="durRange" :min="0" :max="durMax" :step="0.5" dense color="primary" class="pf-range" />
              </div>
            </template>

            <template v-else-if="g.key === 'effort'">
              <div class="pf-filter-block">
                <div class="pf-filter-label">Aufstieg <span>{{ ascRange.min }}–{{ ascRange.max }} hm</span></div>
                <q-range v-model="ascRange" :min="0" :max="ascMax" :step="ascStep" dense color="primary" class="pf-range" />
              </div>
              <div class="pf-filter-block">
                <div class="pf-filter-label">Tempo <span>{{ spdRange.min }}–{{ spdRange.max }} km/h (Ø in Bewegung)</span></div>
                <q-range v-model="spdRange" :min="0" :max="spdMax" :step="1" dense color="primary" class="pf-range pf-speed-range" />
              </div>
            </template>

            <!-- time of day: the whole tour inside the window (start to end) -->
            <template v-else-if="g.key === 'time'">
              <!-- how a tour has to sit in the windows (both filters): pathifier_data.inWindow -->
              <div class="pf-time-mode">
                <q-btn-toggle v-model="timeMode" dense no-caps unelevated toggle-color="primary" class="pf-time-mode-btns"
                              :options="TIME_MODE_OPTS" />
              </div>
              <div class="pf-filter-hint pf-time-hint">{{ TIME_MODE_HINTS[timeMode] }}</div>
              <div class="pf-filter-block pf-clock-filter">
                <div class="pf-filter-label"><span class="pf-filter-title">Uhrzeit
                  <q-btn v-if="clockSpan < 1440" flat round dense size="xs" icon="zoom_out_map" class="pf-clock-zoomout"
                         @click="zoomOutClock" aria-label="Ganzen Tag zeigen"><q-tooltip>Ganzen Tag zeigen</q-tooltip></q-btn></span>
                  <span>{{ clockLabel }}</span></div>
                <!-- a short window zooms in on release (fitClock, like the date slider); dragging a
                     handle into the margin and letting go widens it again. Keyed by the span:
                     Quasar keeps the handles' old ratio when only max changes -->
                <q-range :key="'clock' + clockSpan" v-model="clockRange" :min="0" :max="clockSpan" :step="clockStep" dense
                         color="primary" class="pf-range pf-clock-range" @change="fitClock"
                         :left-label-value="clockText((clockOffset + clockRange.min) % 1440)"
                         :right-label-value="clockText(clockOffset + clockRange.max)" label />
                <!-- a 24 h dial as a strip: drag it sideways for windows over midnight (22-02 h) -->
                <div class="pf-strip pf-clock-strip" tabindex="0" role="slider" aria-label="Uhrzeit verschieben"
                     :aria-valuenow="clockOffset" aria-valuemin="0" aria-valuemax="1435"
                     @pointerdown="stripPan($event, 'clock')" @keydown.left.prevent="panClock(-1)" @keydown.right.prevent="panClock(1)">
                  <span v-for="t in clockTicks" :key="t.m" class="pf-clock-tick" :class="{ 'pf-clock-tick--major': t.major }"
                        :style="{ left: t.at + '%' }"><b v-if="t.label">{{ t.label }}</b></span>
                  <div class="pf-strip-shade" :style="{ left: 0, width: (clockRange.min / clockSpan * 100) + '%' }"></div>
                  <div class="pf-strip-shade" :style="{ left: (clockRange.max / clockSpan * 100) + '%', right: 0 }"></div>
                </div>
              </div>
              <!-- day and night: where the sun was (place and date of each tour). The strip is
                   one solar day; drag it sideways to pick a window over midnight -->
              <div class="pf-filter-block pf-sun-filter">
                <div class="pf-filter-label"><span class="pf-filter-title">Tag &amp; Nacht
                  <q-btn v-if="sunSpan < 1" flat round dense size="xs" icon="zoom_out_map" class="pf-sun-zoomout"
                         @click="zoomOutSun" aria-label="Ganzen Tag zeigen"><q-tooltip>Ganzen Tag zeigen</q-tooltip></q-btn></span>
                  <span>{{ sunText }}</span></div>
                <!-- zooms like the clock, but never below half a day (the strip has few landmarks) -->
                <q-range :key="'sun' + sunSpan" v-model="sunRange" :min="0" :max="100" :step="1" dense color="primary"
                         class="pf-range pf-sun-range" @change="fitSun" />
                <div class="pf-strip pf-sun-strip" tabindex="0" role="slider" aria-label="Tagesverlauf verschieben"
                     :aria-valuenow="Math.round(sunOffset * 100)" aria-valuemin="0" aria-valuemax="99"
                     @pointerdown="stripPan($event, 'sun')" @keydown.left.prevent="panSun(-0.02 * sunSpan)" @keydown.right.prevent="panSun(0.02 * sunSpan)">
                  <!-- two solar days side by side, each 1 / sunSpan of the strip wide -->
                  <div class="pf-strip-track" :style="{ width: (200 / sunSpan) + '%', transform: 'translateX(' + (-sunOffset * 50) + '%)' }">
                    <div v-for="copy in 2" :key="copy" class="pf-sun-day" :style="{ background: SUN_CSS }">
                      <q-icon v-for="m in SUN_MARKS" :key="m.at" :name="m.icon" size="16px" class="pf-sun-mark"
                              :class="'pf-sun-mark--' + m.tone" :style="{ left: (m.at * 100) + '%' }" />
                    </div>
                  </div>
                  <div class="pf-strip-shade" :style="{ left: 0, width: sunRange.min + '%' }"></div>
                  <div class="pf-strip-shade" :style="{ left: sunRange.max + '%', right: 0 }"></div>
                </div>
                <div class="pf-sun-foot">
                  <q-btn v-for="p in SUN_PRESETS" :key="p.label" flat dense no-caps size="sm" :icon="p.icon" :label="p.label"
                         class="pf-sun-preset" @click="setSun(p.from, p.to)" />
                  <span class="pf-muted pf-sun-drag">⇆ ziehen</span>
                </div>
              </div>
            </template>

            <!-- weather during the tour (Open-Meteo): only once tours have it -->
            <template v-else-if="g.key === 'weather'">
              <div class="pf-filter-block pf-weather-filter">
                <div class="pf-chips">
                  <q-chip v-for="w in presentWx" :key="w.key" clickable dense size="md"
                          class="pf-type-chip" :class="{ 'pf-type-chip--off': !activeWx.includes(w.key) }"
                          :aria-pressed="activeWx.includes(w.key)" @click="toggleWx(w.key)">
                    <q-icon :name="w.icon" size="16px" class="q-mr-xs" />{{ w.label }}
                  </q-chip>
                </div>
                <div class="pf-filter-label q-mt-xs">Temperatur <span>{{ tempRange.min }} bis {{ tempRange.max }} °C (Ø während der Tour)</span></div>
                <q-range v-model="tempRange" :min="tempLo" :max="tempHi" :step="1" dense color="primary" class="pf-range" />
              </div>
            </template>

            <!-- equipment from Garmin (bikes, shoes): "Alle" (no filter) or "gefiltert" - the
                 pieces are picked in a dialog, grouped by kind -->
            <template v-else-if="g.key === 'gear'">
              <div class="pf-filter-block pf-gear-filter">
                <q-btn-toggle :model-value="gearMode" @update:model-value="setGearMode" no-caps unelevated dense rounded size="sm"
                              toggle-color="primary" color="white" text-color="grey-8" class="pf-gear-mode self-start"
                              :options="[{ label: 'Alle', value: 'all' }, { label: 'gefiltert', value: 'some' }]" />
                <div v-if="gearMode === 'some'" class="pf-chips q-mt-xs">
                  <q-chip v-for="piece in pickedGear" :key="piece.id" dense size="md" clickable class="pf-type-chip pf-gear-chip"
                          :class="{ 'pf-gear-chip--retired': piece.retired }" @click="gearDialog = true">
                    <q-icon :name="'img:/static/icons/gear-' + piece.icon + '.svg'" size="18px" class="q-mr-xs pf-gear-icon" />{{ piece.name }}
                  </q-chip>
                  <q-btn flat dense no-caps size="sm" icon="tune" label="Auswählen" class="pf-gear-pick" @click="gearDialog = true" />
                </div>
              </div>
            </template>
          </div>
        </div>
        </div>
        <q-dialog v-model="gearDialog" class="pf-gear-dialog" @hide="gearDialogClosed">
          <q-card class="pf-gear-card">
            <q-card-section class="row items-center q-pb-sm">
              <div class="text-h6 col">Ausrüstung</div>
              <q-btn flat dense no-caps icon="remove_done" label="Keine" :disable="!activeGear.length"
                     @click="activeGear = []" class="pf-gear-none" />
            </q-card-section>
            <q-card-section class="q-pt-none pf-gear-groups">
              <template v-for="grp in gearGroups" :key="grp.kind">
                <div class="pf-gear-head">{{ grp.label }}</div>
                <q-item v-for="g in grp.items" :key="g.id" tag="label" dense v-ripple class="pf-gear-option"
                        :class="{ 'pf-gear-option--retired': g.retired }">
                  <q-item-section side><q-checkbox dense :model-value="activeGear.includes(g.id)" @update:model-value="toggleGear(g.id)" /></q-item-section>
                  <q-item-section side><q-icon :name="'img:/static/icons/gear-' + g.icon + '.svg'" size="22px" class="pf-gear-icon" /></q-item-section>
                  <q-item-section>
                    <q-item-label>{{ g.name }}</q-item-label>
                    <q-item-label caption>{{ [g.label, g.nickname, g.retired ? 'ausgemustert' : ''].filter(Boolean).join(' · ') }}</q-item-label>
                  </q-item-section>
                </q-item>
              </template>
            </q-card-section>
            <q-card-actions align="right"><q-btn unelevated no-caps color="primary" label="Fertig" v-close-popup class="pf-gear-done" /></q-card-actions>
          </q-card>
        </q-dialog>

        <q-virtual-scroll class="pf-list" :items="listRows" :virtual-scroll-item-size="52" separator v-slot="{ item }">
          <div v-if="item.header" :key="item.key" class="pf-list-head">
            <q-icon :name="item.icon" size="16px" /> {{ item.label }}
          </div>
          <q-item v-else :key="item.id" clickable dense :active="item.id === selectedId" active-class="pf-list-active"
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

    <div v-if="circle" class="pf-circle-card" data-pf="circle">
      <div class="pf-info-head">
        <q-icon name="radar" size="20px" class="text-primary" />
        <div class="pf-info-title">Umkreis <span class="pf-circle-size">Ø {{ circleInfo ? circleInfo.size : '' }}</span></div>
        <q-btn flat round dense icon="close" size="sm" @click="closeCircle" aria-label="Umkreis schließen" class="pf-circle-close" />
      </div>
      <q-slider :model-value="circle.slider" @update:model-value="onCircleSlider" :min="0" :max="circleSliderMax" :step="1"
                dense color="primary" class="pf-circle-slider" aria-label="Durchmesser" />
      <template v-if="circleInfo">
        <div v-if="circleInfo.count" class="pf-circle-stats">
          <div><b>{{ fmtNum(circleInfo.count) }}</b> {{ circleInfo.count === 1 ? 'Tour' : 'Touren' }}
            <span class="pf-muted">· an {{ fmtNum(circleInfo.days) }} {{ circleInfo.days === 1 ? 'Tag' : 'Tagen' }}</span></div>
          <div v-if="circleInfo.range" class="pf-muted text-caption">{{ circleInfo.range }}</div>
          <div class="pf-circle-types">
            <span v-for="t in circleInfo.types" :key="t.key"><i :style="{ background: t.color }"></i>{{ t.name }} <b>{{ t.count }}</b></span>
          </div>
        </div>
        <div v-else class="pf-muted text-caption">Keine Tour führt durch den Kreis{{ circleInfo.filtered ? ' (bei diesen Filtern)' : '' }}.</div>
      </template>
      <div class="pf-muted pf-circle-hint">Mitte und Rand ziehen · die Filter gelten weiter</div>
    </div>

    <div v-if="focus" class="pf-focus-chip">
      <q-icon name="filter_center_focus" size="18px" />
      <span class="ellipsis">Nur: {{ focus.label }}</span>
      <q-spinner v-if="photoBusy && !searching" size="14px" color="white" class="pf-search-busy" />
      <q-btn v-if="photoNext && !photoBusy" flat dense no-caps size="sm" icon="add" label="Mehr"
             @click="photoSearch(photoNext.q, photoNext.page)" class="pf-focus-clear pf-search-more">
        <q-tooltip>Die nächsten Treffer laden – Immich sortiert nach Ähnlichkeit, weiter hinten passt es immer weniger</q-tooltip></q-btn>
      <q-btn flat dense no-caps size="sm" icon="close" label="Alle zeigen" @click="clearFocus" class="pf-focus-clear" />
    </div>

    <div v-if="selected && !planMode" class="pf-info">
      <div class="pf-info-head">
        <q-icon :name="selected.icon" :style="{ color: selected.color }" size="22px" />
        <div class="pf-info-title">{{ selected.name || 'Ohne Titel' }}</div>
        <q-btn flat round dense icon="close" size="sm" @click="selectItem(null)" aria-label="Schließen" />
      </div>
      <div class="pf-info-meta">{{ selected.caption }}</div>
      <div class="row no-wrap q-gutter-x-sm">
        <q-btn color="primary" no-caps unelevated size="sm" icon="open_in_full" label="Details"
               @click="$emit('open', { id: selected.id })" />
        <q-btn v-if="!focus || focus.ids.length !== 1" outline color="primary" no-caps size="sm"
               icon="filter_center_focus" label="Nur diese" @click="focusOn([selected.id], selected.name || 'Ohne Titel')"
               class="pf-info-focus" />
      </div>
    </div>
  </div>`),

  props: {
    mapConfig: Object, // {basemap, dem}: see app/maps.py
    dataUrl: { type: String, default: "/api/overview" },
    cacheKey: String,
    photosUrl: { type: String, default: "" }, // set if the user has Immich connected
    geocoder: { type: String, default: "photon" }, // photon | nominatim | off (place search)
    // take over the camera and a snapshot of the map the previous page showed (no blank map
    // when switching between the map and the planner); off when the page sets its own view
    handoff: { type: Boolean, default: true },
    viewPrefs: { type: Object, default: null }, // the user's display settings (all devices)
    hiddenSources: { type: Array, default: () => [] }, // "library" / "garmin" switched off
    stopWords: { type: Array, default: () => [] }, // preferred places to stop (name contains one)
    planning: { type: Boolean, default: false }, // route planner unlocked: "Route von hier planen"
    // inside the planner: tours only as orientation (no popups, selection, photos, circle, 3D),
    // filter panel closed until asked for, own map settings and view; emits "ready" with the map
    planMode: { type: Boolean, default: false },
  },

  emits: ["select", "open", "group", "loaded", "save-filter", "save-place", "view-prefs", "photo", "focus", "ready", "plan-place"],

  data() {
    return {
      DEC,
      vrMax: VR_MAX,
      SOURCE_BUTTONS,
      SUN_MARKS,
      SUN_PRESETS,
      TIME_MODE_OPTS,
      TIME_MODE_HINTS,
      SUN_CSS,
      loading: true,
      basemapMissing: false,
      hasDem: false,
      offer: { satellite: false, dem: false },
      prefs: { threeD: false, exaggeration: 1.5, heat: false, explore: false, ...LAYERS_DEFAULT },
      exploreInfo: null, // {tiles, square, cluster} while the explorer tiles are on
      stopsNote: "", // layer "Einkehr": zoom closer / not reachable
      panelOpen: WIDE.matches && !this.planMode,
      toursOn: true, // planner only: the own tours shown at all
      total: 0,
      hasItems: false, // anything at all, hidden or not (the empty hint is only for no data)
      poiCount: 0,
      hiddenCount: 0,
      filteredCount: 0,
      filteredList: [],
      listRows: [], // the list as shown: "Touren" first, "POIs" below, each with a heading
      types: [],
      presentTypes: [],
      activeTypes: [],
      showPois: true,
      showRecorded: true,
      showPlanned: true,
      planCount: 0,
      trackCount: 0,
      text: "",
      months: [],
      histogram: [], // per month {h: tours, p: photos (only with "Alle Fotos")}
      photoBars: false,
      dateRange: { min: 0, max: 0 },
      view: { min: 0, max: 0 }, // the part of the time axis the slider shows (zoom)
      distMax: 100,
      distStep: 1,
      distRange: { min: 0, max: 100 },
      durMax: 10,
      durRange: { min: 0, max: 10 },
      ascMax: 1000,
      ascStep: 50,
      ascRange: { min: 0, max: 1000 },
      spdMax: 40,
      spdRange: { min: 0, max: 40 },
      photoKind: "tours", // which photos the photo button shows: of the tours / all
      presentWx: [], // weather categories some tour has (WEATHER entries)
      activeWx: [],
      sourceCounts: { library: 0, garmin: 0, plans: 0 }, // visible-able items per card button
      presentGear: [], // the viewer's equipment some tour was done with ({id, name, kind, icon, label, nickname})
      gearMode: "all", // all (no filter) | some (only tours with one of activeGear)
      activeGear: [],
      gearDialog: false,
      tempLo: -10,
      tempHi: 35,
      tempRange: { min: -10, max: 35 },
      clockRange: { min: 0, max: 1440 }, // minutes of the strip as it is shown ...
      clockOffset: 0, // ... which starts at this time (minutes, steps of 15)
      sunRange: { min: 0, max: 100 }, // % of the strip as it is shown ...
      sunOffset: 0, // ... which starts this far into the solar day (0 = solar midnight)
      openGroups: [], // filter groups shown open (per user, with the chips)
      timeMode: "touch", // how a tour sits in the time windows (per user, with the chips)
      clockSpan: 1440, // minutes the clock strip shows (zoom); clockRange is relative to clockOffset
      sunSpan: 1, // part of the solar day the sun strip shows; sunRange in % of it
      selectedId: null,
      focus: null, // "only show this": {ids, label} - all filters step aside until "Alle zeigen"
      circle: null, // "Umkreis": {diameter, slider} - only tours through the circle (filters still apply)
      circleInfo: null, // what they add up to (circleStats + labels)
      circleSliderMax: SLIDER_MAX,
      photoNext: null, // photo search with more hits: {q, page} of the next page
      photoBusy: false, // photo search: more hits or places still loading
      selected: null,
      showPhotos: false,
      showAllPhotos: false, // every located Immich photo, not only those of tours
      query: "",
      searchOpen: false,
      searching: false,
      tourHits: [],
      placeHits: [],
      placeProvider: "",
      searchNote: "",
      hitIndex: -1,
      photoCount: null,
    };
  },

  computed: {
    // the clock window: from in [0, 1440), to in (from, from + 1440] - null while it is the whole day
    clockWindow() {
      const r = this.clockRange;
      if (r.max - r.min >= 1440) return null;
      const from = (this.clockOffset + r.min) % 1440;
      return { from, to: from + r.max - r.min };
    },
    // finer steps while zoomed in
    clockStep() { return this.clockSpan <= 360 ? 5 : 15; },
    // ticks of the clock strip where they are now: hours (every 3rd numbered) on the whole day,
    // half hours / quarters with every hour numbered when zoomed in; none cut at the edges
    clockTicks() {
      const span = this.clockSpan, off = this.clockOffset;
      const unit = span > 720 ? 60 : span > 300 ? 30 : 15, every = span > 720 ? 180 : 60;
      const ticks = [];
      for (let m = Math.ceil(off / unit) * unit; m <= off + span; m += unit) {
        const at = ((m - off) / span) * 100, mm = ((m % 1440) + 1440) % 1440;
        const major = mm % every === 0;
        ticks.push({ m, at, major, label: major && at > 3 && at < 97 ? String(Math.floor(mm / 60)) : "" });
      }
      return ticks;
    },
    clockLabel() {
      const w = this.clockWindow;
      if (!w) return tr("ganzer Tag");
      return w.to === w.from ? tr`um ${clockText(w.from)} Uhr` : tr`${clockText(w.from)}–${clockText(w.to)} Uhr`;
    },
    // the sun window: from in [0, 1), to in (from, from + 1] - null while it is the whole day
    sunWindow() {
      const r = this.sunRange, span = this.sunSpan;
      if (span >= 1 && r.max - r.min >= 100) return null;
      const q = (v) => Math.round(v * 1000) / 1000;
      const from = q((this.sunOffset + (r.min / 100) * span) % 1);
      return { from, to: q(from + ((r.max - r.min) / 100) * span) };
    },
    sunText() {
      const w = this.sunWindow;
      if (!w) return tr("ganzer Tag");
      return w.to === w.from ? sunLabel(w.from) : `${sunLabel(w.from)} – ${sunLabel(w.to)}`;
    },
    // the groups of the filter card: what each is set to, in one line
    filterGroups() {
      const span = (r, max, unit) => (r.min > 0 && r.max < max ? `${r.min}–${r.max} ${unit}`
        : r.min > 0 ? tr`ab ${r.min} ${unit}` : r.max < max ? tr`bis ${r.max} ${unit}` : "");
      const join = (...parts) => parts.filter(Boolean).join(" · ");
      const size = join(span(this.distRange, this.distMax, "km"), span(this.durRange, this.durMax, "h"));
      const effort = join(span(this.ascRange, this.ascMax, tr("hm")), span(this.spdRange, this.spdMax, "km/h"));
      const clock = this.clockWindow ? this.clockLabel : "";
      let time = join(clock, this.sunWindow ? this.sunText : "");
      if (time && this.timeMode !== "touch") time += ` · ${TIME_MODE_OPTS.find((o) => o.value === this.timeMode).label}`;
      const wxOn = this.activeWx.length !== this.presentWx.length;
      const wxNames = this.presentWx.filter((w) => this.activeWx.includes(w.key)).map((w) => w.label);
      const tempOn = this.tempRange.min > this.tempLo || this.tempRange.max < this.tempHi;
      const weather = join(wxOn ? (wxNames.length > 2 ? tr`${wxNames.length} Arten` : wxNames.join(", ")) : "",
                           tempOn ? tr`${this.tempRange.min} bis ${this.tempRange.max} °C` : "");
      const picked = this.pickedGear;
      const gear = this.gearMode !== "some" ? "" : !picked.length ? tr("nichts gewählt")
        : picked.length === 1 ? picked[0].name : tr`${picked.length} Teile`;
      const groups = [
        { key: "size", label: tr("Länge & Dauer"), icon: "straighten", summary: size },
        { key: "effort", label: tr("Aufstieg & Tempo"), icon: "trending_up", summary: effort },
        { key: "time", label: tr("Tageszeit"), icon: "schedule", summary: time },
        this.presentWx.length && { key: "weather", label: tr("Wetter"), icon: "wb_cloudy", summary: weather },
        this.presentGear.length && { key: "gear", label: tr("Ausrüstung"), icon: "backpack", summary: gear },
      ].filter(Boolean);
      return groups.map((g) => ({ ...g, active: !!g.summary, summary: g.summary || tr("alle") }));
    },
    pickedGear() { return this.presentGear.filter((g) => this.activeGear.includes(g.id)); },
    // the equipment dialog: bikes, shoes, other - active pieces first
    gearGroups() {
      const kinds = [["bike", tr("Räder")], ["shoes", tr("Schuhe")], ["other", tr("Sonstiges")]];
      return kinds.map(([kind, label]) => ({
        kind, label, items: this.presentGear.filter((g) => (g.kind || "other") === kind).sort((a, b) => a.retired - b.retired),
      })).filter((grp) => grp.items.length);
    },
    prefsKey() {
      return this.planMode ? `pf-map-${this.cacheKey}-plan` : `pf-map-${this.cacheKey}`;
    },
    layers() {
      return { base: this.prefs.base, relief: this.prefs.relief, contours: this.prefs.contours,
               vary: this.prefs.vary !== false, poiNames: !!this.prefs.poiNames,
               hiking: !!this.prefs.hiking, cycling: !!this.prefs.cycling, mtb: !!this.prefs.mtb,
               stops: !!this.prefs.stops };
    },
    providerName() {
      return PROVIDER_NAMES[this.placeProvider] || "";
    },
    visibleBars() {
      return this.histogram.slice(this.view.min, this.view.max + 1).map((c, j) => ({ ...c, i: this.view.min + j }));
    },
    zoomed() {
      return this.months.length > 0 && (this.view.min > 0 || this.view.max < this.months.length - 1);
    },
    dateLabel() {
      if (!this.months.length) return "";
      return `${monthLabel(this.months[this.dateRange.min])} – ${monthLabel(this.months[this.dateRange.max])}`;
    },
    // how the filtered tours are drawn: lines, heatmap or discovered tiles
    overlay() {
      return this.prefs.heat ? "heat" : this.prefs.explore ? "explore" : "lines";
    },
    photosOn() {
      return this.showPhotos || this.showAllPhotos;
    },
    filterActive() {
      return (
        !!this.text ||
        this.activeTypes.length !== this.presentTypes.length ||
        !this.showPois || !this.showRecorded || !this.showPlanned ||
        this.dateRange.min > 0 || this.dateRange.max < this.months.length - 1 ||
        this.distRange.min > 0 || this.distRange.max < this.distMax ||
        this.durRange.min > 0 || this.durRange.max < this.durMax ||
        this.ascRange.min > 0 || this.ascRange.max < this.ascMax ||
        this.spdRange.min > 0 || this.spdRange.max < this.spdMax ||
        this.activeWx.length !== this.presentWx.length ||
        this.gearMode === "some" ||
        this.tempRange.min > this.tempLo || this.tempRange.max < this.tempHi ||
        !!this.clockWindow || !!this.sunWindow
      );
    },
  },

  watch: {
    text() { this.scheduleFilter(); },
    activeTypes() { this.scheduleFilter(); this.persistView(); },
    showPois() { this.scheduleFilter(); this.persistView(); },
    showRecorded() { this.scheduleFilter(); this.persistView(); },
    showPlanned() { this.scheduleFilter(); this.persistView(); },
    dateRange() { this.scheduleFilter(); },
    distRange(r) { this.noteWant("dist", r); this.scheduleFilter(); },
    durRange(r) { this.noteWant("dur", r); this.scheduleFilter(); },
    ascRange(r) { this.noteWant("asc", r); this.scheduleFilter(); },
    spdRange(r) { this.noteWant("spd", r); this.scheduleFilter(); },
    activeWx() { this.scheduleFilter(); },
    activeGear() { this.scheduleFilter(); },
    gearMode() { this.scheduleFilter(); },
    tempRange() { this.scheduleFilter(); },
    clockWindow() { this.scheduleFilter(); },
    timeMode() { this.scheduleFilter(); this.persistView(); },
    sunWindow() { this.scheduleFilter(); },
    hiddenSources() { if (this.store) this.rebuild(false); },
    // "Nur das zeigen" on or off: the sidebar shows its own "Alle zeigen" meanwhile
    focus(v, old) {
      if (!!v !== !!old || v?.label !== old?.label) this.$emit("focus", { on: !!v, label: v?.label || "" });
    },
    // the phone sheet keeps a dragged height while open; closed and reopened it is full again
    panelOpen(open) {
      if (open) return;
      this.sheetHeight = null;
      if (this.$refs.panel) this.$refs.panel.style.height = "";
    },
    showPhotos(on) {
      if (on) {
        this.showAllPhotos = false; // one photo mode at a time
        this.photoKind = "tours";
      }
      this.persistView();
      try {
        localStorage.setItem(`pf-photos-${this.cacheKey}`, on ? "1" : "0");
      } catch (e) {
        /* per-viewer convenience only */
      }
      if (on && !this.photos) this.loadPhotos();
      else this.updatePhotos();
    },
    showAllPhotos(on) {
      if (on) {
        this.showPhotos = false;
        this.photoKind = "all";
      }
      this.persistView();
      if (on && !this.allPhotos) this.loadAllPhotos();
      else this.rebuild(false); // the time range covers the photos only in this mode
    },
  },

  async mounted() {
    this.onFocusKey = (e) => {
      if (e.key !== "Escape") return;
      if (this.circle) this.closeCircle();
      else if (this.focus) this.clearFocus();
    };
    document.addEventListener("keydown", this.onFocusKey);
    this.onBack = (e) => { if (this.back()) e.preventDefault(); };
    window.addEventListener("pf-back", this.onBack);
    // non-reactive stores: thousands of items must not become Vue proxies
    this.store = new OverviewStore(this.dataUrl, this.cacheKey); // shared with the dashboard
    this.items = this.store.items; // id -> {id, kind, type, start, dist, dur, moving, asc, name, geom, ...}
    // the sliders' ranges the user chose (null = up to the top) and the last ones set by code
    this.want = { dist: null, dur: null, asc: null, spd: null };
    this.assigned = {};
    this.bboxes = new Map();
    this.symbols = {};
    this.entries = new Map(); // id -> list entry, built once per data change
    this.photos = null; // Map photo id -> {lon, lat, items: [item ids]}, loaded on demand
    this.allPhotos = null; // [[id, lon, lat, taken], ...]: every located photo ("Alle Fotos")
    this.photoMatch = null; // photo search hits while its focus is on: [[id, lon, lat, taken, [tours]]]
    this.photoFound = null; // the photo search behind it: {q, photos, tours, unlocated} (pages so far)
    this.visibleIds = new Set();
    this.coords = new Map(); // track id -> [[lon, lat], ...] (the features' own arrays)
    this.heatSamples = new Map(); // track id -> [[lon, lat], ...] every heatSpacing metres
    this.exploreTiles = new Map(); // track id -> [tile keys] (explorer tiles, zoom 14)
    this.heatSpacing = HEAT_MIN_SPACING_M;
    // data (IndexedDB + delta request) loads while the map and its style initialize
    const dataPromise = this.store.fetch();
    this.prefs = loadPrefs(`pf-map-${this.cacheKey}`, this.prefs);
    // the user's settings from the server win over this browser's (same on every device)
    if (this.viewPrefs?.map) this.prefs = { ...this.prefs, ...this.viewPrefs.map };
    // the planner starts from them but keeps its own changes (heatmap, tiles, 3D) apart
    if (this.planMode) this.prefs = { ...loadPrefs(this.prefsKey, this.prefs), threeD: false };
    const { style, ok } = await loadStyle(this.mapConfig);
    this.basemapMissing = !ok;
    const taken = takeHandoff(); // always used up: a reload must not show an old snapshot
    const hand = this.handoff ? taken : null;
    const view = hand || this.savedView();
    this.map = new maplibregl.Map({
      container: this.$refs.map,
      style,
      center: view?.center ?? [10.5, 47.8],
      zoom: view?.zoom ?? 6,
      bearing: hand?.bearing ?? 0,
      pitch: hand?.pitch ?? 0,
      attributionControl: { compact: true },
      locale: {
        "GeolocateControl.FindMyLocation": tr("Auf meinen Standort zentrieren"),
        "GeolocateControl.LocationNotAvailable": tr("Standort nicht verfügbar"),
      },
      dragRotate: false, // only in 3D (setTerrain enables it)
      maxPitch: 75,
    });
    this.map.touchZoomRotate.disableRotation();
    const veil = hand?.img ? this.showHandoff(hand.img) : null;
    // the snapshot the page showed from its first paint (pwa.py): this map's own copy takes over
    requestAnimationFrame(() => document.getElementById("pf-early-handoff")?.remove());
    // leaving for the other map page (header, the planner's close): hand the camera and a
    // snapshot over before the navigation starts
    this.onLeave = (e) => { if (e.target.closest?.(".q-header, .pf-nav-leave")) this.handOver(); };
    document.addEventListener("pointerdown", this.onLeave, true);
    this.map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
    // "where am I": the device's location service (the browser asks once; needs HTTPS). The
    // position stays in the browser - nothing goes to the server.
    if ("geolocation" in navigator) this.addGeolocate();
    this.map.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "bottom-left");
    this.map.on("styleimagemissing", (e) => this.addPoiImage(e.id));
    // phone browsers may report a desktop width while the page loads: the filter panel follows
    // the real breakpoint, so on a phone it ends up closed with its button visible
    this.onWide = (e) => {
      this.panelOpen = e.matches && !this.planMode;
      // the sheet's dragged height is a phone thing; the side panel sizes itself
      if (this.$refs.panel) this.$refs.panel.style.height = !e.matches && this.sheetHeight ? `${this.sheetHeight}px` : "";
    };
    WIDE.addEventListener("change", this.onWide);
    if (!WIDE.matches) this.panelOpen = false;
    if (this.planMode) {
      try { this.toursOn = localStorage.getItem(`pf-plan-tours-${this.cacheKey}`) !== "0"; } catch (e) { /* default on */ }
    }
    this.bindSheetSwipe();
    // the icon font before the first POI images, so they are drawn complete right away
    await Promise.race([document.fonts.load('44px "Material Icons"', "place"), new Promise((r) => setTimeout(r, 1500))]).catch(() => {});
    // a photo search loading in the background fits the map again only if nobody moved it
    this.map.on("movestart", (e) => { if (e.originalEvent && this.photoFound) this.photoFound.moved = true; });
    this.map.on("moveend", () => {
      this.saveView();
      if (this.prefs.explore) this.updateExploreGrid();
    });
    this.resizeObserver = new ResizeObserver(() => this.map.resize());
    this.resizeObserver.observe(this.$el);
    await new Promise((resolve) => (this.map.loaded() ? resolve() : this.map.once("load", resolve)));
    this.addLayers();
    this.addPhotoLayers();
    this.addHeatLayers();
    this.addExploreLayers();
    if (!this.planMode) this.bindEvents();
    this.offer = await setupOverlays(this.map, this.mapConfig, "tracks-casing");
    this.applyPoiNames();
    if (this.prefs.stops) this.applyStops();
    this.hasDem = this.offer.dem;
    applyLayers(this.map, this.mapConfig, this.layers);
    if (this.hasDem && this.prefs.threeD) setTerrain(this.map, true, this.prefs.exaggeration);
    // the planner shows its route, not all tours: it never fits the map to them
    if (this.planMode) this.$emit("ready", this.map);
    await this.load(!view && !this.planMode, dataPromise);
    // the snapshot of the previous page goes once the tours are drawn
    if (veil) this.map.once("idle", () => { veil.style.opacity = "0"; setTimeout(() => veil.remove(), 400); });
    const chips = this.viewPrefs?.chips;
    if (chips && this.planMode) {
      const off = new Set(chips.hiddenTypes || []);
      this.activeTypes = this.presentTypes.map((t) => t.key).filter((k) => !off.has(k));
      this.showPois = false; // POIs only clutter the planning map
      this.showRecorded = chips.rec !== false;
      this.showPlanned = chips.plan !== false;
    } else if (chips) {
      const off = new Set(chips.hiddenTypes || []);
      this.activeTypes = this.presentTypes.map((t) => t.key).filter((k) => !off.has(k));
      this.showPois = chips.pois !== false;
      this.showRecorded = chips.rec !== false;
      this.showPlanned = chips.plan !== false;
      if (chips.photoKind === "all" || chips.photoKind === "tours") this.photoKind = chips.photoKind;
      if (Array.isArray(chips.groups)) this.openGroups = chips.groups.filter((k) => FILTER_GROUPS.includes(k));
      if (TIME_MODES.includes(chips.timeMode)) this.timeMode = chips.timeMode;
      if (this.photosUrl && chips.photos) this.showPhotos = true;
      else if (this.photosUrl && chips.allPhotos) this.showAllPhotos = true;
    } else {
      try {
        if (this.photosUrl && localStorage.getItem(`pf-photos-${this.cacheKey}`) === "1") this.showPhotos = true;
      } catch (e) {
        /* storage blocked: the layer just starts hidden */
      }
    }
    this.$nextTick(() => (this.viewReady = true));
  },

  unmounted() {
    if (this.flowFrame) cancelAnimationFrame(this.flowFrame);
    document.removeEventListener("pointerdown", this.onLeave, true);
    document.removeEventListener("keydown", this.onFocusKey);
    window.removeEventListener("pf-back", this.onBack);
    WIDE.removeEventListener("change", this.onWide);
    this.resizeObserver?.disconnect();
    this.map?.remove();
  },

  methods: {
    // the phone's back button/gesture (pf-back from app/pwa.py): closes one thing at a time,
    // like an app - search results, popup, filter sheet, selection, "Nur ..." - true if it did
    back() {
      if (this.searchOpen && (this.tourHits.length || this.placeHits.length || this.searchNote)) {
        this.searchOpen = false;
        document.activeElement?.blur?.();
      } else if (this.popup?.isOpen()) {
        this.popup.remove();
      } else if (!WIDE.matches && this.panelOpen) {
        this.panelOpen = false;
      } else if (this.selected) {
        this.selectItem(null);
      } else if (this.circle) {
        this.closeCircle();
      } else if (this.focus) {
        this.clearFocus();
      } else if (this.placeMarker) {
        this.clearSearch();
      } else {
        return false;
      }
      return true;
    },

    // phone: the filter sheet is resized by dragging - down anywhere in it (as long as
    // nothing inside is scrolled, then it scrolls), up and down on the grip/head. It stays at
    // any height while open; only the last bit (below SHEET_CLOSE_PX) snaps it away, and it
    // reopens at full height. Horizontal drags
    // (sliders, chips) are left alone; preventDefault keeps pull-to-refresh from reloading.
    // MapLibre greys the button out for good once the browser says "denied" (site permission
    // blocked, the OS location service off - common on PCs) and never says why: the button stays
    // clickable here and explains; it works again as soon as the browser hands out a position.
    addGeolocate() {
      const coarse = window.matchMedia("(pointer: coarse)").matches;
      const geo = new maplibregl.GeolocateControl({
        // high accuracy only where there is GPS: desktop browsers can time out waiting for it
        positionOptions: { enableHighAccuracy: coarse, timeout: 15000 },
        trackUserLocation: true, showAccuracyCircle: true, fitBoundsOptions: { maxZoom: 15 },
      });
      this.map.addControl(geo, "top-right");
      const box = geo._container;
      let blocked = false, code = null;
      const explain = () => {
        this.$q.notify({ message: locateHint(code), type: "warning", timeout: 9000, multiLine: true, position: "top" });
      };
      geo.on("error", (e) => { // once per attempt (MapLibre stops watching on an error)
        code = e?.code ?? null;
        explain();
      });
      const btn = () => box?.querySelector("button.maplibregl-ctrl-geolocate");
      const unblock = () => {
        const b = btn();
        if (!geo._setup || !b || !b.disabled) return; // disabled until its setup finished, too
        blocked = true;
        b.disabled = false;
        b.classList.add("pf-geo-blocked");
      };
      if (box) {
        new MutationObserver(unblock).observe(box, { attributes: true, subtree: true, attributeFilter: ["disabled"] });
        // denied from the start: the setup sets "disabled" again (no attribute change to observe)
        [1500, 5000].forEach((ms) => setTimeout(unblock, ms));
        box.addEventListener("click", (e) => {
          if (!blocked) return;
          e.stopImmediatePropagation();
          e.preventDefault();
          // allowed in the meantime? then hand over to MapLibre again
          navigator.geolocation.getCurrentPosition(() => {
            blocked = false;
            btn()?.classList.remove("pf-geo-blocked");
            geo.trigger();
          }, (err) => { code = err.code; explain(); }, { timeout: 10000 });
        }, true);
      }
    },

    bindSheetSwipe() {
      const panel = this.$refs.panel;
      let start = null; // {x, y, h, drag: null | true | false, head, height}
      const scrolled = (el) => {
        for (let n = el; n && n !== panel; n = n.parentElement) if (n.scrollTop > 0) return true;
        return false;
      };
      const maxHeight = () => (panel.parentElement?.clientHeight || window.innerHeight) - 56;
      panel.addEventListener("touchstart", (e) => {
        if (WIDE.matches || e.touches.length !== 1) return (start = null);
        const t = e.touches[0];
        const head = !!e.target.closest(".pf-panel-grip, .pf-panel-head");
        const blocked = !head && (scrolled(e.target) || e.target.closest(".q-slider, .pf-strip"));
        start = { x: t.clientX, y: t.clientY, h: panel.offsetHeight, drag: blocked ? false : null, head };
      }, { passive: true });
      panel.addEventListener("touchmove", (e) => {
        if (!start || start.drag === false) return;
        const t = e.touches[0];
        const dx = t.clientX - start.x, dy = t.clientY - start.y;
        if (start.drag === null) {
          if (Math.abs(dx) < 6 && Math.abs(dy) < 6) return;
          // in the body only downwards (upwards it scrolls the list); on the head both ways
          start.drag = Math.abs(dy) > Math.abs(dx) && (dy > 0 || start.head);
          if (!start.drag) return;
        }
        e.preventDefault();
        start.height = Math.max(0, Math.min(maxHeight(), start.h - dy));
        panel.style.transition = "none";
        panel.style.height = `${start.height}px`;
      }, { passive: false });
      const end = () => {
        if (!start?.drag) return (start = null);
        const h = start.height ?? start.h;
        start = null;
        if (h < SHEET_CLOSE_PX) { // the last bit: snap away, reopen at the height it had before
          panel.style.transition = "transform .18s ease";
          panel.style.transform = `translateY(${h}px)`;
          setTimeout(() => {
            this.panelOpen = false; // the watcher drops the dragged height: reopens fully
            panel.style.transition = panel.style.transform = "";
          }, 180);
          return;
        }
        // near the top: back to the natural height (as large as its content, up to the max)
        this.sheetHeight = h > maxHeight() - 24 ? null : Math.round(h);
        panel.style.height = this.sheetHeight ? `${this.sheetHeight}px` : "";
      };
      panel.addEventListener("touchend", end);
      panel.addEventListener("touchcancel", end);
    },

    // ------------------------------------------------------------ data

    async load(fitAll = false, pending = null) {
      try {
        const { cached, data } = await this.store.load(pending);
        this.types = this.store.types;
        this.symbols = this.store.symbols;
        if (cached || data) this.rebuild(fitAll && !(cached && this.savedView()));
      } finally {
        this.loading = false;
        this.$emit("loaded", { total: this.total });
      }
    },

    async refresh() {
      await this.load(false);
      if (this.photos) await this.loadPhotos();
    },

    // ------------------------------------------------------------ search

    // own tours instantly from the loaded data; places from the server (Photon while typing,
    // Nominatim only on Enter - its usage policy forbids autocomplete)
    onQuery(value) {
      const q = (value || "").trim().toLowerCase();
      this.hitIndex = -1;
      this.searchOpen = true;
      const hits = [];
      if (q.length >= 2) {
        for (const it of this.items.values()) {
          if (this.isOff(it) || it.dup || !(it.name || "").toLowerCase().includes(q)) continue;
          hits.push(this.entries.get(it.id) || this.listEntry(it));
        }
        hits.sort((a, b) => (b.start ?? -Infinity) - (a.start ?? -Infinity));
      }
      this.tourHits = hits.slice(0, 5);
      this.placeHits = [];
      this.searchNote = "";
      clearTimeout(this.searchTimer);
      if (this.geocoder === "off" || q.length < 3) return;
      if (this.geocoder === "photon") {
        this.searchTimer = setTimeout(() => this.fetchPlaces(value, false), 350);
      } else {
        this.searchNote = tr("Enter drücken, um Orte zu suchen");
      }
    },

    submitSearch() {
      if (this.hitIndex >= 0) {
        const all = [...this.tourHits, ...this.placeHits];
        if (this.hitIndex >= all.length) return this.photoSearch(this.query); // the photo entry
        const hit = all[this.hitIndex];
        if (this.hitIndex < this.tourHits.length) this.pickTour(hit);
        else this.pickPlace(hit);
        return;
      }
      clearTimeout(this.searchTimer);
      if (this.geocoder !== "off" && (this.query || "").trim().length >= 3) this.fetchPlaces(this.query, true);
    },

    async fetchPlaces(query, submit) {
      this.searchAbort?.abort();
      const ctrl = (this.searchAbort = new AbortController());
      const c = this.map.getCenter();
      const params = new URLSearchParams({ q: query.trim(), lon: c.lng.toFixed(2), lat: c.lat.toFixed(2) });
      if (submit) params.set("submit", "1");
      this.searching = true;
      try {
        const res = await fetch(`/api/geocode?${params}`, { credentials: "same-origin", signal: ctrl.signal });
        if (!res.ok) throw new Error(String(res.status));
        const data = await res.json();
        if (ctrl.signal.aborted || query !== this.query) return; // a newer query is on its way
        this.placeHits = data.results;
        this.placeProvider = data.provider;
        this.searchNote = !data.results.length ? (this.tourHits.length ? "" : tr("Nichts gefunden"))
          : data.fallback ? tr`${PROVIDER_NAMES[this.geocoder]} nicht erreichbar – Ergebnisse von ${PROVIDER_NAMES[data.provider]}` : "";
        this.searchOpen = true;
      } catch (e) {
        if (e.name === "AbortError") return;
        this.placeHits = [];
        this.searchNote = submit ? tr("Ortssuche gerade nicht erreichbar") : tr("Ortssuche nicht erreichbar – Enter versucht es über OpenStreetMap");
      } finally {
        if (this.searchAbort === ctrl) this.searching = false;
      }
    },

    moveHit(delta) {
      const photo = this.photosUrl && (this.query || "").trim().length >= 2 ? 1 : 0;
      const n = this.tourHits.length + this.placeHits.length + photo;
      if (!n) return;
      this.searchOpen = true;
      this.hitIndex = (this.hitIndex + delta + n + 1) % (n + 1) - 1; // -1 = back in the input
    },

    // Immich's content search (CLIP): the matching photos on the map and the tours during which
    // they were taken, shown like "Nur das zeigen". It searches what the photo mode shows: with
    // "Fotos" only photos of the filtered tours, with "Alle Fotos" those in the time range (with
    // neither, "Alle Fotos" goes on - the results must be clickable). The best PHOTO_QUICK
    // come first, the full page and the places of photos without GPS follow in the background;
    // page 2, 3, ... ("Mehr") add the next best.
    async photoSearch(raw, page = 1) {
      const q = (raw || "").trim();
      if (q.length < 2 || !this.photosUrl) return;
      // a photo search, not a place search: pending/arriving suggestions stay away
      clearTimeout(this.searchTimer);
      this.searchAbort?.abort();
      this.tourHits = [];
      this.placeHits = [];
      this.searchOpen = false;
      document.activeElement?.blur?.();
      this.searchNote = "";
      const token = (this.photoToken = (this.photoToken || 0) + 1); // a newer search wins
      if (page === 1 || this.photoFound?.q !== q) {
        page = 1;
        if (!this.showPhotos && !this.showAllPhotos) this.showAllPhotos = true;
        const f = this.currentFilter();
        this.photoFound = {
          q, photos: [], seen: new Set(), unlocated: 0, moved: false,
          scope: this.showPhotos ? this.filterScope() : null, from: f.from, to: f.to,
        };
      }
      const found = this.photoFound;
      this.searching = true;
      this.photoBusy = true;
      try {
        let shown = !!found.photos.length;
        if (page === 1) {
          await this.photoPage(q, 1, PHOTO_QUICK, token);
          if (token !== this.photoToken) return;
          if (found.photos.length) {
            this.showPhotoHits(true);
            shown = true;
            this.searching = false; // the rest comes in the background (spinner in the chip)
          }
        }
        const more = await this.photoPage(q, page, 0, token);
        if (token !== this.photoToken) return;
        if (!found.photos.length) {
          this.searchNote = found.scope ? tr("Keine passenden Fotos während der gefilterten Touren")
            : found.unlocated ? tr`${found.unlocated} Fotos passen, aber keins hat einen Ort` : tr("Keine passenden Fotos");
          this.searchOpen = true;
          return;
        }
        this.showPhotoHits(!shown || !found.moved); // fit again unless the map was moved meanwhile
        this.photoNext = more ? { q, page: page + 1 } : null;
      } catch (e) {
        if (token !== this.photoToken) return;
        this.searchNote = tr`Fotosuche nicht möglich: ${e.message}`;
        this.searchOpen = true;
      } finally {
        if (token === this.photoToken) {
          this.searching = false;
          this.photoBusy = false;
        }
      }
    },

    // one page of hits into photoFound (in scope, each photo once); photos without GPS are
    // placed in the background. Returns whether Immich has more.
    async photoPage(q, page, size, token) {
      const url = this.photosUrl.replace(/\/photos$/, "/search");
      const params = new URLSearchParams({ q, page: String(page) });
      if (size) params.set("size", String(size));
      const res = await fetch(`${url}?${params}`, { credentials: "same-origin" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || tr`Fehler ${res.status}`);
      if (token !== this.photoToken) return false;
      const found = this.photoFound;
      const pending = new Set(data.pending || []);
      const waiting = [];
      for (const p of data.photos || []) {
        if (found.seen.has(p[0])) continue;
        let tours = p[4].filter((t) => this.items.has(t));
        if (found.scope) { // "Fotos": only photos of the filtered tours
          tours = tours.filter((t) => found.scope.has(t));
          if (!tours.length) continue;
        } else if (found.from != null && (p[3] < found.from || p[3] >= found.to)) {
          continue; // "Alle Fotos": the time range
        }
        found.seen.add(p[0]);
        found.photos.push([p[0], p[1], p[2], p[3], tours]);
        if (pending.has(p[0])) waiting.push(p[0]);
      }
      if (!size) found.unlocated += data.unlocated || 0;
      if (waiting.length) this.placePhotos(waiting, token);
      return !!data.more;
    },

    // photos without GPS: their place on the track comes later (reading a FIT file takes time)
    async placePhotos(ids, token) {
      try {
        const url = this.photosUrl.replace(/\/photos$/, "/search/place");
        const res = await fetch(`${url}?ids=${ids.join(",")}`, { credentials: "same-origin" });
        if (!res.ok || token !== this.photoToken) return;
        const byId = new Map(this.photoFound.photos.map((p) => [p[0], p]));
        for (const [id, lon, lat] of (await res.json()).placed) {
          const p = byId.get(id);
          if (p) { p[1] = lon; p[2] = lat; }
        }
        if (token === this.photoToken && this.photoMatch) this.updatePhotos();
      } catch (e) {
        /* they stay off the map */
      }
    },

    showPhotoHits(fit) {
      const found = this.photoFound;
      const tours = [];
      for (const p of found.photos) for (const t of p[4]) if (!tours.includes(t)) tours.push(t);
      const n = found.photos.length, k = tours.length;
      const label = tr`Fotos „${found.q}“ · ${n} ${n === 1 ? tr("Foto") : tr("Fotos")}` +
        (k ? `, ${k} ${k === 1 ? "Tour" : tr("Touren")}` : "");
      // the results on the map (the filter sheet stays as it is)
      this.focusOn(tours, label, found.photos, fit);
    },

    // the tours the filter lets through (whatever is focused right now)
    filterScope() {
      const f = this.currentFilter();
      const ids = new Set();
      for (const it of this.items.values()) {
        if (it.kind === "track" && !this.isOff(it) && !it.dup && this.matches(it, f)) ids.add(it.id);
      }
      return ids;
    },

    placeIcon(p) {
      return PLACE_ICONS[p.kind] || "place";
    },

    pickTour(hit) {
      this.searchOpen = false;
      this.selectItem(hit.id, true);
    },

    pickPlace(p) {
      this.searchOpen = false;
      this.query = p.name;
      this.placeMarker?.remove();
      const el = document.createElement("div");
      el.className = "pf-place-marker";
      el.innerHTML = '<i class="material-icons">place</i>';
      const label = document.createElement("span");
      label.textContent = p.name; // text only: names come from a third-party service
      el.appendChild(label);
      // offer to keep the place as a POI in the library
      const box = document.createElement("div");
      box.className = "pf-item-popup";
      const title = document.createElement("div");
      title.className = "pf-photo-popup-title";
      title.textContent = p.name;
      const save = menuButton("bookmark_add", tr("Als POI speichern"), "pf-save-place", () => {
        this.placePopup?.remove();
        this.$emit("save-place", { name: p.name, detail: p.detail, lat: p.lat, lon: p.lon, kind: p.kind });
      });
      box.append(title, save);
      if (this.planMode) { // the planner: the place as start, destination or Zwischenziel
        const row = document.createElement("div");
        row.className = "pf-place-plan";
        for (const [which, text, icon] of [["start", tr("Als Start"), "flag"], ["via", tr("Als Zwischenziel"), "navigation"],
          ["end", tr("Als Ziel"), "sports_score"]]) {
          row.appendChild(menuButton(icon, text, `pf-place-${which}`, () => {
            this.placePopup?.remove();
            this.placeMarker?.remove();
            this.$emit("plan-place", { which, lon: p.lon, lat: p.lat, name: p.name });
          }));
        }
        box.prepend(title);
        box.insertBefore(row, save);
      }
      this.placePopup = new maplibregl.Popup({ closeButton: true, maxWidth: "260px", offset: 34 }).setDOMContent(box);
      this.placeMarker = new maplibregl.Marker({ element: el, anchor: "bottom" }).setLngLat([p.lon, p.lat])
        .setPopup(this.placePopup).addTo(this.map);
      this.placeMarker.togglePopup();
      const b = p.bbox;
      const small = !b || (Math.abs(b[2] - b[0]) < 0.01 && Math.abs(b[3] - b[1]) < 0.01);
      if (small) this.map.flyTo({ center: [p.lon, p.lat], zoom: Math.max(this.map.getZoom(), 13) });
      else this.map.fitBounds([[b[0], b[1]], [b[2], b[3]]], { padding: this.fitPadding(), maxZoom: 14 });
      if (window.innerWidth < 800) this.panelOpen = false;
    },

    clearSearch() {
      this.query = "";
      this.tourHits = [];
      this.placeHits = [];
      this.searchNote = "";
      this.hitIndex = -1;
      this.placeMarker?.remove();
      this.placeMarker = null;
    },

    // phone: the search takes the screen's top, the filter sheet steps aside
    onSearchFocus() {
      this.searchOpen = true;
      if (!WIDE.matches) this.panelOpen = false;
    },

    closeSearchSoon() {
      setTimeout(() => (this.searchOpen = false), 150);
    },

    // ------------------------------------------------------------ display modes

    // display settings go to the server (debounced), so every device of the user shows the same
    setToursOn(on) {
      this.toursOn = on;
      try { localStorage.setItem(`pf-plan-tours-${this.cacheKey}`, on ? "1" : "0"); } catch (e) { /* convenience */ }
      this.scheduleFilter();
    },

    persistView() {
      if (!this.viewReady || this.planMode) return;
      clearTimeout(this.viewTimer);
      this.viewTimer = setTimeout(() => {
        const active = new Set(this.activeTypes);
        this.$emit("view-prefs", {
          map: { ...this.prefs },
          chips: {
            hiddenTypes: this.presentTypes.map((t) => t.key).filter((k) => !active.has(k)),
            pois: this.showPois, rec: this.showRecorded, plan: this.showPlanned, photos: this.showPhotos,
            allPhotos: this.showAllPhotos, photoKind: this.photoKind, groups: this.openGroups, timeMode: this.timeMode,
          },
        });
      }, 1000);
    },

    // items of a switched-off section (whole library / Garmin) count as hidden
    // hidden itself, or its section (library / Garmin) is switched off; a Garmin activity
    // linked into the library belongs to both and stays while either section is on
    isOff(it) {
      if (it.hidden) return true;
      if (it.kind === "track" && it.plan) return this.hiddenSources.includes("plans");
      if (it.linked) return this.hiddenSources.includes("garmin") && this.hiddenSources.includes("library");
      return this.hiddenSources.includes(it.src);
    },
    // which button of the visibility card an item belongs to: planned routes (from anywhere)
    // are "Routen", the rest goes by where it comes from
    sourceOf(it) {
      if (it.kind === "track" && it.plan) return "plans";
      return it.src === "garmin" && !it.linked ? "garmin" : "library";
    },
    toggleSource(src) {
      this.$emit("sources", { source: src, hidden: !this.hiddenSources.includes(src) });
    },

    toggle(key) {
      this.prefs[key] = !this.prefs[key];
      savePrefs(this.prefsKey, this.prefs);
      this.persistView();
      if (key === "threeD") setTerrain(this.map, this.prefs.threeD, this.prefs.exaggeration);
      else if (key === "heat") this.applyHeat();
      else if (key === "explore") this.applyExplore();
    },

    setOverlay(v) {
      this.prefs.heat = v === "heat";
      this.prefs.explore = v === "explore";
      savePrefs(this.prefsKey, this.prefs);
      this.persistView();
      this.applyHeat();
      this.applyExplore();
    },

    setPhotosOn(on) {
      this.showPhotos = on && this.photoKind === "tours";
      this.showAllPhotos = on && this.photoKind === "all";
    },

    // choosing which photos also switches them on
    setPhotoKind(kind) {
      this.photoKind = kind;
      this.setPhotosOn(true);
      this.persistView();
    },

    fmtNum(v) {
      return NUM_DE.format(v);
    },

    // base map (map/satellite) and elevation overlays (relief, contour lines)
    setLayer(key, value) {
      this.prefs[key] = value;
      savePrefs(this.prefsKey, this.prefs);
      this.persistView();
      if (key === "vary") this.rebuild(false);
      else if (key === "poiNames") this.applyPoiNames();
      else if (key === "stops") this.applyStops();
      else applyLayers(this.map, this.mapConfig, this.layers);
    },

    // layer "Einkehr": inns, cafés, Besen, huts in view (OSM via the server's Overpass cache)
    applyStops() {
      if (!this.stopsLayer && this.mapConfig?.stops && this.map) {
        this.stopsLayer = new StopsLayer(this.map, { preferred: (p) => isPreferred(p, this.stopWords) });
      }
      this.stopsLayer?.set(!!this.prefs.stops, (text, ms = 3500) => {
        this.stopsNote = text;
        clearTimeout(this.stopsNoteTimer);
        if (text) this.stopsNoteTimer = setTimeout(() => { this.stopsNote = ""; }, ms);
      });
    },

    applyExaggeration() {
      savePrefs(this.prefsKey, this.prefs);
      this.persistView();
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

    // explorer tiles below the tracks (which become thin lines then, like with the heatmap):
    // visited (green), the largest cluster (darker), the grid of the view (the unvisited gaps),
    // the largest square (orange outline) and the tiles missing for the next one (orange)
    addExploreLayers() {
      const empty = { type: "FeatureCollection", features: [] };
      this.map.addSource("explore", { type: "geojson", data: empty });
      this.map.addSource("explore-grid", { type: "geojson", data: empty });
      const below = "tracks-casing";
      this.map.addLayer({
        id: "explore-fill", type: "fill", source: "explore", filter: ["==", ["get", "k"], "tile"],
        layout: { visibility: "none" },
        paint: {
          "fill-color": ["case", ["get", "c"], "#1F5C3D", "#3F9A62"],
          "fill-opacity": ["case", ["get", "c"], 0.62, 0.5],
        },
      }, below);
      this.map.addLayer({
        id: "explore-missing", type: "fill", source: "explore", filter: ["==", ["get", "k"], "missing"],
        layout: { visibility: "none" },
        paint: { "fill-color": "#E08A2E", "fill-opacity": 0.45 },
      }, below);
      this.map.addLayer({
        id: "explore-grid", type: "line", source: "explore-grid", minzoom: 9,
        layout: { visibility: "none" },
        paint: {
          "line-color": darkBasemap(this.mapConfig) ? "#ECE6DA" : "#26241F",
          "line-opacity": ["interpolate", ["linear"], ["zoom"], 9, 0.12, 12, 0.3],
          "line-width": ["interpolate", ["linear"], ["zoom"], 9, 0.5, 14, 1],
        },
      }, below);
      this.map.addLayer({
        id: "explore-square", type: "line", source: "explore", filter: ["==", ["get", "k"], "square"],
        layout: { visibility: "none", "line-join": "round" },
        paint: { "line-color": "#E08A2E", "line-width": ["interpolate", ["linear"], ["zoom"], 6, 2, 12, 4] },
      }, below);
      this.map.addLayer({
        id: "explore-lines", type: "line", source: "items", filter: ["==", ["get", "kind"], "track"],
        layout: { visibility: "none", "line-cap": "round", "line-join": "round" },
        paint: {
          "line-color": darkBasemap(this.mapConfig) ? "#ECE6DA" : "#26241F",
          "line-width": ["interpolate", ["linear"], ["zoom"], 8, 0.6, 15, 2],
          "line-opacity": 0.55,
        },
      }, below);
    },

    // the tours as normal lines unless the heatmap or the explorer tiles draw them their way
    applyTrackLayers() {
      const plain = !this.prefs.heat && !this.prefs.explore;
      for (const id of ["tracks-casing", "tracks-hover", ...PATTERNS.map((p) => `tracks-${p}`)]) {
        this.map.setLayoutProperty(id, "visibility", plain ? "visible" : "none");
      }
      this.map.setLayoutProperty("explore-lines", "visibility", this.prefs.explore && !this.prefs.heat ? "visible" : "none");
    },

    updateExploreGrid() {
      const b = this.map.getBounds();
      const lines = this.map.getZoom() >= 9 ? gridLines([b.getWest(), b.getSouth(), b.getEast(), b.getNorth()]) : null;
      this.map.getSource("explore-grid")?.setData({
        type: "FeatureCollection",
        features: (lines || []).map((coordinates) => ({ type: "Feature", geometry: { type: "LineString", coordinates }, properties: {} })),
      });
    },

    flyToSquare() {
      const sq = this.exploreSquare;
      if (!sq) return;
      const [w, , , n] = tileBounds(sq.x - 1, sq.y - 1);
      const [, s, e] = tileBounds(sq.x + sq.size, sq.y + sq.size);
      this.map.fitBounds([[w, s], [e, n]], { padding: this.fitPadding(), maxZoom: 14 });
    },

    // explorer tiles of the tours that pass the current filter (computed here, from the
    // overview geometry; cached per track until the data changes). The planner plans against
    // the whole history: every own recorded tour, whatever the filter (as the server's
    // "new tiles" of a route, app/routing/personal.py)
    exploreIds() {
      if (!this.planMode) return this.visibleIds;
      const ids = [];
      for (const it of this.items.values()) {
        if (it.kind === "track" && !it.plan && !it.owner && !it.dup) ids.push(it.id);
      }
      return ids;
    },

    applyExplore() {
      if (!this.map?.getLayer("explore-fill")) return;
      const on = !!this.prefs.explore;
      for (const id of ["explore-fill", "explore-missing", "explore-grid", "explore-square"]) {
        this.map.setLayoutProperty(id, "visibility", on ? "visible" : "none");
      }
      this.applyTrackLayers();
      if (!on) {
        this.exploreInfo = null;
        return;
      }
      this.updateExploreGrid();
      const { features, square, info } = this.exploreFeatures(this.exploreIds());
      this.map.getSource("explore").setData({ type: "FeatureCollection", features });
      this.exploreSquare = square; // {size, x, y} of the largest square (non-reactive)
      this.exploreInfo = info;
    },

    // the explorer tiles of these tours as features (tiles, missing ones, the largest square)
    exploreFeatures(ids) {
      const tiles = new Set();
      for (const id of ids) {
        const coords = this.coords.get(id);
        if (!coords) continue;
        let keys = this.exploreTiles.get(id);
        if (!keys) {
          keys = [...lineTiles(coords)];
          this.exploreTiles.set(id, keys);
        }
        for (const k of keys) tiles.add(k);
      }
      const cluster = maxCluster(tiles);
      const square = maxSquare(tiles);
      const next = nextSquare(tiles, square);
      const poly = ([w, s, e, n]) => [[[w, s], [e, s], [e, n], [w, n], [w, s]]];
      const features = [];
      for (const k of tiles) {
        features.push({ type: "Feature", geometry: { type: "Polygon", coordinates: poly(tileBounds(tileX(k), tileY(k))) },
                        properties: { k: "tile", c: cluster.has(k) } });
      }
      if (square) {
        const [w, , , n] = tileBounds(square.x, square.y);
        const [, s, e] = tileBounds(square.x + square.size - 1, square.y + square.size - 1);
        features.push({ type: "Feature", geometry: { type: "LineString", coordinates: poly([w, s, e, n])[0] },
                        properties: { k: "square" } });
      }
      for (const k of next?.missing || []) {
        features.push({ type: "Feature", geometry: { type: "Polygon", coordinates: poly(tileBounds(tileX(k), tileY(k))) },
                        properties: { k: "missing" } });
      }
      return { features, square, info: { tiles: tiles.size, square: square?.size ?? 0, cluster: cluster.size,
                                         next: next?.size ?? 0, missing: next?.missing.length ?? 0 } };
    },

    // heat on: tracks give way to heatmap + glow lines; points follow the current filter
    applyHeat() {
      if (!this.map?.getLayer("heat")) return;
      const on = this.prefs.heat;
      for (const id of ["heat", "heat-lines"]) this.map.setLayoutProperty(id, "visibility", on ? "visible" : "none");
      this.applyTrackLayers();
      if (!on) return;
      this.map.getSource("heat").setData({ type: "FeatureCollection", features: this.heatFeatures(this.visibleIds) });
    },
    heatFeatures(ids) {
      // one MultiPoint per track instead of a feature per point: little memory, and the
      // tiling worker can still skip tracks outside a tile by their bbox
      const features = [];
      for (const id of ids) {
        const coords = this.coords.get(id);
        if (!coords) continue;
        let pts = this.heatSamples.get(id);
        if (!pts) {
          pts = samplePoints(coords, this.heatSpacing, []);
          this.heatSamples.set(id, pts);
        }
        features.push({ type: "Feature", geometry: { type: "MultiPoint", coordinates: pts }, properties: {} });
      }
      return features;
    },

    // The style for a picture of a route (the planner's PDF): this map's basemap with satellite
    // or not, the own tours as heatmap and/or explorer tiles (all own recorded tours, as the
    // planner counts them) - everything else of this map off. The live map stays untouched.
    shareStyle({ base = "map", heat = false, explore = false, bounds = null } = {}) {
      const style = this.map.getStyle();
      delete style.terrain;
      delete style.sky;
      style.projection = { type: "mercator" };
      const ids = this.exploreIds();
      const fc = (features) => ({ type: "FeatureCollection", features });
      if (style.sources.heat) style.sources.heat = { ...style.sources.heat, data: fc(heat ? this.heatFeatures(ids) : []) };
      if (style.sources.explore) style.sources.explore = { ...style.sources.explore, data: fc(explore ? this.exploreFeatures(ids).features : []) };
      if (style.sources["explore-grid"]) {
        const lines = explore && bounds ? gridLines(bounds) || [] : [];
        style.sources["explore-grid"] = { ...style.sources["explore-grid"],
          data: fc(lines.map((coordinates) => ({ type: "Feature", geometry: { type: "LineString", coordinates }, properties: {} }))) };
      }
      // only the own recorded tours under heatmap/tile lines (the overview's filter does not apply)
      const own = ["in", ["get", "id"], ["literal", ids]];
      const satellite = base === "satellite" && style.sources.satellite;
      const own_layers = /^(plan-|tracks-|pois|photos|stops|circle|seg-|known|sim|search|place|selected)/;
      style.layers = style.layers.filter((l) => !own_layers.test(l.id)).map((l) => {
        const vis = (on) => ({ ...l, layout: { ...(l.layout || {}), visibility: on ? "visible" : "none" } });
        if (l.id === "satellite") return vis(!!satellite);
        if (l.id === "plain" || l.id === "plain-water") return vis(false);
        if (l.id === "heat") return vis(heat);
        if (l.id === "heat-lines") return { ...vis(heat), filter: l.filter ? ["all", l.filter, own] : own };
        if (l.id === "explore-lines") return { ...vis(explore && !heat), filter: ["all", l.filter, own] };
        if (l.id.startsWith("explore-")) return vis(explore);
        return l;
      });
      return style;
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

    // "Alle Fotos": every located photo of the viewer's Immich index, [id, lon, lat, taken]
    async loadAllPhotos() {
      if (!this.photosUrl) return;
      try {
        const res = await fetch(`${this.photosUrl}/all`, { credentials: "same-origin", cache: "no-cache" });
        if (!res.ok) throw new Error(res.statusText);
        this.allPhotos = (await res.json()).photos;
      } catch (e) {
        console.warn("Loading all photos failed", e);
        this.allPhotos = this.allPhotos || [];
      }
      this.rebuild(false); // time range incl. the photos; updates the photo layer, too
    },

    async reloadPhotos() {
      if (this.photos) await this.loadPhotos();
      if (this.allPhotos) await this.loadAllPhotos();
    },

    // tour photos: shown if one of its tours passes the current filter (same logic as the list);
    // all photos: only the time range filters (they need no tour)
    updatePhotos() {
      const source = this.map?.getSource("photos");
      if (!source) return;
      const match = this.photoMatch;
      const all = !match && this.showAllPhotos && this.allPhotos;
      const on = match || all || (this.showPhotos && this.photos);
      for (const id of ["photos-cluster", "photos-point"]) {
        this.map.setLayoutProperty(id, "visibility", on ? "visible" : "none");
      }
      if (!on) {
        this.photoCount = null;
        return;
      }
      const features = [];
      if (match) { // photo search: its hits with a place, linked to their tour
        for (const [id, lon, lat, taken, tours] of match) {
          if (lon == null || lat == null) continue;
          features.push({ type: "Feature", geometry: { type: "Point", coordinates: [lon, lat] },
                          properties: tours.length ? { id, taken, item: tours[0] } : { id, taken } });
        }
      } else if (all) {
        const { from, to } = this.currentFilter();
        for (const [id, lon, lat, taken] of this.allPhotos) {
          if (from != null && (taken < from || taken >= to)) continue;
          features.push({ type: "Feature", geometry: { type: "Point", coordinates: [lon, lat] },
                          properties: { id, taken } });
        }
      } else {
        for (const [id, p] of this.photos) {
          const item = p.items.find((i) => this.visibleIds.has(i));
          if (item === undefined) continue;
          features.push({ type: "Feature", geometry: { type: "Point", coordinates: [p.lon, p.lat] },
                          properties: { id, item } });
        }
      }
      this.photoData = { type: "FeatureCollection", features };
      source.setData(this.photoData);
      this.photoCount = features.length;
    },

    photoPopup(feature) {
      this.popup?.remove();
      const { id, taken } = feature.properties;
      // "Alle Fotos" has no tour per photo: take one it belongs to, if the tour photos are known
      const item = feature.properties.item ?? this.photos?.get(id)?.items.find((i) => this.visibleIds.has(i));
      const it = item != null ? this.items.get(item) : null;
      const box = document.createElement("div");
      box.className = "pf-photo-popup";
      const img = document.createElement("img");
      img.src = `/api/immich/thumb/${Number(id)}`;
      img.alt = "";
      const title = document.createElement("div");
      title.className = "pf-photo-popup-title";
      // a photo without a tour ("Alle Fotos"): its date, and the large preview on click
      title.textContent = it ? it.name || tr("Ohne Titel") : taken ? PHOTO_DATE.format(new Date(taken * 1000)) : "";
      // the photo itself (viewer with that day's photos, Python opens it) and, with a tour,
      // the tour's details
      const view = () => {
        this.popup?.remove();
        this.$emit("photo", { id: Number(id) });
      };
      const row = document.createElement("div");
      row.className = "pf-photo-popup-row";
      const button = (label, handler, icon) => row.append(menuButton(icon, label, "", handler));
      button(it ? tr("Ansehen") : tr("Groß ansehen"), view, "photo");
      if (it) {
        button(tr("Tour öffnen"), () => {
          this.popup?.remove();
          this.$emit("open", { id: item });
        }, "open_in_full");
      }
      img.addEventListener("click", view);
      img.style.cursor = "zoom-in";
      box.append(img, title, row);
      this.popup = new maplibregl.Popup({ closeButton: true, maxWidth: "220px", offset: 14 })
        .setLngLat(feature.geometry.coordinates)
        .setDOMContent(box)
        .addTo(this.map);
      if (it) this.selectItem(item);
    },

    // small popup at the click: open the details, or the tour's group of similar tours
    itemPopup(id, lngLat, under = []) {
      this.popup?.remove();
      const it = this.items.get(id);
      if (!it) return;
      const box = document.createElement("div");
      box.className = "pf-item-popup";
      const title = document.createElement("div");
      title.className = "pf-photo-popup-title";
      title.textContent = it.name || tr("Ohne Titel");
      // two small sections: look at it (Analyse) and what the map shows (Sichtbarkeit)
      const section = (heading) => {
        const head = document.createElement("div");
        head.className = "pf-popup-section";
        head.textContent = heading;
        const row = document.createElement("div");
        row.className = "pf-item-popup-row";
        box.append(head, row);
        return row;
      };
      const button = (row, label, icon, cls, handler) => {
        const b = menuButton(icon, label, cls, () => {
          this.popup?.remove();
          handler();
        });
        row.append(b);
      };
      box.append(title);
      // the tour's group; if the topmost tour has none (a one-off on the same road, a tour
      // not grouped yet), the group most of the tours under the click belong to
      const tours = under.filter((u) => this.items.get(u)?.kind === "track");
      let grp = it.grp, owner = it;
      if (grp == null) {
        const count = new Map();
        for (const u of tours) {
          const g = this.items.get(u).grp;
          if (g != null) count.set(g, (count.get(g) || 0) + 1);
        }
        grp = [...count.entries()].sort((a, b) => b[1] - a[1])[0]?.[0] ?? null;
        if (grp != null) owner = this.items.get(tours.find((u) => this.items.get(u).grp === grp));
      }
      let n = 0;
      if (grp != null) for (const other of this.items.values()) if (other.grp === grp) n++;
      // the clicked tour itself is not in it: say so ("hier" = the tours under the click)
      const own = grp != null && grp === it.grp;
      const analysis = section(tr("Analyse"));
      button(analysis, "Details", "open_in_full", "pf-popup-details", () => this.$emit("open", { id }));
      if (grp != null) {
        button(analysis, own ? tr`Gruppe · ${n} ähnliche` : tr`Gruppe hier · ${n} Touren`, "repeat", "pf-popup-group",
               () => this.$emit("group", { id: grp, item: owner.id }));
      }
      const show = section(tr("Sichtbarkeit"));
      button(show, tr("Nur diese"), "filter_center_focus", "pf-popup-group", () => this.focusOn([id], it.name || tr("Ohne Titel")));
      if (grp != null) {
        button(show, own ? tr("Nur Gruppe") : tr("Nur Gruppe hier"), "filter_center_focus", "pf-popup-group",
               () => this.focusGroup(grp, tr`Gruppe von „${owner.name || tr("Ohne Titel")}“`));
      }
      if (tours.length > 1) {
        button(show, tr`Alle hier · ${tours.length}`, "filter_center_focus", "pf-popup-group",
               () => this.focusOn(tours, tr`${tours.length} Touren an dieser Stelle`));
      }
      this.popup = new maplibregl.Popup({ closeButton: false, maxWidth: "260px", offset: 10 })
        .setLngLat(lngLat)
        .setDOMContent(box)
        .addTo(this.map);
    },

    pointPopup(lngLat) {
      this.popup?.remove();
      const lat = Math.round(lngLat.lat * 1e6) / 1e6, lon = Math.round(lngLat.lng * 1e6) / 1e6;
      const box = document.createElement("div");
      box.className = "pf-item-popup";
      const where = document.createElement("div");
      where.className = "pf-popup-coords";
      where.textContent = `${lat.toFixed(5)}, ${lon.toFixed(5)}`.replace(/\./g, ",").replace(/, (?=\d)/, " · ");
      const save = menuButton("add_location", tr("Hier einen POI speichern"), "pf-save-point", () => {
        this.popup?.remove();
        this.$emit("save-place", { name: "", detail: "", lat, lon, kind: "" });
      });
      const circle = menuButton("radar", tr("Umkreis auswerten"), "pf-circle-point", () => {
        this.popup?.remove();
        this.startCircle([lngLat.lng, lngLat.lat]);
      });
      const row = document.createElement("div");
      row.className = "pf-item-popup-row";
      row.append(save, circle);
      box.append(where, row);
      if (this.planning) {
        // route planner (docs/ROUTING.md §6.1): a new page, the planner has its own workspace
        const plan = document.createElement("div");
        plan.className = "pf-item-popup-row";
        const at = `${lngLat.lng.toFixed(6)},${lngLat.lat.toFixed(6)}`;
        for (const [label, query, cls] of [[tr("Route von hier"), "start", "pf-plan-from"], [tr("Route hierher"), "end", "pf-plan-to"]]) {
          plan.append(menuButton(query === "start" ? "flag" : "sports_score", label, cls,
            () => { this.handOver(); setTimeout(() => { window.location.href = `/plan?${query}=${at}`; }, 50); }));
        }
        box.append(plan);
      }
      this.popup = new maplibregl.Popup({ closeButton: true, maxWidth: "260px", offset: 6 })
        .setLngLat(lngLat).setDOMContent(box).addTo(this.map);
    },

    // POI names below the icons. Their own source and layer, created only when switched on:
    // text needs the basemap's fonts, and a font that fails to load must never take the
    // tours and POIs of the "items" source down with it.
    applyPoiNames() {
      const on = !!this.prefs.poiNames;
      if (!this.map) return;
      if (on && !this.map.getLayer("pois-label")) {
        const font = this.map.getStyle().layers.find((l) => l.type === "symbol" && l.layout?.["text-font"])?.layout["text-font"];
        if (!this.map.getStyle().glyphs || !font) return;
        this.map.addLayer({
          id: "pois-label", type: "symbol", source: "poi-names", minzoom: 11,
          layout: {
            "text-field": ["get", "name"], "text-font": font, "text-size": 11,
            "text-anchor": "top", "text-offset": [0, 0.9], "text-max-width": 9, "text-optional": true,
          },
          paint: darkBasemap(this.mapConfig)
            ? { "text-color": "#ECE6DA", "text-halo-color": "rgba(22,21,18,0.9)", "text-halo-width": 1.4 }
            : { "text-color": "#1f2937", "text-halo-color": "rgba(255,255,255,0.9)", "text-halo-width": 1.4 },
        });
      }
      if (this.map.getLayer("pois-label")) this.map.setLayoutProperty("pois-label", "visibility", on ? "visible" : "none");
      this.updatePoiNames();
    },

    updatePoiNames() {
      if (!this.prefs.poiNames || !this.map?.getSource("poi-names")) return;
      const features = [];
      const spots = new Set(); // one name per spot, like the icons
      for (const it of this.items.values()) {
        if (it.kind !== "poi" || this.isOff(it) || it.dup || !this.visibleIds.has(it.id) || !it.name) continue;
        const spot = `${it.lon},${it.lat}`;
        if (spots.has(spot)) continue;
        spots.add(spot);
        features.push({ type: "Feature", geometry: { type: "Point", coordinates: [it.lon, it.lat] },
                        properties: { id: it.id, name: it.name } });
      }
      this.map.getSource("poi-names").setData({ type: "FeatureCollection", features });
    },

    // only after resting on a group for a moment: moving the mouse across the list must not
    // make the map redraw for every group passed on the way
    hoverGroup(groupId) {
      clearTimeout(this.hoverTimer);
      if (groupId == null) {
        this.highlightGroup(null);
        return;
      }
      this.hoverTimer = setTimeout(() => this.highlightGroup(groupId), 200);
    },

    // a group hovered in the sidebar: its tours stand out (client-side, no server round trip)
    highlightGroup(groupId) {
      if (!this.map?.getLayer("tracks-group")) return;
      const ids = groupId == null ? [] : [...this.items.values()].filter((it) => it.grp === groupId).map((it) => it.id);
      this.map.setFilter("tracks-group", ["in", ["get", "id"], ["literal", ids]]);
      this.map.setFilter("tracks-group-casing", ["in", ["get", "id"], ["literal", ids]]);
    },

    fitGroup(groupId) {
      let minX = 180, minY = 90, maxX = -180, maxY = -90;
      for (const it of this.items.values()) {
        const b = it.grp === groupId ? this.bboxes.get(it.id) : null;
        if (!b) continue;
        minX = Math.min(minX, b[0]); minY = Math.min(minY, b[1]);
        maxX = Math.max(maxX, b[2]); maxY = Math.max(maxY, b[3]);
      }
      if (minX > maxX) return;
      this.map.fitBounds([[minX, minY], [maxX, maxY]], { padding: this.fitPadding(), maxZoom: 15 });
      this.highlightGroup(groupId);
      setTimeout(() => this.highlightGroup(null), 2500);
    },

    // a folder or group selected in the sidebar: fit the map to where most of it is - the
    // middle 90 % of its items (by their centres), so one far-away tour does not zoom out
    fitItems(ids, extra = []) {
      const boxes = [...ids.map((id) => this.bboxes.get(id)).filter(Boolean), ...extra];
      if (!boxes.length) return;
      const centres = boxes.map((b) => [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2]);
      const range = (k) => {
        const v = centres.map((c) => c[k]).sort((a, b) => a - b);
        const cut = boxes.length >= 10 ? Math.floor(v.length * 0.05) : 0;
        return [v[cut], v[v.length - 1 - cut]];
      };
      const [lo0, hi0] = range(0), [lo1, hi1] = range(1);
      let minX = 180, minY = 90, maxX = -180, maxY = -90;
      boxes.forEach((b, i) => {
        const [cx, cy] = centres[i];
        if (cx < lo0 || cx > hi0 || cy < lo1 || cy > hi1) return;
        minX = Math.min(minX, b[0]); minY = Math.min(minY, b[1]);
        maxX = Math.max(maxX, b[2]); maxY = Math.max(maxY, b[3]);
      });
      if (minX > maxX) return;
      this.map.fitBounds([[minX, minY], [maxX, maxY]], { padding: this.fitPadding(), maxZoom: 15 });
    },

    glyph(symbol) {
      return (symbol && this.symbols[symbol]) || "place";
    },

    // serializable filter for smart folders (absolute dates, so it stays stable)
    filterState() {
      const f = this.currentFilter();
      return {
        text: f.text || "", types: f.types, from: f.from, to: f.to,
        distMin: f.distMin, distMax: f.distMax, durMin: f.durMin, durMax: f.durMax,
        ascMin: f.ascMin, ascMax: f.ascMax, spdMin: f.spdMin, spdMax: f.spdMax, pois: this.showPois,
        rec: f.rec, wx: f.wx, tempMin: f.tempMin, tempMax: f.tempMax, gear: f.gear,
        clockFrom: f.clockFrom, clockTo: f.clockTo, sunFrom: f.sunFrom, sunTo: f.sunTo,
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
      this.showRecorded = f.rec == null || f.rec === "recorded";
      this.showPlanned = f.rec == null || f.rec === "planned";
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
      this.fitView();
      for (const k of ["dist", "dur", "asc", "spd"]) {
        const lo = f[`${k}Min`] ?? 0, hi = f[`${k}Max`] ?? null;
        this.want[k] = { min: lo, max: hi };
        this.setRange(k, { min: Math.min(lo, this[`${k}Max`]), max: hi == null ? this[`${k}Max`] : Math.min(hi, this[`${k}Max`]) });
      }
      this.activeWx = f.wx ? this.presentWx.map((w) => w.key).filter((k) => f.wx.includes(k))
        : this.presentWx.map((w) => w.key);
      this.gearMode = f.gear ? "some" : "all";
      this.activeGear = f.gear ? this.presentGear.map((g) => g.id).filter((k) => f.gear.includes(k)) : [];
      this.tempRange = {
        min: Math.max(this.tempLo, f.tempMin ?? this.tempLo), max: Math.min(this.tempHi, f.tempMax ?? this.tempHi),
      };
      if (f.clockFrom != null || f.clockTo != null) this.setClock(f.clockFrom ?? 0, f.clockTo ?? 1440);
      else { this.clockSpan = 1440; this.clockRange = { min: 0, max: 1440 }; }
      if (f.sunFrom != null && f.sunTo != null) this.setSun(f.sunFrom, f.sunTo);
      else { this.sunSpan = 1; this.sunRange = { min: 0, max: 100 }; }
      // groups with a filter set: open, so it is visible what the smart folder does
      this.$nextTick(() => {
        const on = this.filterGroups.filter((g) => g.active).map((g) => g.key);
        this.openGroups = [...new Set([...this.openGroups, ...on])];
      });
      this.panelOpen = true;
      this.scheduleFilter();
    },

    typeInfo(key) {
      return typeInfo(this.types, key);
    },

    rebuild(fitAll) {
      const features = [];
      const months = new Map();
      const presentTypes = new Set();
      let pois = 0, hidden = 0, planned = 0, tracks = 0;
      let tempLo = Infinity, tempHi = -Infinity;
      const presentWx = new Set();
      const presentGear = new Set();
      const poiSpots = new Set();
      this.bboxes.clear();
      this.entries.clear();
      this.coords.clear();
      this.heatSamples.clear();
      this.exploreTiles.clear();
      let totalM = 0;
      const perSource = { library: 0, garmin: 0, plans: 0 };
      for (const it of this.items.values()) {
        if (it.dup) continue; // Garmin activity with a library twin: the library copy is shown
        if (!it.hidden) perSource[this.sourceOf(it)]++;
        if (this.isOff(it)) {
          hidden++;
          continue; // hidden stays in the tree (greyed), but not on the map or in the list
        }
        const search = (it.name || "").toLowerCase();
        this.entries.set(it.id, this.listEntry(it));
        if (it.kind === "poi") {
          pois++;
          this.bboxes.set(it.id, [it.lon, it.lat, it.lon, it.lat]);
          // POIs on exactly the same spot (e.g. the same point in two files): drawn once
          const spot = `${it.lon},${it.lat}`;
          if (poiSpots.has(spot)) continue;
          poiSpots.add(spot);
          features.push({
            type: "Feature", id: it.id,
            geometry: { type: "Point", coordinates: [it.lon, it.lat] },
            properties: { id: it.id, kind: "poi", icon: this.glyph(it.icon), color: it.color || ACCENT, search },
          });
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
        tracks++;
        if (it.plan) planned++;
        features.push({
          type: "Feature", id: it.id,
          geometry: { type: "LineString", coordinates: coords },
          properties: {
            id: it.id, kind: "track", type: t.key, pattern: it.pattern || "solid",
            color: it.color || (this.prefs.vary !== false ? tourShade(t.color, it.id) : t.color),
            plan: !!it.plan, start: it.start ?? -1, dist: (it.dist ?? 0) / 1000, dur: (it.dur ?? -3600) / 3600, asc: it.asc ?? -1, search,
            spd: tempoOf(it) ?? -1,
            wx: it.wx?.[0] ?? "", temp: it.wx?.[1] ?? -999,
            gear: it.gear ? `|${it.gear.join("|")}|` : "", // a string: arrays do not survive tiling
            ...this.timeProps(it),
          },
        });
        if (it.start != null) {
          const m = monthIndex(it.start);
          months.set(m, (months.get(m) || 0) + 1);
        }
        for (const g of it.gear || []) presentGear.add(g);
        if (it.wx) {
          presentWx.add(it.wx[0]);
          if (it.wx[1] != null) { tempLo = Math.min(tempLo, it.wx[1]); tempHi = Math.max(tempHi, it.wx[1]); }
        }
      }
      // POI images up front: one requested only via "styleimagemissing" is left out of the
      // first placement at icon zoom (invisible and not clickable until the next zoom step)
      for (const f of features) {
        if (f.properties.kind === "poi") this.addPoiImage(`poi-${f.properties.icon}-${f.properties.color}`);
      }
      this.map.getSource("items").setData({ type: "FeatureCollection", features });
      this.heatSpacing = Math.max(HEAT_MIN_SPACING_M, totalM / HEAT_MAX_POINTS);

      // filter domains; keep the user's current selection where it still fits
      const monthKeys = [...months.keys()];
      // "Alle Fotos": the time range also spans the photos - the slider stays when every tour
      // is hidden, and photos from before or after all tours can be chosen
      if (this.showAllPhotos && this.allPhotos?.length) {
        monthKeys.push(monthIndex(this.allPhotos[0][3]), monthIndex(this.allPhotos[this.allPhotos.length - 1][3]));
      }
      const first = monthKeys.length ? Math.min(...monthKeys) : 0;
      const last = monthKeys.length ? Math.max(...monthKeys) : 0;
      const oldMonths = this.months, oldRange = this.dateRange;
      const wasFullDate = !oldMonths.length || (oldRange.min === 0 && oldRange.max === oldMonths.length - 1);
      this.months = monthKeys.length ? Array.from({ length: last - first + 1 }, (_, i) => first + i) : [];
      const maxCount = Math.max(1, ...months.values());
      const photoMonths = new Map();
      if (this.showAllPhotos && this.allPhotos?.length) {
        for (const p of this.allPhotos) {
          const m = monthIndex(p[3]);
          photoMonths.set(m, (photoMonths.get(m) || 0) + 1);
        }
      }
      // square root: a few holiday months with thousands of photos would flatten the rest
      const maxPhotos = Math.sqrt(Math.max(1, ...photoMonths.values()));
      this.photoBars = photoMonths.size > 0;
      this.histogram = this.months.map((m) => ({
        h: months.has(m) ? 2 + (28 * months.get(m)) / maxCount : 0,
        p: photoMonths.has(m) ? 2 + (28 * Math.sqrt(photoMonths.get(m))) / maxPhotos : 0,
      }));
      if (wasFullDate) this.dateRange = { min: 0, max: Math.max(0, this.months.length - 1) };
      else {
        const lo = Math.max(0, this.months.indexOf(oldMonths[oldRange.min]));
        const hi = this.months.indexOf(oldMonths[oldRange.max]);
        this.dateRange = { min: lo, max: hi < 0 ? this.months.length - 1 : hi };
      }
      this.fitView();

      // equipment: as the weather - new pieces start switched on
      this.presentGear = (this.store.gear || []).filter((g) => presentGear.has(g.id));
      this.sourceCounts = perSource;
      this.activeGear = this.activeGear.filter((k) => presentGear.has(k));
      // weather: new categories start switched on; the temperature range follows the data
      const oldWx = new Set(this.presentWx.map((w) => w.key));
      this.presentWx = WEATHER.filter((w) => presentWx.has(w.key));
      this.activeWx = [...this.activeWx.filter((k) => presentWx.has(k)),
                       ...this.presentWx.map((w) => w.key).filter((k) => !oldWx.has(k))];
      if (tempLo <= tempHi) {
        const lo = Math.floor(tempLo), hi = Math.ceil(tempHi);
        const full = this.tempRange.min <= this.tempLo && this.tempRange.max >= this.tempHi;
        this.tempLo = lo;
        this.tempHi = Math.max(hi, lo + 1);
        this.tempRange = full ? { min: this.tempLo, max: this.tempHi }
          : { min: Math.max(lo, this.tempRange.min), max: Math.min(this.tempHi, this.tempRange.max) };
      }

      const oldPresent = new Set(this.presentTypes.map((t) => t.key));
      // chart order: the same fixed order as in the dashboard legend (colour follows the type)
      this.presentTypes = this.types.filter((t) => presentTypes.has(t.key)).sort((a, b) => (a.ord ?? 99) - (b.ord ?? 99));
      const newlyPresent = this.presentTypes.map((t) => t.key).filter((k) => !oldPresent.has(k));
      this.activeTypes = [...this.activeTypes.filter((k) => presentTypes.has(k)), ...newlyPresent];
      // every item the list can show - not the map features: POIs on the same spot are drawn
      // once, but each is its own item (and counts in "… von … sichtbar")
      this.total = this.entries.size;
      this.hasItems = this.items.size > 0;
      this.hiddenCount = hidden;
      this.poiCount = pois;
      this.planCount = planned;
      this.trackCount = tracks;
      this.applyFilter();
      if (fitAll && this.bboxes.size) this.fitAll();
      if (this.selectedId && !this.items.has(this.selectedId)) this.selectItem(null);
    },

    // ------------------------------------------------------------ filter

    // The top of the length, duration, ascent and tempo sliders follows the other filters: the
    // largest value among the tours they let through (only running -> no 300 km). A range the
    // user narrowed is kept (``want``) and only clamped while it does not fit. -> true if a
    // slider changed (its watcher filters again).
    updateBounds(f) {
      const keys = { dist: ["distMin", "distMax"], dur: ["durMin", "durMax"], asc: ["ascMin", "ascMax"], spd: ["spdMin", "spdMax"] };
      const without = {};
      for (const [k, [a, b]] of Object.entries(keys)) without[k] = { ...f, [a]: null, [b]: null };
      const top = { dist: 0, dur: 0, asc: 0, spd: 0 };
      for (const it of this.items.values()) {
        if (it.kind !== "track" || it.dup || !it.geom || this.isOff(it)) continue;
        const v = { dist: (it.dist ?? 0) / 1000, dur: (it.dur ?? 0) / 3600, asc: it.asc ?? 0, spd: tempoOf(it) ?? 0 };
        for (const k in top) if (v[k] > top[k] && this.matches(it, without[k])) top[k] = v[k];
      }
      const max = { dist: niceTop(top.dist), dur: Math.max(1, Math.ceil(top.dur)), asc: niceTop(top.asc),
                    spd: Math.max(5, Math.ceil(top.spd / 5) * 5) };
      let changed = false;
      for (const k in max) {
        const want = this.want[k] || { min: 0, max: null };
        const next = { min: Math.min(want.min, max[k]), max: want.max == null ? max[k] : Math.min(want.max, max[k]) };
        if (this[`${k}Max`] !== max[k]) this[`${k}Max`] = max[k];
        const cur = this[`${k}Range`];
        if (cur.min !== next.min || cur.max !== next.max) {
          this.setRange(k, next);
          changed = true;
        }
      }
      this.distStep = this.distMax > 100 ? 5 : 1;
      this.ascStep = this.ascMax > 2000 ? 100 : this.ascMax > 500 ? 50 : 10;
      return changed;
    },

    // a slider set by code, not by the user: its watcher must not take it as the user's choice
    setRange(k, r) {
      this.assigned[k] = r;
      this[`${k}Range`] = r;
    },

    noteWant(k, r) {
      const a = this.assigned[k];
      if (a && a.min === r.min && a.max === r.max) return;
      this.assigned[k] = null;
      this.want[k] = { min: r.min, max: r.max >= this[`${k}Max`] ? null : r.max };
    },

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
        ascMin: this.ascRange.min > 0 ? this.ascRange.min : null,
        ascMax: this.ascRange.max < this.ascMax ? this.ascRange.max : null,
        spdMin: this.spdRange.min > 0 ? this.spdRange.min : null,
        spdMax: this.spdRange.max < this.spdMax ? this.spdRange.max : null,
        wx: this.activeWx.length === this.presentWx.length ? null : this.activeWx,
        gear: this.gearMode === "some" ? this.activeGear : null,
        tempMin: this.tempRange.min > this.tempLo ? this.tempRange.min : null,
        tempMax: this.tempRange.max < this.tempHi ? this.tempRange.max : null,
        clockFrom: this.clockWindow?.from ?? null,
        clockTo: this.clockWindow?.to ?? null,
        sunFrom: this.sunWindow?.from ?? null,
        sunTo: this.sunWindow?.to ?? null,
        timeMode: this.clockWindow || this.sunWindow ? this.timeMode : null,
        // recorded activities / planned routes: null = both
        rec: this.showRecorded && this.showPlanned ? null
          : this.showRecorded ? "recorded" : this.showPlanned ? "planned" : "none",
      };
    },

    applyFilter() {
      if (!this.map?.getLayer("tracks-solid")) return;
      if (this.updateBounds(this.currentFilter())) return; // a slider followed: filtered again next frame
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
      // without an ascent (no elevation data) a tour does not pass an ascent filter
      if (f.ascMin != null || f.ascMax != null) track.push([">=", ["get", "asc"], 0]);
      if (f.ascMin != null) track.push([">=", ["get", "asc"], f.ascMin]);
      if (f.ascMax != null) track.push(["<=", ["get", "asc"], f.ascMax]);
      if (f.spdMin != null || f.spdMax != null) track.push([">=", ["get", "spd"], 0]); // no tempo: out
      if (f.spdMin != null) track.push([">=", ["get", "spd"], f.spdMin]);
      if (f.spdMax != null) track.push(["<=", ["get", "spd"], f.spdMax]);
      // weather: tours without it drop out once it filters (same as matchesFilter)
      if (f.wx) track.push(["in", ["get", "wx"], ["literal", f.wx]]);
      // equipment: "|a|b|" contains "|a|" (the same as matchesFilter)
      if (f.gear) track.push(["any", ...f.gear.map((g) => ["in", `|${g}|`, ["get", "gear"]])]);
      if (f.tempMin != null || f.tempMax != null) track.push([">", ["get", "temp"], -900]);
      if (f.tempMin != null) track.push([">=", ["get", "temp"], f.tempMin]);
      if (f.tempMax != null) track.push(["<=", ["get", "temp"], f.tempMax]);
      // time of day / sun: as timeSpans + matchesFilter (-1 = no time / no place)
      if (f.clockFrom != null || f.clockTo != null) {
        track.push([">=", ["get", "clk0"], 0], windowExpr(["get", "clk0"], ["-", ["get", "clk1"], ["get", "clk0"]],
          f.clockFrom ?? 0, f.clockTo ?? 1440, 1440, f.timeMode));
      }
      if (f.sunFrom != null) {
        track.push([">=", ["get", "sun0"], 0], windowExpr(["get", "sun0"], ["get", "sunl"], f.sunFrom, f.sunTo, 1, f.timeMode));
      }
      if (f.rec != null) track.push(["==", ["get", "plan"], f.rec === "planned" ? true : f.rec === "recorded" ? false : null]);
      let poi = ["all", ["==", ["get", "kind"], "poi"], this.showPois];
      if (f.text) poi.push(["in", f.text, ["get", "search"]]);
      let trackFilter = ["all", ["==", ["get", "kind"], "track"], track];
      const inCircle = this.circle ? this.circleIds() : null;
      if (inCircle) {
        const only = ["in", ["get", "id"], ["literal", [...inCircle]]];
        trackFilter = ["all", trackFilter, only];
        poi = ["all", poi, only];
      }
      if (this.focus) { // only these, whatever the filters say
        const only = ["in", ["get", "id"], ["literal", this.focus.ids]];
        trackFilter = ["all", ["==", ["get", "kind"], "track"], only];
        poi = ["all", ["==", ["get", "kind"], "poi"], only];
      }
      const hideAll = this.planMode && !this.toursOn;
      if (hideAll) trackFilter = poi = ["==", ["get", "id"], -1];
      for (const id of ["tracks-casing", "tracks-hover", "tracks-hit"]) this.map.setFilter(id, trackFilter);
      this.map.setFilter("tracks-planned", ["all", trackFilter, ["==", ["get", "plan"], true]]);
      for (const p of PATTERNS) {
        this.map.setFilter(`tracks-${p}`, ["all", trackFilter, ["==", ["get", "pattern"], p]]);
      }
      for (const id of ["pois-dot", "pois-icon"]) this.map.setFilter(id, poi);

      // same predicate for the list (the map evaluates its expression on the GPU side)
      const list = [];
      for (const it of this.items.values()) {
        const ok = this.focusSet ? this.focusSet.has(it.id)
          : this.matches(it, f) && (!inCircle || inCircle.has(it.id));
        if (!hideAll && !this.isOff(it) && !it.dup && ok) list.push(this.entries.get(it.id));
      }
      list.sort((a, b) => (b.start ?? -Infinity) - (a.start ?? -Infinity));
      // tours first (they matter most), POIs below - each under its own heading
      const tours = list.filter((e) => this.items.get(e.id)?.kind !== "poi");
      const pois = list.filter((e) => this.items.get(e.id)?.kind === "poi")
        .sort((a, b) => (a.name || "").localeCompare(b.name || "", "de"));
      const rows = [];
      if (tours.length) rows.push({ header: true, key: "h-tours", icon: "route", label: tr`Touren · ${tours.length}` });
      rows.push(...tours);
      if (pois.length) rows.push({ header: true, key: "h-pois", icon: "place", label: `POIs · ${pois.length}` });
      rows.push(...pois);
      this.listRows = Object.freeze(rows);
      this.filteredList = Object.freeze([...tours, ...pois]);
      this.filteredCount = list.length;
      this.visibleIds = new Set(list.map((e) => e.id));
      if (inCircle) this.updateCircleInfo(tours, inCircle.size);
      this.updatePoiNames();
      if (this.months.length) saveLastFilter(this.cacheKey, this.filterState());
      this.updatePhotos(); // also when both photo modes are off: then it hides the layer
      this.map.setFilter("heat-lines", trackFilter);
      this.map.setFilter("explore-lines", trackFilter);
      if (this.prefs.heat) this.applyHeat();
      if (this.prefs.explore) this.applyExplore();
    },

    // the filtered tours in the current map view (newest first, at most VR_MAX) -> /vr
    openVr() {
      const v = this.map.getBounds();
      const ids = [];
      for (const e of this.filteredList) {
        if (this.items.get(e.id)?.kind !== "track") continue;
        const b = this.bboxes.get(e.id);
        if (b && (b[2] < v.getWest() || b[0] > v.getEast() || b[3] < v.getSouth() || b[1] > v.getNorth())) continue;
        ids.push(e.id);
        if (ids.length >= VR_MAX) break;
      }
      if (!ids.length) {
        this.$q.notify({ message: tr("Im Kartenausschnitt ist keine gefilterte Tour."), type: "warning" });
        return;
      }
      window.open(`/vr?ids=${ids.join(",")}`, "_blank");
    },

    matches(it, f) {
      return matchesFilter(it, { ...f, pois: this.showPois }, this.typeInfo(it.type).key);
    },

    listEntry(it) {
      const owner = it.owner ? tr` · von ${it.owner}` : "";
      if (it.kind === "poi") {
        return { id: it.id, name: it.name, start: null, icon: this.glyph(it.icon), color: it.color || ACCENT,
                 caption: `POI${owner}` };
      }
      const t = this.typeInfo(it.type);
      const parts = [it.plan ? tr("Geplant") : formatDate(it.start), `${((it.dist ?? 0) / 1000).toFixed(1)} km`];
      if (it.dur != null) parts.push(formatDuration(it.dur));
      if (it.asc) parts.push(tr`${it.asc} hm`);
      if (it.wx) parts.push(weatherText(it.wx));
      return { id: it.id, name: it.name, start: it.start, icon: t.icon, color: it.color || t.color,
               caption: parts.join(" · ") + owner };
    },

    resetFilters() {
      this.text = "";
      this.activeTypes = this.presentTypes.map((t) => t.key);
      this.showPois = true;
      this.showRecorded = true;
      this.showPlanned = true;
      this.dateRange = { min: 0, max: Math.max(0, this.months.length - 1) };
      this.fitView();
      for (const k of ["dist", "dur", "asc", "spd"]) {
        this.want[k] = null;
        this.setRange(k, { min: 0, max: this[`${k}Max`] });
      }
      this.activeWx = this.presentWx.map((w) => w.key);
      this.gearMode = "all";
      this.activeGear = [];
      this.tempRange = { min: this.tempLo, max: this.tempHi };
      this.clockSpan = 1440;
      this.clockRange = { min: 0, max: 1440 };
      this.sunSpan = 1;
      this.sunRange = { min: 0, max: 100 };
    },

    // one group of the filter card back to "alle"
    resetGroup(key) {
      if (key === "size" || key === "effort") {
        for (const k of key === "size" ? ["dist", "dur"] : ["asc", "spd"]) {
          this.want[k] = null;
          this.setRange(k, { min: 0, max: this[`${k}Max`] });
        }
      } else if (key === "time") {
        this.clockSpan = 1440;
        this.clockRange = { min: 0, max: 1440 };
        this.sunSpan = 1;
        this.sunRange = { min: 0, max: 100 };
      } else if (key === "weather") {
        this.activeWx = this.presentWx.map((w) => w.key);
        this.tempRange = { min: this.tempLo, max: this.tempHi };
      } else if (key === "gear") {
        this.gearMode = "all";
        this.activeGear = [];
      }
    },

    toggleGroup(key) {
      this.openGroups = this.openGroups.includes(key) ? this.openGroups.filter((k) => k !== key) : [...this.openGroups, key];
      this.persistView();
    },

    // feature properties of the clock and sun filters (-1: no time / no place)
    timeProps(it) {
      const { clock, sun } = timeSpans(it);
      return { clk0: clock ? clock[0] : -1, clk1: clock ? clock[1] : -1, sun0: sun ? sun[0] : -1, sunl: sun ? sun[1] : -1 };
    },

    clockText(m) {
      return clockText(m);
    },

    // a sun window, centred on the strip: from in [0, 1), to <= from + 1
    setSun(from, to) {
      this.sunSpan = 1; // presets / smart folders: the whole day, not zoomed
      const w = Math.min(1, Math.max(0, to - from)); // 0: one moment (e.g. sunset)
      this.sunOffset = Math.round((((from + w / 2 - 0.5) % 1) + 1) % 1 * 100) / 100;
      this.sunRange = { min: Math.round(50 - w * 50), max: Math.round(50 + w * 50) };
    },

    // a clock window (minutes, to may pass midnight): on the strip as it is if it fits, else centred
    setClock(from, to) {
      this.clockSpan = 1440;
      const w = Math.min(1440, Math.max(15, to - from));
      if (to <= 1440) {
        this.clockOffset = 0;
        this.clockRange = { min: from, max: from + w };
        return;
      }
      const min = 720 - Math.round(w / 30) * 15;
      this.setClockOffset(from - min);
      this.clockRange = { min, max: Math.min(1440, min + w) };
    },

    setClockOffset(m) {
      const step = this.clockStep;
      this.clockOffset = (((Math.round(m / step) * step) % 1440) + 1440) % 1440;
    },

    // arrow keys: an hour on the whole day, less when zoomed in
    panClock(dir) {
      this.setClockOffset(this.clockOffset + dir * Math.max(this.clockStep, Math.round(this.clockSpan / 24 / 5) * 5));
    },

    panSun(delta) {
      this.sunOffset = Math.round(((((this.sunOffset + delta) % 1) + 1) % 1) * 1000) / 1000 % 1;
    },

    // On release: a short window zooms the clock strip in, one dragged near the edges widens it
    // (see ZOOM_BELOW). The window itself stays where it is; only the strip around it changes.
    fitClock() {
      const r = this.clockRange, sel = r.max - r.min, from = this.clockOffset + r.min, cur = this.clockSpan;
      if (sel >= cur * ZOOM_BELOW && (sel <= cur * ZOOM_ABOVE || cur >= 1440)) return;
      const span = Math.min(1440, Math.max(MIN_CLOCK_SPAN, Math.ceil(sel / FIT_SHARE / 30) * 30));
      if (span !== cur) this.placeClock(from, sel, span);
    },

    zoomOutClock() {
      const r = this.clockRange;
      this.placeClock(this.clockOffset + r.min, r.max - r.min, 1440);
    },

    // show span minutes of the clock with the window [from, from + sel] in the middle
    placeClock(from, sel, span) {
      this.clockSpan = span;
      const step = this.clockStep;
      const snap = (v) => Math.round(v / step) * step;
      const start = snap(from), len = Math.max(0, snap(sel));
      // the whole day again: 0-24 h unless the window passes midnight (then as it was turned)
      const base = ((start % 1440) + 1440) % 1440;
      const off = span < 1440 ? snap(start - (span - len) / 2)
        : base + len <= 1440 ? start - base : this.clockOffset;
      const min = Math.max(0, start - off);
      this.setClockOffset(off);
      this.clockRange = { min, max: Math.min(span, min + len) };
    },

    // the same for the sun strip, never closer than MIN_SUN_SPAN
    fitSun() {
      const r = this.sunRange, cur = this.sunSpan;
      const sel = ((r.max - r.min) / 100) * cur, from = this.sunOffset + (r.min / 100) * cur;
      if (sel >= cur * ZOOM_BELOW && (sel <= cur * ZOOM_ABOVE || cur >= 1)) return;
      const span = Math.min(1, Math.max(MIN_SUN_SPAN, Math.ceil((sel / FIT_SHARE) * 20) / 20));
      if (span !== cur) this.placeSun(from, sel, span);
    },

    zoomOutSun() {
      const r = this.sunRange;
      this.placeSun(this.sunOffset + (r.min / 100) * this.sunSpan, ((r.max - r.min) / 100) * this.sunSpan, 1);
    },

    placeSun(from, sel, span) {
      const base = from - Math.floor(from + 1e-9);
      const off = span < 1 ? from - (span - sel) / 2 : base + sel <= 1 + 1e-9 ? 0 : this.sunOffset;
      this.sunSpan = span;
      this.panSun(off - this.sunOffset);
      // in % of the new span, measured from the (rounded) offset
      let d = from - this.sunOffset;
      d = d - Math.floor(d + 1e-9); // the window's start on the strip (wraps)
      const min = Math.max(0, Math.round((d / span) * 100));
      this.sunRange = { min, max: Math.min(100, min + Math.round((sel / span) * 100)) };
    },

    // drag a strip (clock or sun) sideways: the handles stay, the day moves underneath (wraps)
    stripPan(e, kind) {
      if (e.button > 0) return;
      const el = e.currentTarget, x0 = e.clientX, width = el.clientWidth || 1;
      // offsets in days; one strip width = the span shown
      const o0 = kind === "sun" ? this.sunOffset : this.clockOffset / 1440;
      const span = kind === "sun" ? this.sunSpan : this.clockSpan / 1440;
      el.setPointerCapture?.(e.pointerId);
      el.classList.add("pf-strip--drag");
      const move = (ev) => {
        const o = o0 - ((ev.clientX - x0) / width) * span;
        if (kind === "sun") this.panSun(o - this.sunOffset);
        else this.setClockOffset(o * 1440);
      };
      const up = () => {
        el.classList.remove("pf-strip--drag");
        el.removeEventListener("pointermove", move);
        el.removeEventListener("pointerup", up);
        el.removeEventListener("pointercancel", up);
      };
      el.addEventListener("pointermove", move);
      el.addEventListener("pointerup", up);
      el.addEventListener("pointercancel", up);
    },

    // Zoom the time axis so the selection takes ~3/4 of the slider (1/8 grey margin each side).
    // Dragging a handle into a margin and letting go widens the view again on that side.
    fitView() {
      const n = this.months.length;
      if (!n) {
        this.view = { min: 0, max: 0 };
        return;
      }
      const { min, max } = this.dateRange;
      const sel = max - min + 1;
      if (sel >= n * 0.75) {
        this.view = { min: 0, max: n - 1 };
        return;
      }
      const width = Math.min(n, Math.max(MIN_VIEW_MONTHS, Math.ceil(sel / 0.75)));
      let lo = min - Math.floor((width - sel) / 2);
      let hi = lo + width - 1;
      if (lo < 0) { hi -= lo; lo = 0; }
      if (hi > n - 1) { lo -= hi - (n - 1); hi = n - 1; }
      this.view = { min: Math.max(0, lo), max: hi };
    },

    zoomOutDates() {
      this.view = { min: 0, max: Math.max(0, this.months.length - 1) };
    },

    toggleWx(key) {
      this.activeWx = pickChip(this.activeWx, this.presentWx.map((w) => w.key), key);
    },
    toggleGear(id) {
      this.activeGear = this.activeGear.includes(id) ? this.activeGear.filter((k) => k !== id) : [...this.activeGear, id];
    },
    // "gefiltert" opens the list with nothing picked yet; "Alle" drops the filter
    setGearMode(mode) {
      this.gearMode = mode;
      this.activeGear = [];
      if (mode === "some") this.gearDialog = true;
    },
    // closed with nothing picked: back to all (an empty pick would hide every tour)
    gearDialogClosed() {
      if (this.gearMode === "some" && !this.activeGear.length) this.gearMode = "all";
    },

    // every type on, or (all on) every type off - recorded/planned stay as they are
    toggleAllTypes() {
      this.activeTypes = this.activeTypes.length === this.presentTypes.length ? []
        : this.presentTypes.map((t) => t.key);
    },

    toggleType(key) {
      this.activeTypes = pickChip(this.activeTypes, this.presentTypes.map((t) => t.key), key);
    },

    // ------------------------------------------------------------ map

    addLayers() {
      this.map.addSource("items", { type: "geojson", data: { type: "FeatureCollection", features: [] }, promoteId: "id" });
      // "zoom" may only appear at the top of an interpolate, so each width is its own ramp
      const width = (extra = 0) => ["interpolate", ["linear"], ["zoom"], 5, 2 + extra, 10, 3 + extra, 14, 4.2 + extra];
      // planned routes are wider, with a white core (hollow) - recorded tours stay solid
      // on a dark basemap: a dark casing, light outlines for the selection and group
      const dark = darkBasemap(this.mapConfig);
      const outline = dark ? "#ECE6DA" : "#1f2937";
      const lineWidth = (extra = 0) => ["interpolate", ["linear"], ["zoom"],
        5, ["case", ["get", "plan"], 3 + extra, 2 + extra],
        10, ["case", ["get", "plan"], 4.4 + extra, 3 + extra],
        14, ["case", ["get", "plan"], 6.2 + extra, 4.2 + extra]];
      this.map.addLayer({
        id: "tracks-casing", type: "line", source: "items",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": dark ? "#12110E" : "#ffffff", "line-width": lineWidth(2), "line-opacity": 0.7 },
      });
      // one layer per pattern: line-dasharray is not reliably data-driven (see CLAUDE.md)
      for (const p of PATTERNS) {
        const paint = { "line-color": ["get", "color"], "line-width": lineWidth(), "line-opacity": 0.9 };
        if (p !== "solid") paint["line-dasharray"] = DASHES[p];
        this.map.addLayer({
          id: `tracks-${p}`, type: "line", source: "items",
          layout: { "line-cap": p === "dot" ? "round" : "butt", "line-join": "round" }, paint,
        });
      }
      // planned routes are drawn hollow: a white core inside the coloured line
      this.map.addLayer({
        id: "tracks-planned", type: "line", source: "items",
        filter: ["==", ["get", "plan"], true],
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": dark ? "#1E1D1A" : "#ffffff",
                 "line-width": ["interpolate", ["linear"], ["zoom"], 5, 1, 10, 1.8, 14, 2.8] },
      });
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
        id: "tracks-group-casing", type: "line", source: "items",
        filter: ["in", ["get", "id"], ["literal", []]],
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": outline, "line-width": width(5), "line-opacity": 0.85 },
      });
      this.map.addLayer({
        id: "tracks-group", type: "line", source: "items",
        filter: ["in", ["get", "id"], ["literal", []]],
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": "#FDE68A", "line-width": width(2) },
      });
      // the selection: a soft glow around it, outline and colour on top of every other tour,
      // and a bright streak running from start to finish a few times (``runFlow``)
      this.map.addLayer({
        id: "tracks-selected-glow", type: "line", source: "items",
        filter: ["==", ["get", "id"], -1],
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": dark ? "#FFFFFF" : "#1f2937", "line-opacity": dark ? 0.28 : 0.22,
                 "line-width": width(12), "line-blur": 6 },
      });
      this.map.addLayer({
        id: "tracks-selected", type: "line", source: "items",
        filter: ["==", ["get", "id"], -1],
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": outline, "line-width": width(4) },
      });
      this.map.addLayer({
        id: "tracks-selected-inner", type: "line", source: "items",
        filter: ["==", ["get", "id"], -1],
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": ["get", "color"], "line-width": width(1) },
      });
      this.map.addSource("selected-flow", { type: "geojson", data: { type: "FeatureCollection", features: [] }, lineMetrics: true });
      this.map.addLayer({
        id: "tracks-selected-flow", type: "line", source: "selected-flow",
        layout: { "line-cap": "round", "line-join": "round", visibility: "none" },
        paint: { "line-width": width(2.5), "line-gradient": flowGradient(0) },
      });
      // invisible and finger-wide: tracks stay easy to tap, also while the heatmap hides them
      this.map.addLayer({
        id: "tracks-hit", type: "line", source: "items",
        filter: ["==", ["get", "kind"], "track"],
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": "#000000", "line-width": 14, "line-opacity": 0.01 },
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
      this.map.addSource("poi-names", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
    },

    addPhotoLayers() {
      this.map.addSource("photos", {
        type: "geojson", data: { type: "FeatureCollection", features: [] },
        cluster: true, clusterRadius: 44, clusterMaxZoom: 15,
        // two photos of each cluster for its stacked look (deterministic: highest/lowest id)
        clusterProperties: { a: ["max", ["get", "id"]], b: ["min", ["get", "id"]] },
      });
      this.map.addLayer({
        id: "photos-cluster", type: "symbol", source: "photos", filter: ["has", "point_count"],
        layout: {
          visibility: "none",
          "icon-image": ["concat", "pcl-", ["to-string", ["get", "a"]], "-", ["to-string", ["get", "b"]], "-",
            ["case", [">", ["get", "point_count"], 999], "999+", ["to-string", ["get", "point_count"]]]],
          "icon-allow-overlap": true,
        },
      });
      this.map.addLayer({
        id: "photos-point", type: "symbol", source: "photos", filter: ["!", ["has", "point_count"]],
        layout: { visibility: "none", "icon-image": ["concat", "pth-", ["to-string", ["get", "id"]]],
                  "icon-allow-overlap": true },
      });
    },

    // photo markers: a placeholder right away, the thumbnail follows (pathifier_photos.js); old
    // marker images are dropped so a long session does not pile them up
    addPhotoImage(id) {
      if (!ensurePhotoImage(this.map, id, (image) => this.updatePhotoImage(image.id, image.data))) return;
      // MapLibre leaves a symbol whose image only arrived via "styleimagemissing" out of the
      // current placement: lay the (small) photo source out once more, after a burst of these
      clearTimeout(this.photoRelayout);
      this.photoRelayout = setTimeout(() => {
        if (this.photoData) this.map?.getSource("photos")?.setData(this.photoData);
      }, 150);
      this.photoImages ??= [];
      this.photoImages.push(id);
      if (this.photoImages.length > 400) {
        const old = this.photoImages.shift();
        if (this.map.hasImage(old)) this.map.removeImage(old);
      }
    },

    // many thumbnails arrive at once: update the images, redraw once per frame
    updatePhotoImage(id, image) {
      this.map.updateImage(id, image);
      if (!this.photoRepaint) {
        this.photoRepaint = requestAnimationFrame(() => {
          this.photoRepaint = null;
          this.map?.triggerRepaint();
        });
      }
    },

    async addPoiImage(id) {
      if (id.startsWith("pth-") || id.startsWith("pcl-")) {
        this.addPhotoImage(id);
        return;
      }
      if (!id.startsWith("poi-") || this.map.hasImage(id)) return;
      const [glyph, color] = id.slice(4).split("-");
      const font = '44px "Material Icons"';
      const ready = document.fonts.check(font);
      const { image, pixelRatio } = poiImage(ready ? glyph : "", color);
      this.map.addImage(id, image, { pixelRatio });
      if (!ready) {
        await document.fonts.load(font);
        if (this.map.hasImage(id)) this.map.updateImage(id, poiImage(glyph, color).image);
      }
    },

    bindEvents() {
      const layers = ["tracks-hit", "pois-dot", "pois-icon"];
      let hovered = null;
      const featureAt = (point) => {
        const r = 4;
        const hits = this.map.queryRenderedFeatures([[point.x - r, point.y - r], [point.x + r, point.y + r]], { layers });
        return hits.find((h) => h.properties.kind === "poi") || hits[0];
      };
      // every tour under the click (a home loop: dozens on top of each other), topmost first
      const toursAt = (point) => {
        const r = 4;
        const ids = this.map.queryRenderedFeatures([[point.x - r, point.y - r], [point.x + r, point.y + r]],
                                                   { layers: ["tracks-hit"] }).map((h) => h.properties.id);
        return [...new Set(ids)];
      };
      const photoAt = (point) => {
        if (!this.showPhotos && !this.showAllPhotos && !this.photoMatch) return null;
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
        if (this.map.getLayer("stops-dots") && this.map.queryRenderedFeatures(e.point, { layers: ["stops-dots"] }).length) return;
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
        if (hit) this.itemPopup(hit.properties.id, e.lngLat, toursAt(e.point));
        else this.popup?.remove();
      });
      // right click (desktop) or long press (touch) anywhere: keep that spot as a POI
      this.map.on("contextmenu", (e) => {
        e.preventDefault();
        this.pointPopup(e.lngLat);
      });
      let pressTimer = null, pressStart = null;
      const cancelPress = () => { clearTimeout(pressTimer); pressTimer = null; };
      this.map.on("touchstart", (e) => {
        cancelPress();
        if (e.originalEvent.touches.length !== 1) return;
        pressStart = e.point;
        const at = e.lngLat;
        pressTimer = setTimeout(() => { pressTimer = null; this.pointPopup(at); }, 600);
      });
      this.map.on("touchmove", (e) => {
        if (pressStart && Math.hypot(e.point.x - pressStart.x, e.point.y - pressStart.y) > 10) cancelPress();
      });
      this.map.on("touchend", cancelPress);
      this.map.on("movestart", cancelPress);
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
      for (const l of ["tracks-selected-glow", "tracks-selected", "tracks-selected-inner"]) this.map.setFilter(l, filter);
      this.runFlow(it && it.kind === "track" ? this.coords.get(id) : null);
      if (it && fly) this.flyToItem(id);
      if (it && window.innerWidth < 800 && fly) this.panelOpen = false;
      this.$emit("select", { id: it ? id : null });
    },

    // a bright streak along the selected tour, start -> finish, FLOW_PASSES times; then the
    // static highlight stays (no endless repaint of the whole map, phones)
    runFlow(coords) {
      if (this.flowFrame) cancelAnimationFrame(this.flowFrame);
      this.flowFrame = null;
      const src = this.map?.getSource("selected-flow");
      if (!src) return;
      const still = REDUCED_MOTION?.matches;
      if (!coords || coords.length < 2 || still) {
        this.map.setLayoutProperty("tracks-selected-flow", "visibility", "none");
        return;
      }
      src.setData({ type: "Feature", geometry: { type: "LineString", coordinates: coords }, properties: {} });
      this.map.setLayoutProperty("tracks-selected-flow", "visibility", "visible");
      const t0 = performance.now();
      const step = (now) => {
        // the frame's timestamp can lie just before t0 (it is the frame's start)
        const t = Math.max(0, now - t0) / FLOW_MS;
        if (t >= FLOW_PASSES || !this.map) {
          this.map?.setLayoutProperty("tracks-selected-flow", "visibility", "none");
          this.flowFrame = null;
          return;
        }
        this.map.setPaintProperty("tracks-selected-flow", "line-gradient", flowGradient(t % 1));
        this.flowFrame = requestAnimationFrame(step);
      };
      this.flowFrame = requestAnimationFrame(step);
    },

    // "only show this": a tour, a group, a folder ... alone on the map; "Alle zeigen" (or Esc)
    // brings everything back and the view from before
    focusOn(ids, label, photos = null, fit = true) {
      const known = ids.filter((i) => this.items.has(i));
      if (!known.length && !photos?.length) return;
      if (this.circle) this.closeCircle(false); // one narrowing at a time
      // photo search: exactly its photos on the map ([id, lon, lat, taken, [tours]]), also
      // those without a tour; else none
      this.photoMatch = photos;
      if (!photos) {
        this.photoNext = null;
        this.photoFound = null;
        this.photoToken = (this.photoToken || 0) + 1; // a photo search still loading stops
        this.photoBusy = false;
      }
      if (!this.focus) {
        this.focusView = { center: this.map.getCenter(), zoom: this.map.getZoom(),
                           bearing: this.map.getBearing(), pitch: this.map.getPitch() };
      }
      this.focus = Object.freeze({ ids: known, label });
      this.focusSet = new Set(known);
      this.popup?.remove();
      // the selection is drawn above every filter: a selected tour outside the focus would
      // look like part of it (e.g. "Nur Gruppe" from a one-off tour on the same road)
      if (this.selectedId != null && !this.focusSet.has(this.selectedId)) this.selectItem(null);
      this.applyFilter(); // also updates the photo layer
      if (!fit) return;
      if (photos) this.fitItems(known, photos.map(([, lon, lat]) => [lon, lat, lon, lat]));
      else if (known.length === 1) this.flyToItem(known[0]);
      else this.fitItems(known);
    },

    focusGroup(groupId, label) {
      const ids = [];
      for (const it of this.items.values()) if (it.grp === groupId) ids.push(it.id);
      this.focusOn(ids, label);
    },

    clearFocus(restoreView = true) {
      if (!this.focus) return;
      if (this.photoMatch) this.clearSearch(); // the photo search ends: its words go, too
      this.focus = null;
      this.focusSet = null;
      this.photoMatch = null;
      this.photoNext = null;
      this.photoFound = null;
      this.photoToken = (this.photoToken || 0) + 1;
      this.photoBusy = false;
      this.applyFilter();
      if (this.focusView && restoreView) this.map.easeTo({ ...this.focusView, duration: 600 });
      this.focusView = null;
    },

    // ------------------------------------------------------------------ "Umkreis"
    // A circle on the map (right click / long press, the tool button, the search): only the
    // tours through it stay, with what they add up to. Centre and edge are dragged on the map,
    // the size also with the slider (20 m - one street - to 50 km). The filters still apply.
    startCircle(center = null, diameter = DEFAULT_DIAMETER) {
      if (!this.map) return;
      this.popup?.remove();
      if (this.focus) this.clearFocus(false);
      const c = center || this.map.getCenter().toArray();
      this.circleCenter = [c[0], c[1]];
      this.circle = { diameter, slider: diameterToSlider(diameter) };
      this.ensureCircleLayers();
      this.drawCircle();
      this.applyFilter();
      // the circle in view, at a size one can work with
      const canvas = this.map.getCanvas();
      const side = Math.min(canvas.clientWidth, canvas.clientHeight) || 400;
      const zoom = Math.max(3, Math.min(17.5, zoomForCircle(c[1], diameter, side)));
      this.map.easeTo({ center: c, zoom, duration: 600 });
    },

    circleAtPlace(p) {
      this.searchOpen = false;
      document.activeElement?.blur?.();
      this.startCircle([p.lon, p.lat]);
    },

    closeCircle(apply = true) {
      if (!this.circle) return;
      this.circle = null;
      this.circleInfo = null;
      this.circleMarkers?.forEach((m) => m.remove());
      this.circleMarkers = null;
      for (const id of ["circle-fill", "circle-line"]) {
        if (this.map?.getLayer(id)) this.map.setLayoutProperty(id, "visibility", "none");
      }
      if (apply) this.applyFilter();
    },

    onCircleSlider(v) {
      this.circle = { diameter: sliderToDiameter(v), slider: v };
      this.circleChanged();
    },

    // dragging and sliding: redraw at most once per frame
    circleChanged() {
      if (this.circleFrame) return;
      this.circleFrame = requestAnimationFrame(() => {
        this.circleFrame = null;
        if (!this.circle) return;
        this.drawCircle();
        this.applyFilter();
      });
    },

    // tours (and POIs) through the circle, whatever the filters say (applyFilter adds them)
    circleIds() {
      const r = this.circle.diameter / 2, c = this.circleCenter;
      const ids = toursInCircle(this.coords, this.bboxes, c, r);
      for (const it of this.items.values()) {
        if (it.kind === "poi" && it.lon != null && distanceM(c, [it.lon, it.lat]) <= r) ids.add(it.id);
      }
      // the selection is drawn above every filter: outside, it would look like one of them
      if (this.selectedId != null && !ids.has(this.selectedId)) this.selectItem(null);
      return ids;
    },

    updateCircleInfo(entries, inCircle) {
      const tours = entries.map((e) => this.items.get(e.id)).filter((it) => it?.kind === "track");
      const st = circleStats(tours, (it) => this.typeInfo(it.type).key);
      const date = (ts) => formatDate(ts);
      this.circleInfo = Object.freeze({
        ...st,
        size: formatDiameter(this.circle.diameter),
        range: st.first == null ? "" : st.first === st.last || date(st.first) === date(st.last)
          ? date(st.first) : `${date(st.first)} – ${date(st.last)}`,
        types: st.types.map((t) => {
          const info = this.typeInfo(t.key);
          return { key: t.key, name: info.name, color: info.color, count: t.count };
        }),
        filtered: inCircle > st.count, // some only drop out through the filters
      });
    },

    ensureCircleLayers() {
      const color = darkBasemap(this.mapConfig) ? "#7DBE97" : ACCENT;
      if (!this.map.getSource("circle")) {
        this.map.addSource("circle", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
        this.map.addLayer({ id: "circle-fill", type: "fill", source: "circle",
          paint: { "fill-color": color, "fill-opacity": 0.08 } }, "tracks-casing");
        this.map.addLayer({ id: "circle-line", type: "line", source: "circle",
          paint: { "line-color": color, "line-width": 2, "line-dasharray": [2, 1.5] } });
      }
      for (const id of ["circle-fill", "circle-line"]) this.map.setLayoutProperty(id, "visibility", "visible");
      if (this.circleMarkers) return;
      const handle = (cls, icon, title) => {
        const el = document.createElement("div");
        el.className = `pf-circle-handle ${cls}`;
        el.title = title;
        el.innerHTML = `<i class="material-icons">${icon}</i>`;
        return new maplibregl.Marker({ element: el, draggable: true });
      };
      const center = handle("pf-circle-center", "open_with", tr("Kreis verschieben"));
      const edge = handle("pf-circle-edge", "swap_horiz", tr("Größe ziehen"));
      center.on("drag", () => {
        this.circleCenter = center.getLngLat().toArray();
        this.circleChanged();
      });
      edge.on("drag", () => {
        const d = 2 * distanceM(this.circleCenter, edge.getLngLat().toArray());
        const diameter = Math.min(50000, Math.max(20, d));
        this.circle = { diameter, slider: diameterToSlider(diameter) };
        this.circleChanged();
      });
      // the edge handle follows the finger while dragged, then snaps back onto the circle (east)
      edge.on("dragstart", () => { this.edgeDragging = true; });
      edge.on("dragend", () => {
        this.edgeDragging = false;
        this.drawCircle();
      });
      center.setLngLat(this.circleCenter).addTo(this.map);
      edge.setLngLat(this.circleCenter).addTo(this.map);
      this.circleMarkers = [center, edge];
    },

    drawCircle() {
      const r = this.circle.diameter / 2, c = this.circleCenter;
      this.map.getSource("circle")?.setData({ type: "Feature", properties: {},
        geometry: { type: "Polygon", coordinates: [circlePolygon(c, r)] } });
      const [center, edge] = this.circleMarkers || [];
      center?.setLngLat(c);
      if (edge && !this.edgeDragging) {
        const toLonLat = (m) => c[0] + m / localProjection(c)(c[0] + 1, c[1])[0];
        edge.setLngLat([toLonLat(r), c[1]]);
      }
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

    // camera + a small JPEG of the map for the next page (sessionStorage, this tab only). The
    // canvas is read inside the "render" event, while the frame is still in the drawing buffer.
    handOver() {
      const map = this.map;
      if (!map) return;
      map.once("render", () => {
        try {
          const src = map.getCanvas();
          const w = src.clientWidth, h = src.clientHeight;
          const c = document.createElement("canvas");
          c.width = w;
          c.height = h;
          c.getContext("2d").drawImage(src, 0, 0, w, h);
          const ctr = map.getCenter();
          const r = src.getBoundingClientRect(); // where the next page shows it from its first paint (pwa.py)
          sessionStorage.setItem(HANDOFF_KEY, JSON.stringify({
            t: Date.now(), center: [ctr.lng, ctr.lat], zoom: map.getZoom(), bearing: map.getBearing(),
            pitch: map.getPitch(), img: c.toDataURL("image/jpeg", 0.72),
            rect: { x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height) },
            // the header as it looks now: the next page paints a copy until its own is there
            header: document.querySelector(".q-header")?.outerHTML?.slice(0, 20000) || null,
            dark: document.body.classList.contains("body--dark"), // the copies paint dark too
          }));
        } catch (e) { /* only a nicer transition */ }
      });
      map.triggerRepaint();
    },
    showHandoff(img) {
      const el = document.createElement("img");
      el.className = "pf-map-handoff";
      el.src = img;
      el.alt = "";
      this.$refs.map.appendChild(el);
      setTimeout(() => { el.style.opacity = "0"; setTimeout(() => el.remove(), 400); }, 6000); // never stays
      return el;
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
      if (this.planMode) return; // the planner moves around its route: the overview keeps its view
      try {
        const c = this.map.getCenter();
        localStorage.setItem(`pf-view-${this.cacheKey}`, JSON.stringify({ center: [c.lng, c.lat], zoom: this.map.getZoom() }));
      } catch (e) {
        /* per-viewer convenience only */
      }
    },
  },
};
