// Route planner (docs/ROUTING.md §6): full-screen map, waypoints, legs routed by BRouter via
// /api/route/legs, elevation profile, save/export. Everything interactive runs here in the
// browser (rule 2): one server call per released point, never per mouse move. Python only
// opens the page (plan id, start/end) and navigates away on "close".
import * as maplibregl from "/static/vendor/maplibre/maplibre-gl.mjs";
import OverviewMap from "/static/js/pathifier_map.js";
import { addDem, darkBasemap } from "/static/js/pathifier_style.js";
import { DETOUR, SPREAD, breaksAlong, minLength, resample, searchShapes, stopsAlong, stringRegion } from "/static/js/pathifier_hills.js";
import { loadHeightGrid } from "/static/js/pathifier_demtiles.js";
import { locate, locateHint } from "/static/js/pathifier_locate.js";
import { STOP_COLOR, STOP_KINDS, googleUrl, isPreferred, showPopup } from "/static/js/pathifier_stops.js";
import { hoursText, openAt, openWithin } from "/static/js/pathifier_hours.js";
import { GRADES, gradeClass, gradeProfile, nearestSample } from "/static/js/pathifier_sim.js";
import { LIGHT, onThemeChange, palette } from "/static/js/pathifier_theme.js";
import {
  SURFACES, UndoStack, addPoint, decodeLeg, fmtDuration, fmtKm, insertIndex, insertPoint, legKey, legPairs,
  makeEnd, makeStart, maxGrade, movePoint, nearestOnLegs, paceSeconds, removePoint, reversePoints, routeProfile,
  setPoint, ASCENT_SCALES, LENGTH_SCALES, ascentStep, lengthStep, scaleFor,
  fmtPace, paceToSpeed, speedToPace, sportOf, timeShares, pointAlong, haversine, STOP_LEVELS, stopsWanted,
} from "/static/js/pathifier_plangeo.js";
import { tileBounds, tileX, tileY } from "/static/js/pathifier_explore.js";
import {
  SCALE, canCopy, canShareFile, compose, copyImage, download, fileName, layoutFor, orientation, paddedBounds, renderMap, shareFile, toBlob,
} from "/static/js/pathifier_share.js";
import { DEC, LOCALE, tr, tpl, SHORT_MONTH } from "/static/js/pathifier_i18n.js";

const EMPTY = { type: "FeatureCollection", features: [] };
function loadStopOpts() {
  const today = new Date();
  const iso = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`;
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem("pf-plan-stop-opts") || "{}") || {}; } catch (e) { /* defaults */ }
  return { preferStops: saved.preferStops !== false, useHours: !!saved.useHours, tripDate: iso, tripTime: saved.tripTime || "10:00",
           routeStopsOn: !!saved.routeStopsOn };
}
function loadSpeeds() {
  try { return JSON.parse(localStorage.getItem("pf-plan-speeds") || "{}") || {}; } catch (e) { return {}; }
}
const NARROW = window.matchMedia("(max-width: 760px)");
const REDUCED = window.matchMedia("(prefers-reduced-motion: reduce)");
// valleys blue -> hills red (diverging ColorBrewer RdBu: safe for colour-blind eyes)
const RELIEF = ["#2166AC", "#92C5DE", "#F7F7F7", "#F4A582", "#B2182B"];
const COARSE = window.matchMedia("(pointer: coarse)");
const NUM = new Intl.NumberFormat(LOCALE, { maximumFractionDigits: 1 });
const ERROR_TEXT = {
  unmapped: tr("Außerhalb der geladenen Regionen oder kein Weg in der Nähe"),
  no_route: tr("Kein Weg zwischen den Punkten gefunden"),
  profile: tr("Profil wird vom Routing-Dienst nicht unterstützt"),
  unavailable: tr("Routing-Dienst nicht erreichbar"),
};

// places to stop ("Einkehr", OSM via /api/route/stops): [lon, lat, name, kind, opening hours]
const COMPASS = { N: 0, NO: 45, O: 90, SO: 135, S: 180, SW: 225, W: 270, NW: 315 };
// [value (as the server knows it), name on the chip]
const DIRECTIONS = [["egal", tr("egal")], ["N", "N"], ["NO", tr("NO§compass")], ["O", tr("O§compass")],
                    ["SO", tr("SO§compass")], ["S", "S"], ["SW", "SW"], ["W", "W"], ["NW", "NW"]];

// the places along a line: [{i, km, name, kind, icon, hours, brk, pref, open, at}] - with opening
// hours, places closed during the whole tour (window [start, end]) are left out: one that is open
// at some time of the tour counts, whenever the arrival (open = at the arrival, for showing);
// breaks (brk) are counted among the preferred ones if there are any along the line, else among
// all (opts: preferred(p), arrive(d) -> Date|null, window: [Date, Date])
function placesOn(coords, places, want, opts = {}) {
  if (!places.length || coords.length < 2) return [];
  const pts = places.map((p) => [p[0], p[1]]);
  const rows = [];
  let closed = 0;
  for (const [d, i] of stopsAlong(coords, pts)) {
    const [, , name, kind, hours] = places[i];
    const [label, icon] = STOP_KINDS[kind] || STOP_KINDS.inn;
    const when = opts.arrive?.(d) || null;
    const open = when ? openAt(hours, when) : null;
    const during = opts.window ? openWithin(hours, opts.window[0], opts.window[1]) : open;
    if (during === false) { closed++; continue; }
    rows.push({ i, d, km: NUM.format(d / 1000), name: name || label, kind: label, icon, hours, open,
                pref: !!opts.preferred?.(places[i]), at: when ? clock(when) : "", brk: false });
  }
  if (want > 0) {
    const pool = rows.some((r) => r.pref) && opts.preferred ? rows.filter((r) => r.pref) : rows;
    const brk = new Set(breaksAlong(coords, pool.map((r) => pts[r.i]), want).map(([, k]) => pool[k].i));
    rows.forEach((r) => { r.brk = brk.has(r.i); });
  }
  rows.closed = closed;
  return rows;
}

// the share dialog's choices, per device (map look of the picture)
function loadShareOpts() {
  const d = { base: "map", explore: false, heat: false, relief: true, contours: false };
  try { return { ...d, ...JSON.parse(localStorage.getItem("pf-share-opts2") || "{}") }; } catch (e) { return d; }
}

// the profile's waypoint lines: dashed, a round numbered dot (or "2–4" pill) above the plot
function markLineBase(th, data, print = false) {
  const dot = print ? 22 : 16;
  return {
    silent: true, symbol: ["none", "none"], animation: false, lineStyle: { color: th.muted, type: "dashed", width: print ? 1.2 : 1 }, data,
    label: { show: true, position: "end", distance: print ? 6 : 4, color: "#fff", fontSize: print ? 13 : 10, fontWeight: 600,
             height: dot, lineHeight: dot, align: "center", verticalAlign: "middle", borderRadius: dot / 2, padding: [0, 5] },
  };
}

const clock = (t) => `${String(t.getHours()).padStart(2, "0")}:${String(t.getMinutes()).padStart(2, "0")}`;

// the switches for places to stop (Vorschlag and Route): preferred words, opening hours, start
const STOP_OPTS = `
            <div class="pf-planner-stopopts">
              <q-toggle dense size="sm" v-model="preferStops" class="pf-plan-stops-prefer"
                        :label="stage === 'route' ? 'Bevorzugte hervorheben (Begriffe in den Einstellungen)' : 'Bevorzugte zuerst (Begriffe in den Einstellungen)'">
                <q-tooltip>{{ stage === 'route' ? 'Wörter unter Konto → Einkehr. Andere Orte bleiben sichtbar, aber blass.'
                  : 'Wörter unter Konto → Einkehr. Andere Orte nur, wenn es keine bevorzugten gibt.' }}</q-tooltip></q-toggle>
              <q-toggle dense size="sm" v-model="useHours" label="Öffnungszeiten berücksichtigen" class="pf-plan-stops-hours" />
              <div v-if="useHours" class="row no-wrap q-gutter-x-sm q-mt-xs">
                <q-input dense outlined type="date" v-model="tripDate" label="Tag" class="col pf-plan-trip-date" />
                <q-input dense outlined type="time" v-model="tripTime" label="Start" class="col pf-plan-trip-time" />
              </div>
            </div>`;

// a generator suggestion's line: delta-coded 1e-5 degrees (app/routing/codec.encode_coords)
function altCoords(r) {
  let x = 0, y = 0;
  return r.lon.map((d, i) => [(x += d) / 1e5, (y += r.lat[i]) / 1e5]);
}

// [w, s, e, n] of [[lon, lat], ...]
function boundsOf(coords) {
  let w = Infinity, s = Infinity, e = -Infinity, n = -Infinity;
  for (const [x, y] of coords) { w = Math.min(w, x); e = Math.max(e, x); s = Math.min(s, y); n = Math.max(n, y); }
  return [w, s, e, n];
}

let echartsPromise = null;
function loadEcharts() {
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

async function api(method, url, body) {
  const res = await fetch(url, {
    method, credentials: "same-origin",
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  let data = null;
  try { data = res.status === 204 ? null : await res.json(); } catch (e) { /* no JSON */ }
  if (!res.ok) throw new Error(data?.detail || `HTTP ${res.status}`);
  return data;
}

export default {
  template: tpl(`
  <div class="pf-planner" :class="{ 'pf-planner--narrow': narrow, 'pf-planner--sheet-open': narrow && sheetOpen,
                                    'pf-planner--prof': showProfile, 'pf-planner--prof-closed': !profileOpen }">
    <!-- the overview map in plan mode underneath: own tours + their filter, heatmap and explorer
         tiles, map layers, place search and "my position" come from there -->
    <!-- share as a picture: the preview is made right away and follows every option; the system's
         share sheet needs a fresh tap (it only opens right after a user action) -->
    <q-dialog v-model="shareOpen" class="pf-share-dialog" @hide="closeShare">
      <q-card class="pf-share-card">
        <q-card-section class="q-pb-none"><div class="text-h6">Route teilen</div>
          <div class="pf-muted text-sm">Ein Bild mit Karte, Höhenprofil{{ stopWps.length ? ' und Einkehr' : '' }} – zum Weiterschicken.</div></q-card-section>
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
          <template v-if="shareDem">
            <div class="pf-muted text-xs q-mt-md q-mb-xs">Gelände</div>
            <q-checkbox dense v-model="shareOpts.relief" label="Relief" class="pf-share-relief" />
            <q-checkbox dense v-model="shareOpts.contours" label="Höhenlinien" class="q-ml-md pf-share-contours" />
          </template>
          <div class="pf-muted text-xs q-mt-md q-mb-xs">Meine Touren darauf</div>
          <q-checkbox dense v-model="shareOpts.explore" label="Entdeckte Kacheln" class="pf-share-explore" />
          <q-checkbox dense v-model="shareOpts.heat" label="Heatmap" class="q-ml-md pf-share-heat" />
          <div v-if="shareError" class="text-negative text-sm q-mt-sm">{{ shareError }}</div>
        </q-card-section>
        <q-card-actions align="right" class="pf-share-actions">
          <q-btn flat no-caps label="Schließen" v-close-popup />
          <q-btn v-if="shareCopy" flat no-caps icon="content_copy" label="Kopieren" :disable="!shareImage || shareBusy" @click="copyShareImage" class="pf-share-copy" />
          <q-btn flat no-caps icon="download" label="Speichern" :disable="!shareImage || shareBusy" @click="downloadImage" class="pf-share-download" />
          <q-btn v-if="shareCan" unelevated no-caps color="primary" icon="ios_share" label="Teilen" :disable="!shareImage || shareBusy" @click="sendImage" class="pf-share-send" />
        </q-card-actions>
      </q-card>
    </q-dialog>
    <!-- saved routes: open, new, delete -->
    <q-dialog v-model="plansOpen" class="pf-plans-dialog">
      <q-card class="pf-plans-card">
        <q-card-section class="row items-center no-wrap q-pb-sm">
          <div class="text-h6 col">Meine Routen</div>
          <q-btn flat dense no-caps icon="add" label="Neue Route" color="primary" @click="newPlan" class="pf-plans-new" />
        </q-card-section>
        <q-card-section class="q-pt-none">
          <div class="row no-wrap q-gutter-x-sm">
            <q-input dense outlined clearable v-model="plansQuery" placeholder="Suchen" class="col pf-plans-search">
              <template v-slot:prepend><q-icon name="search" /></template>
            </q-input>
            <q-select dense outlined v-model="plansSort" emit-value map-options style="width: 120px"
                      :options="[{ label: 'Neueste', value: 'date' }, { label: 'Länge', value: 'length' }, { label: 'Name', value: 'name' }]" />
          </div>
        </q-card-section>
        <q-card-section class="q-pt-none pf-plans-list">
          <div v-if="plansBusy" class="row justify-center q-pa-md"><q-spinner color="primary" size="28px" /></div>
          <div v-else-if="!shownPlans.length" class="pf-muted text-sm q-pa-sm">{{ plansQuery ? 'Keine Treffer.' : 'Noch keine gespeicherten Routen.' }}</div>
          <q-list v-else dense separator>
            <q-item v-for="p in shownPlans" :key="p.id" clickable @click="openPlan(p.id)" :active="p.id === planId"
                    active-class="pf-plans-current" :class="'pf-plans-row pf-plans-row-' + p.id">
              <q-item-section avatar><q-icon :name="profileIcon(p.profile)" color="primary" /></q-item-section>
              <q-item-section>
                <q-item-label>{{ p.name }}</q-item-label>
                <q-item-label caption>{{ planLine(p) }}</q-item-label>
              </q-item-section>
              <q-item-section side>
                <q-btn flat round dense size="sm" icon="delete_outline" @click.stop="deletePlan(p)" aria-label="Löschen" class="pf-plans-delete">
                  <q-tooltip>Löschen (auch aus der Bibliothek)</q-tooltip>
                </q-btn>
              </q-item-section>
            </q-item>
          </q-list>
        </q-card-section>
        <q-card-actions align="right"><q-btn flat no-caps label="Schließen" v-close-popup /></q-card-actions>
      </q-card>
    </q-dialog>

    <!-- the picture full size: tap to zoom (scrolls), × or a tap outside closes -->
    <q-dialog v-model="shareViewer" maximized class="pf-share-viewer">
      <div class="pf-share-viewer-box" :class="{ 'pf-share-viewer-box--full': shareFull }" @click.self="shareViewer = false">
        <img v-if="shareImage" :src="shareImage.url" alt="Bild" @click="shareFull = !shareFull" />
        <q-btn round unelevated icon="close" color="white" text-color="black" class="pf-share-viewer-close" @click="shareViewer = false" aria-label="Schließen" />
      </div>
    </q-dialog>

    <overview-map ref="base" class="pf-planner-map" plan-mode :stop-words="stopWords" @plan-place="onPlanPlace" :handoff="!planId0 && !start && !end && !template" :map-config="mapConfig" :cache-key="cacheKey"
                  :view-prefs="viewPrefs" :hidden-sources="hiddenSources" :geocoder="geocoder" @ready="onBaseReady" />


    <!-- the height-map search at work: what it does and what it found -->
    <div v-if="terrain && stage === 'setup'" class="pf-planner-viapill pf-planner-terrainpill" @click.stop>
      <q-spinner v-if="terrain.busy" size="18px" color="primary" />
      <q-icon v-else name="terrain" size="sm" color="primary" />
      <span>{{ terrain.text }}</span>
    </div>

    <div v-if="hint" class="pf-pick-hint pf-planner-hint">{{ hint }}</div>

    <!-- phone: the suggestions over the map, so the route and its numbers show together -->
    <div v-if="narrow && stage === 'setup' && (genResults.length || rerolling) && !sheetOpen" class="pf-planner-altbar" @click.stop>
      <div v-if="!genResults.length" class="row items-center no-wrap q-gutter-x-sm q-pa-xs pf-planner-altwait">
        <q-spinner size="20px" color="primary" />
        <span class="col text-sm">{{ genMessage || 'Sucht neue Vorschläge …' }}</span>
        <q-btn flat dense no-caps label="Abbrechen" @click="cancelGenerate" />
      </div>
      <template v-else>
      <div class="row items-center no-wrap">
        <q-btn flat round dense icon="chevron_left" :disable="genResults.length < 2" @click="stepAlt(-1)" aria-label="Vorheriger Vorschlag" class="pf-plan-alt-prev" />
        <q-btn-dropdown flat dense no-caps class="col pf-planner-altpick pf-plan-alt-pick" content-class="pf-planner-altmenu" :auto-close="true">
          <template #label>
            <div class="row items-center no-wrap q-gutter-x-sm pf-planner-altlabel">
              <i :style="{ background: ALT_COLORS[genPick % ALT_COLORS.length] }"></i>
              <span class="pf-muted">{{ genPick + 1 }}/{{ genResults.length }}</span>
              <b>{{ fmtKm(pickedAlt.length_m) }} · ↑ {{ pickedAlt.ascent_m }} m</b>
            </div>
          </template>
          <q-list dense>
            <q-item v-for="(r, k) in genResults" :key="k" clickable :active="k === genPick" @click="pickAlt(k)" :class="'pf-plan-alt-item-' + k">
              <q-item-section avatar style="min-width: 0"><i class="pf-planner-swatch" :style="{ background: ALT_COLORS[k % ALT_COLORS.length] }"></i></q-item-section>
              <q-item-section>
                <q-item-label><b>{{ fmtKm(r.length_m) }} · ↑ {{ r.ascent_m }} m</b></q-item-label>
                <q-item-label caption>{{ r.known_pct }} % bekannt · {{ r.new_tiles }} neue Kacheln</q-item-label>
              </q-item-section>
            </q-item>
          </q-list>
        </q-btn-dropdown>
        <q-btn flat round dense icon="chevron_right" :disable="genResults.length < 2" @click="stepAlt(1)" aria-label="Nächster Vorschlag" class="pf-plan-alt-next" />
      </div>
      <div class="row items-center no-wrap">
        <div class="col pf-muted text-xs pf-planner-altinfo">{{ pickedAlt.known_pct }} % bekannt · {{ pickedAlt.new_tiles }} neue Kacheln<template v-for="n in pickedAlt.notes" :key="n"> · <span class="pf-planner-alt-note">{{ n }}</span></template><template v-if="genRange && gen.ascent > 0"> · hier {{ genRange[0] }}–{{ genRange[1] }} hm möglich</template></div>
        <q-btn flat round dense size="sm" icon="close" @click="dropAlternatives" aria-label="Vorschläge verwerfen" class="pf-plan-alt-drop" />
      </div>
      <div v-if="altStops[genPick] && altStops[genPick].length" class="text-xs pf-planner-alt-stops pf-planner-altstops">
        <q-icon name="restaurant" size="12px" /> {{ stopLine(altStops[genPick]) }}</div>
      <div class="row items-center no-wrap q-mt-xs pf-planner-altacts">
        <q-btn unelevated dense no-caps color="primary" icon="check" label="Übernehmen" @click="adopt(genPick)" class="pf-plan-alt-adopt" />
        <q-btn flat dense no-caps icon="casino" label="Neu würfeln" @click="reroll" class="pf-plan-alt-reroll" />
        <q-btn flat dense no-caps icon="tune" label="Ändern" @click="editSuggestions" class="pf-plan-alt-edit" />
      </div>
      </template>
    </div>
    <div v-if="toast" class="pf-planner-toast" :class="'pf-planner-toast--' + toast.kind">{{ toast.text }}</div>

    <!-- marker / line / map menus -->
    <div v-if="menu" class="pf-planner-menu" :style="{ left: menu.x + 'px', top: menu.y + 'px' }" @click.stop @click.capture="menuGuard">
      <template v-if="menu.kind === 'marker'">
        <div class="pf-planner-menu-title">{{ wpLabel(menu.index) }}</div>
        <div v-if="wps[menu.index] && wps[menu.index].stop" class="pf-planner-menu-stop">
          <div>{{ stopInfo(menu.index).kind }}<template v-if="stopInfo(menu.index).at"> · Ankunft ca. {{ stopInfo(menu.index).at }} Uhr</template></div>
          <div v-if="stopInfo(menu.index).open != null" :class="stopInfo(menu.index).open ? 'pf-planner-stop-open' : 'text-negative'">
            {{ stopInfo(menu.index).open ? 'bei Ankunft geöffnet' : 'bei Ankunft laut Angabe zu (während der Tour geöffnet)' }}</div>
          <div v-if="stopInfo(menu.index).hours" class="pf-muted">{{ stopInfo(menu.index).hours }}</div>
          <div v-else class="pf-muted">Öffnungszeiten nicht eingetragen</div>
        </div>
        <q-btn v-if="wps[menu.index] && wps[menu.index].stop && wps[menu.index].stop.web" flat dense no-caps align="left" icon="language" label="Website"
               :href="wps[menu.index].stop.web" target="_blank" rel="noopener noreferrer" />
        <q-btn v-if="wps[menu.index] && wps[menu.index].stop" flat dense no-caps align="left" icon="map" label="Google Maps"
               :href="stopGoogle(menu.index)" target="_blank" rel="noopener noreferrer" class="pf-plan-menu-google" />
        <q-btn flat dense no-caps align="left" icon="delete" label="Entfernen" @click="removeAt(menu.index)" class="pf-plan-menu-remove" />
        <q-btn v-if="menu.index !== 0" flat dense no-caps align="left" icon="flag" label="Als Start" @click="asStart(menu.index)" />
        <q-btn v-if="!loop && menu.index !== wps.length - 1" flat dense no-caps align="left" icon="sports_score" label="Als Ziel" @click="asEnd(menu.index)" />
        <q-btn v-if="menu.index < wps.length - 1 || loop" flat dense no-caps align="left"
               :icon="wps[menu.index].straight ? 'route' : 'straight'"
               :label="wps[menu.index].straight ? 'Wieder routen' : 'Luftlinie bis zum nächsten Punkt'" @click="toggleStraight(menu.index)" />
        <q-btn v-if="!(wps[menu.index] && wps[menu.index].stop)" flat dense no-caps align="left" icon="edit" label="Name" @click="renamePoint(menu.index)" />
      </template>
      <template v-else-if="menu.kind === 'line'">
        <q-btn flat dense no-caps align="left" icon="add_location_alt" label="Zwischenpunkt einfügen" @click="insertFromMenu" class="pf-plan-menu-insert" />
      </template>
      <template v-else-if="stage === 'setup'">
        <q-btn flat dense no-caps align="left" icon="flag" label="Start hier" @click="setupHere('start')" class="pf-plan-setup-start" />
        <q-btn flat dense no-caps align="left" icon="sports_score" label="Ziel hier" @click="setupHere('end')" class="pf-plan-setup-end" />
        <q-btn v-if="gen.via.length < 3" flat dense no-caps align="left" icon="navigation" :label="'Zwischenziel hier (' + (gen.via.length + 1) + '/3)'" @click="viaPointHere" class="pf-plan-setup-via" />
        <q-btn v-if="gen.end" flat dense no-caps align="left" icon="loop" label="Ohne Ziel (Rundtour)" @click="menu = null; setSetup('end', null)" />
      </template>
      <template v-else>
        <q-btn v-if="wps.length" flat dense no-caps align="left" icon="add_location" label="Am Ende hinzufügen" @click="appendHere" class="pf-plan-menu-append" />
        <q-btn flat dense no-caps align="left" icon="flag" label="Start hier" @click="startHere" class="pf-plan-menu-start" />
        <q-btn flat dense no-caps align="left" icon="sports_score" label="Ziel hier" @click="endHere" />
        <q-btn v-if="wps.length >= 2" flat dense no-caps align="left" icon="add_location_alt" label="Zwischenpunkt hier" @click="viaHere" />
        <q-btn flat dense no-caps align="left" icon="loop" label="Rundtour von hier" @click="loopHere" />
      </template>
    </div>

    <!-- side panel (desktop) / bottom sheet (phone) -->
    <div class="pf-planner-panel" ref="panel">
      <div class="pf-planner-sheet-head" @click="headTap">
        <div v-if="narrow" class="pf-sheet-grip"></div>
        <div class="row items-center no-wrap q-gutter-x-sm">
          <!-- the profile is a setting for both steps, not a step: a selector in the head -->
          <q-btn flat dense no-caps color="primary" class="pf-plan-profile-btn" @click.stop
                 :icon="currentProfile ? currentProfile.icon : 'route'" icon-right="arrow_drop_down"
                 :label="narrow ? undefined : (currentProfile ? currentProfile.label : 'Profil')" aria-label="Profil wählen">
            <q-tooltip>Profil{{ currentProfile ? ': ' + currentProfile.label : '' }}</q-tooltip>
            <q-menu anchor="bottom left" self="top left" :offset="[0, 6]">
              <div class="pf-planner-profmenu q-pa-sm" @click.stop>
                <div class="pf-filter-label">Profil</div>
                <div class="pf-planner-profiles">
                  <q-chip v-for="p in profiles" :key="p.key" clickable dense :icon="p.icon" :selected="profile === p.key"
                          :color="profile === p.key ? 'primary' : undefined" :text-color="profile === p.key ? 'white' : undefined"
                          @click="setProfile(p.key)" :class="'pf-plan-profile-' + p.key">{{ p.label }}</q-chip>
                </div>
                <div v-if="profileParams.length" class="q-mt-xs">
                  <div v-for="q in profileParams" :key="q.var" class="pf-planner-param">
                    <span class="pf-muted">{{ q.label }}</span>
                    <q-btn-toggle dense no-caps unelevated size="sm" toggle-color="primary" :model-value="options[q.var]"
                                  :options="q.choices.map(c => ({ label: c.label, value: c.value }))"
                                  @update:model-value="setOption(q.var, $event)" />
                  </div>
                </div>
                <div class="pf-muted text-xs q-mt-sm">Gilt für Vorschläge und Route. Höhenmeter und bekannte Wege: unter „Route“.</div>
              </div>
            </q-menu>
          </q-btn>
          <b class="pf-planner-summary">{{ summary }}</b>
          <q-space />
          <q-spinner v-if="busy" size="18px" color="primary" />
          <!-- saved routes right here (they also live in the library, folder "Geplante Routen") -->
          <q-btn flat round dense color="primary" icon="folder_open"
                 @click.stop="openPlans" class="pf-plan-open" aria-label="Meine Routen">
            <q-tooltip>Gespeicherte Routen öffnen</q-tooltip>
          </q-btn>
          <q-btn v-if="!narrow" flat round dense icon="close" @click.stop="close" aria-label="Planer schließen" class="pf-plan-close pf-nav-leave" />
        </div>
      </div>
      <div class="pf-planner-body" v-show="!narrow || sheetOpen">
        <!-- the workflow in order: 1+2 start/destination and suggestions, 3 refine the route -->
        <q-tabs v-model="tab" dense no-caps inline-label active-color="primary" indicator-color="primary" class="q-mb-sm pf-planner-tabs">
          <q-tab name="suggest" icon="auto_awesome" label="Vorschlag" class="pf-plan-tab-suggest" />
          <q-tab name="route" icon="route" label="Route" class="pf-plan-tab-route" />
        </q-tabs>

        <!-- 1 + 2: start (and maybe a destination) on the map, then suggestions (§7) -->
        <div v-show="tab === 'suggest'" class="pf-planner-gen">
          <div class="pf-planner-ends">
            <div class="pf-planner-end pf-plan-setup-start-row">
              <span class="pf-planner-wp-dot pf-dot-start"><q-icon name="flag" size="12px" /></span>
              <span class="col">{{ gen.start ? 'Start' : coarse ? 'Start: Kartenmitte – oder lange auf die Karte drücken' : 'Start: Kartenmitte – oder auf die Karte klicken' }}</span>
              <q-btn flat round dense size="xs" icon="my_location" :loading="locating === 'start'" @click="useMyPosition('start', 'setup')"
                     class="pf-plan-setup-start-gps" :aria-label="'Start: mein Standort'"><q-tooltip>Start: mein Standort</q-tooltip></q-btn>
              <q-btn v-if="gen.start" flat round dense size="xs" icon="close" @click="setSetup('start', null)" aria-label="Start entfernen" />
            </div>
            <div class="pf-planner-end pf-plan-setup-end-row">
              <span class="pf-planner-wp-dot" :class="gen.end ? 'pf-dot-end' : 'pf-dot-none'"><q-icon :name="gen.end ? 'sports_score' : 'loop'" size="12px" /></span>
              <span class="col">{{ gen.end ? 'Ziel · ' + fmtKm(setupDistance) + ' Luftlinie' : (coarse ? 'Kein Ziel: Rundtour (lange drücken: „Ziel hier“)' : 'Kein Ziel: Rundtour (Klick auf die Karte: „Ziel hier“)') }}</span>
              <q-btn flat round dense size="xs" icon="my_location" :loading="locating === 'end'" @click="useMyPosition('end', 'setup')"
                     class="pf-plan-setup-end-gps" :aria-label="'Ziel: mein Standort'"><q-tooltip>Ziel: mein Standort</q-tooltip></q-btn>
              <q-btn v-if="gen.end" flat round dense size="xs" icon="close" @click="setSetup('end', null)" aria-label="Ziel entfernen" />
            </div>
          </div>
          <div class="q-pt-xs">
            <!-- sliders only; their scale follows the value when let go (pathifier_plangeo.scaleFor) -->
            <div class="pf-planner-param pf-planner-slider-head"><span class="pf-muted">Länge</span>
              <b class="pf-plan-gen-km-val">{{ kmLabel }}</b></div>
            <q-slider :key="'len' + lenMax + '-' + lenMin" dense :min="lenMin" :max="lenMax" :step="lenStep" v-model="gen.km"
                      @change="rescale('km')" @pointerdown="armRescale('km')" class="pf-planner-slider pf-plan-gen-km" />
            <div class="pf-planner-scale"><span>{{ lenMin }}<template v-if="lenMin > 1"> km – kürzer geht es durch {{ gen.via.length ? 'die Zwischenziele' : 'das Ziel' }} nicht</template></span><span>{{ lenMax }} km</span></div>
            <div class="pf-planner-param pf-planner-slider-head"><span class="pf-muted">Höhenmeter</span>
              <b class="pf-plan-gen-asc-val">{{ gen.ascent > 0 ? gen.ascent + ' hm' : 'egal' }}
                <span v-if="ascentPerKm != null" class="pf-muted text-xs"> · ≈ {{ ascentPerKm }} hm/km</span></b></div>
            <q-slider :key="'asc' + ascMax" dense :min="0" :max="ascMax" :step="ascStep" :model-value="gen.ascent || 0"
                      @update:model-value="gen.ascent = $event > 0 ? $event : null" @change="rescale('ascent')"
                      @pointerdown="armRescale('ascent')"
                      class="pf-planner-slider pf-plan-gen-asc" />
            <div class="pf-planner-scale"><span>egal</span><span>{{ ascMax }} hm</span></div>
            <template v-if="!gen.end">
              <div class="pf-filter-label q-mt-xs">Richtung</div>
              <div class="pf-planner-compass">
                <q-chip v-for="[d, name] in directions" :key="d" dense clickable
                        :color="gen.direction === d ? 'primary' : undefined" :text-color="gen.direction === d ? 'white' : undefined"
                        @click="gen.direction = d">{{ name }}</q-chip>
              </div>
            </template>
            <div class="row items-center no-wrap q-gutter-xs pf-muted text-xs pf-plan-via-info">
              <q-icon name="navigation" size="xs" />
              <span class="col">{{ gen.via.length ? gen.via.length + ' / 3 Zwischenziele (ziehen zum Verschieben, antippen entfernt)'
                : 'Zwischenziele: ' + (coarse ? 'lange auf die Karte drücken' : 'auf die Karte klicken') + ' – „Zwischenziel hier“' }}</span>
              <q-btn v-if="gen.via.length" flat dense no-caps size="sm" label="Alle entfernen" @click="clearVia" class="pf-plan-via-clear" />
            </div>
            <div class="pf-planner-param"><span class="pf-muted">Neu ↔ Bekannt</span>
              <q-btn-toggle dense no-caps unelevated size="sm" toggle-color="primary" v-model="gen.novelty"
                            :options="[{label: 'bekannt', value: -2}, {label: 'egal', value: 0}, {label: 'neu', value: 2}]" class="pf-plan-gen-novelty" /></div>
            <div class="pf-planner-param"><span class="pf-muted">Kacheln</span>
              <q-btn-toggle dense no-caps unelevated size="sm" toggle-color="primary" v-model="gen.tiles"
                            :options="[{label: 'aus', value: 'off'}, {label: 'neue entdecken', value: 'new'}]" class="pf-plan-gen-tiles" /></div>
            <div class="pf-planner-param"><span class="pf-muted">Einkehr <span v-if="wantStops" class="pf-plan-gen-stops-n">· ≈ {{ wantStops }} {{ wantStops === 1 ? 'Pause' : 'Pausen' }}</span></span>
              <q-btn-toggle dense no-caps unelevated size="sm" toggle-color="primary" v-model="gen.stops" class="pf-plan-gen-stops"
                            :options="STOP_LEVELS" /></div>
            <template v-if="gen.stops > 0">${STOP_OPTS}</template>
            <div class="row items-center q-gutter-xs q-mt-xs">
              <q-btn unelevated no-caps color="primary" icon="auto_awesome" :label="genJob ? 'Sucht …' : gen.end ? 'Strecken zum Ziel vorschlagen' : 'Rundtour vorschlagen'"
                     :loading="!!genJob" @click="generate()" class="pf-plan-generate" />
              <q-btn v-if="genJob" flat dense no-caps label="Abbrechen" @click="cancelGenerate" />
              <q-btn v-if="genResults.length && !genJob" flat dense no-caps icon="casino" label="Neu würfeln" @click="generate(true)" />
            </div>
            <q-linear-progress v-if="genJob" :value="genProgress" color="primary" class="q-mt-xs" />
            <div v-if="genMessage" class="pf-muted text-xs q-mt-xs">{{ genMessage }}</div>
            <div class="pf-muted text-xs q-mt-xs" v-if="gen.end">Von Start zu Ziel mit Wunschlänge (Umweg).</div>
            <div class="pf-muted text-xs q-mt-xs" v-if="!genResults.length && !genJob">Danach einen Vorschlag übernehmen und unter „Route“ verfeinern.</div>
            <div v-for="(r, k) in genResults" :key="k" class="pf-planner-alt" :class="{ 'pf-planner-alt--hover': genHover === k }"
                 @mouseenter="genHover = k; drawAlternatives()" @mouseleave="genHover = null; drawAlternatives()" @click="narrow ? showAlt(k) : adopt(k)">
              <i :style="{ background: ALT_COLORS[k % ALT_COLORS.length] }"></i>
              <div class="col">
                <b>{{ fmtKm(r.length_m) }} · ↑ {{ r.ascent_m }} m</b>
                <div class="pf-muted text-xs">{{ r.known_pct }} % bekannt · {{ r.new_tiles }} neue Kacheln</div>
                <div v-for="n in r.notes" :key="n" class="text-xs pf-planner-alt-note">{{ n }}</div>
                <div v-if="altStops[k] && altStops[k].length" class="text-xs pf-planner-alt-stops">
                  <q-icon name="restaurant" size="12px" /> {{ stopLine(altStops[k]) }}</div>
              </div>
              <q-btn flat dense no-caps size="sm" label="Übernehmen" class="pf-plan-adopt" @click.stop="adopt(k)" />
            </div>
            <div class="pf-muted text-xs q-mt-xs" v-if="genResults.length">Länge ±5–10 %, Höhenmeter so genau, wie die Gegend es zulässt.</div>
            <div v-if="genResults.length && genRange" class="text-xs q-mt-xs pf-plan-gen-range">
              <q-icon name="terrain" size="xs" class="pf-muted" /> Hier möglich bei ~{{ gen.km }} km: {{ genRange[0] }}–{{ genRange[1] }} hm</div>
          </div>
        </div>

        <!-- 3: refine the route by hand -->
        <div v-show="tab === 'route'">
          <div class="row items-center q-gutter-xs">
            <q-btn flat dense round icon="undo" :disable="!canUndo" @click="undo" aria-label="Rückgängig" class="pf-plan-undo"><q-tooltip>Rückgängig (Strg+Z)</q-tooltip></q-btn>
            <q-btn flat dense round icon="redo" :disable="!canRedo" @click="redo" aria-label="Wiederholen" class="pf-plan-redo"><q-tooltip>Wiederholen</q-tooltip></q-btn>
            <q-btn flat dense round icon="swap_horiz" :disable="wps.length < 2" @click="reverse" aria-label="Richtung umkehren"><q-tooltip>Richtung umkehren</q-tooltip></q-btn>
            <q-btn flat dense round icon="delete_sweep" :disable="!wps.length" @click="clearAll" aria-label="Route leeren"><q-tooltip>Route leeren</q-tooltip></q-btn>
            <q-space />
            <q-toggle dense size="sm" label="Rundtour" :model-value="loop" @update:model-value="setLoop" class="pf-plan-loop" />
          </div>
          <!-- how BRouter routes between the points (suggestions have their own wishes for that) -->
          <div class="pf-planner-routing">
            <div v-if="elevationParam" class="pf-planner-param">
              <span class="pf-muted">{{ elevationParam.label }}</span>
              <q-btn-toggle dense no-caps unelevated size="sm" toggle-color="primary" :model-value="options[elevationParam.var]"
                            :options="elevationParam.choices.map(c => ({ label: c.label, value: c.value }))"
                            @update:model-value="setOption(elevationParam.var, $event)" class="pf-plan-elevation" />
            </div>
            <q-toggle dense size="sm" label="Bekannte Wege meiden" :model-value="avoidKnown" @update:model-value="setAvoidKnown"
                      class="pf-plan-avoid"><q-tooltip>Wege deiner Touren werden teurer, BRouter sucht Neues</q-tooltip></q-toggle>
          </div>

          <div v-if="!wps.length" class="pf-muted text-sm q-my-sm">
            <template v-if="coarse">Ein Vorschlag landet hier – oder selbst planen: lange auf die Karte drücken öffnet das Menü
              (Start, Ziel, am Ende hinzufügen). Antippen der Linie fügt einen Zwischenpunkt ein, Punkte lassen sich ziehen.</template>
            <template v-else>Ein Vorschlag landet hier – oder selbst planen: auf die Karte klicken, erster Punkt = Start, zweiter = Ziel. Klick auf die Linie fügt einen Zwischenpunkt ein,
            Punkte lassen sich ziehen. Rechtsklick öffnet das Menü.</template>
            <div><q-btn flat dense no-caps size="sm" icon="my_location" label="Start: mein Standort" :loading="locating === 'start'"
                        @click="useMyPosition('start', 'route')" class="pf-plan-route-start-gps q-mt-xs" /></div>
          </div>
          <div v-else class="pf-planner-wps">
            <div v-for="(w, i) in wps" :key="i" class="pf-planner-wp" :class="{ 'pf-planner-wp--bad': badPoints.has(i) }"
                 @mouseenter="hoverWp(i)" @mouseleave="hoverWp(null)">
              <span class="pf-planner-wp-dot" :class="[dotClass(i), w.stop ? 'pf-dot-stop' : '']">{{ dotText(i) }}</span>
              <q-icon v-if="w.stop" name="restaurant" size="14px" class="pf-planner-stop-icon" />
              <span class="pf-planner-wp-name" @click="flyTo(i)">{{ wpLabel(i) }}</span>
              <q-icon v-if="w.straight && (i < wps.length - 1 || loop)" name="straight" size="xs" class="pf-muted"><q-tooltip>Luftlinie zum nächsten Punkt</q-tooltip></q-icon>
              <q-btn v-if="i === 0 || (i === wps.length - 1 && !loop)" flat dense round size="xs" icon="my_location"
                     :loading="locating === (i === 0 ? 'start' : 'end')" @click="useMyPosition(i === 0 ? 'start' : 'end', 'route')"
                     :class="i === 0 ? 'pf-plan-route-start-gps' : 'pf-plan-route-end-gps'" :aria-label="(i === 0 ? 'Start' : 'Ziel') + ': mein Standort'">
                <q-tooltip>{{ i === 0 ? 'Start' : 'Ziel' }}: mein Standort</q-tooltip></q-btn>
              <q-btn flat dense round size="xs" icon="arrow_upward" :disable="i === 0" @click="moveUp(i)" aria-label="Nach oben" />
              <q-btn flat dense round size="xs" icon="close" @click="removeAt(i)" aria-label="Entfernen" />
            </div>
          </div>
          <div v-if="errors.length" class="pf-planner-errors">
            <div v-for="(e, k) in errors" :key="k" class="text-negative text-sm">{{ e }}</div>
          </div>

          <div v-if="stats" class="pf-planner-stats">
            <div><span class="pf-muted">Länge</span><b>{{ stats.length }}</b></div>
            <div><span class="pf-muted">Aufstieg</span><b>↑ {{ stats.ascent }}</b></div>
            <div><span class="pf-muted">Abstieg</span><b>↓ {{ stats.descent }}</b></div>
            <div><span class="pf-muted">Dauer</span><b>{{ stats.duration }}</b><q-tooltip v-if="stats.durationNote">{{ stats.durationNote }}</q-tooltip></div>
            <div><span class="pf-muted">Höchster Punkt</span><b>{{ stats.maxEle }}</b></div>
            <div><span class="pf-muted">Max. Steigung</span><b>{{ stats.maxGrade }}</b></div>
            <div v-if="stats.newPct != null"><span class="pf-muted">Neu für dich</span><b class="pf-plan-new">{{ stats.newPct }} %</b></div>
            <div v-if="stats.newTiles != null"><span class="pf-muted">Neue Kacheln</span>
              <b class="pf-plan-tiles">{{ stats.newTiles }}
                <q-btn v-if="stats.newTiles" flat round dense size="xs" :icon="showTiles ? 'visibility' : 'visibility_off'"
                       @click="toggleTiles" aria-label="Neue Kacheln zeigen" /></b></div>
          </div>
          <!-- the average speed in motion: everyone knows theirs; duration and the times along the
               profile follow it (pathifier_plangeo.timeShares) -->
          <div v-if="stats" class="pf-planner-speed">
            <div class="pf-planner-param pf-planner-slider-head">
              <span class="pf-muted">Ø Tempo<template v-if="!speedOverride"> · automatisch</template></span>
              <b class="pf-plan-speed-val">{{ speedLabel }}</b></div>
            <q-slider v-if="sport === 'foot'" dense :min="180" :max="1200" :step="5" :model-value="Math.round(paceNow)"
                      @update:model-value="setSpeed(paceToSpeed($event))" class="pf-planner-slider pf-plan-speed" />
            <q-slider v-else dense :min="5" :max="45" :step="0.5" :model-value="Math.round(speedNow * 3.6 * 2) / 2"
                      @update:model-value="setSpeed($event / 3.6)" class="pf-planner-slider pf-plan-speed" />
            <div class="pf-planner-scale">
              <span>{{ sport === 'foot' ? '3:00' : '5 km/h' }}</span>
              <q-btn v-if="speedOverride" flat dense no-caps size="sm" label="Automatisch" @click="setSpeed(null)" class="pf-plan-speed-auto" />
              <span>{{ sport === 'foot' ? '20:00 min/km' : '45 km/h' }}</span>
            </div>
          </div>
          <div v-if="stats && stats.surfaces.length" class="pf-planner-surfaces">
            <div class="pf-planner-surface-bar">
              <i v-for="s in stats.surfaces" :key="s.key" :style="{ width: s.pct + '%', background: s.color }"></i>
            </div>
            <div class="pf-planner-surface-legend">
              <span v-for="s in stats.surfaces" :key="s.key"><i :style="{ background: s.color }"></i>{{ s.label }} {{ s.pct }} %</span>
            </div>
            <div v-if="stats.cycle" class="pf-muted text-xs">{{ stats.cycle }} auf Radrouten</div>
          </div>

          <div v-if="stats" class="pf-planner-stops q-mt-sm">
            <div class="row items-center no-wrap">
              <q-toggle dense v-model="routeStopsOn" class="col pf-plan-stops-on" label="Einkehr unterwegs" />
              <q-spinner v-if="routeStopsOn && placesBusy" size="16px" color="primary" />
            </div>
            <template v-if="routeStopsOn">
            ${STOP_OPTS}
            <div v-if="placesCover && !routeStops.length" class="pf-muted text-xs">{{ routeStops.closed ? 'Alles in der Nähe hat während der Tour zu.' : 'Nichts in der Nähe der Route eingetragen (OpenStreetMap).' }}</div>
            <div v-for="p in shownStops" :key="p.i" class="pf-planner-stop" :class="{ 'pf-planner-stop--dim': preferStops && !p.pref && stopWpIndex(p) < 0 }" @click="showPlace(p.i)">
              <q-icon :name="p.icon" size="16px" class="pf-planner-stop-icon" />
              <q-btn flat round dense size="sm" class="pf-plan-stop-wp order-last"
                     :icon="stopWpIndex(p) >= 0 ? 'check_circle' : 'add_location_alt'" :color="stopWpIndex(p) >= 0 ? 'primary' : undefined"
                     @click.stop="toggleStopWaypoint(p)">
                <q-tooltip>{{ stopWpIndex(p) >= 0 ? 'Als Wegpunkt entfernen' : 'Als Wegpunkt einplanen (am nächsten Punkt der Route)' }}</q-tooltip></q-btn>
              <div class="col">
                <div class="text-sm"><b>{{ p.name }}</b><q-icon v-if="p.pref" name="star" size="12px" class="pf-planner-stop-pref q-ml-xs" />
                  <span class="pf-muted text-xs"> · {{ p.kind }} · km {{ p.km }}<template v-if="p.at"> · ca. {{ p.at }} Uhr</template></span></div>
                <div v-if="useHours" class="text-xs" :class="p.open ? 'pf-planner-stop-open' : 'pf-muted'">{{ p.open ? 'bei Ankunft geöffnet' : p.open === false ? 'bei Ankunft zu, aber während der Tour geöffnet' : 'Öffnungszeiten unbekannt' }}</div>
                <div v-if="p.hours" class="pf-muted text-xs pf-planner-stop-hours">{{ p.hours }}</div>
              </div>
            </div>
            <div v-if="routeStops.closed" class="pf-muted text-xs">{{ routeStops.closed }} während der Tour geschlossen – ausgeblendet</div>
            <q-btn v-if="routeStops.length > 8" flat dense no-caps size="sm" :icon="stopsAll ? 'expand_less' : 'expand_more'"
                   :label="stopsAll ? 'Weniger' : 'Alle ' + routeStops.length + ' zeigen'" @click="stopsAll = !stopsAll" class="pf-plan-stops-all" />
            <div v-if="routeStops.length" class="pf-muted text-xs">Öffnungszeiten wie in OpenStreetMap eingetragen – vorher prüfen.</div>
            </template>
          </div>

          <div class="pf-planner-save q-mt-sm">
            <q-input dense outlined v-model="name" label="Name" class="pf-plan-name" />
            <div class="row q-gutter-xs q-mt-xs">
              <q-btn unelevated no-caps color="primary" icon="save" :label="planId ? 'Speichern' : 'Route speichern'"
                     :disable="!canSave" :loading="saving" @click="save" class="pf-plan-save" />
              <q-btn-dropdown flat no-caps icon="download" label="Export" :disable="!planId || dirty" class="pf-plan-export">
                <q-list dense>
                  <q-item clickable v-close-popup :href="'/api/plans/' + planId + '/course'" tag="a">
                    <q-item-section avatar><q-icon name="watch" /></q-item-section>
                    <q-item-section>FIT-Course (Garmin)</q-item-section>
                  </q-item>
                  <q-item clickable v-close-popup :href="'/api/plans/' + planId + '/gpx'" tag="a">
                    <q-item-section avatar><q-icon name="description" /></q-item-section>
                    <q-item-section>GPX</q-item-section>
                  </q-item>
                </q-list>
              </q-btn-dropdown>
              <q-btn flat no-caps icon="ios_share" label="Teilen" :disable="!stats || !hasProfile && !routeCoords.length" @click="openShare" class="pf-plan-share" />
            </div>
            <div v-if="planId && dirty" class="pf-muted text-xs q-mt-xs">Export nach dem Speichern.</div>
          </div>
          <div v-if="narrow" class="row q-mt-sm"><q-btn flat no-caps icon="close" label="Planer schließen" @click="close" class="pf-nav-leave" /></div>
        </div>
      </div>
    </div>

    <!-- elevation profile -->
    <div class="pf-planner-profile" v-show="showProfile" :class="{ 'pf-planner-profile--closed': !profileOpen }">
      <div class="pf-planner-profile-head" @click="profileOpen = !profileOpen">
        <q-icon :name="profileOpen ? 'expand_more' : 'expand_less'" size="xs" />
        <span class="pf-filter-label">Höhenprofil</span>
        <span class="pf-muted text-xs">{{ profileInfo }}</span>
        <q-space />
        <q-btn v-if="profZoomed && profileOpen" flat dense no-caps size="sm" icon="zoom_out_map" label="Ganzes Profil"
               @click.stop="resetProfileZoom" class="pf-plan-prof-reset" />
        <span v-else-if="profileOpen && !narrow" class="pf-muted text-xs">Mausrad zoomt</span>
      </div>
      <div v-show="profileOpen" ref="chart" class="pf-planner-chart"></div>
      <div v-show="profileOpen" class="pf-planner-band">
        <i v-for="(b, k) in band" :key="k" :style="{ left: b.left + '%', width: b.width + '%', background: b.color }"></i>
      </div>
    </div>
  </div>`),

  components: { OverviewMap },

  props: {
    mapConfig: Object,
    cacheKey: String, // the overview's data cache (shared: the tours load from IndexedDB)
    viewPrefs: { type: Object, default: null },
    hiddenSources: { type: Array, default: () => [] },
    geocoder: { type: String, default: "photon" },
    stopWords: { type: Array, default: () => [] }, // Konto -> Einkehr: preferred places
    planId0: { type: Number, default: null },
    start: { type: Array, default: null }, // [lon, lat]
    end: { type: Array, default: null },
    loopStart: { type: Boolean, default: false },
    profile0: { type: String, default: null },
    template: { type: Object, default: null }, // {points: [[lon, lat]], loop, profile} from a tour
  },

  emits: ["close", "saved"],

  data() {
    return {
      profiles: [], profile: null, options: {}, wps: [], loop: false, legs: [], name: "", locating: null,
      shareOpen: false, shareOpts: loadShareOpts(), shareBusy: false, shareError: "", shareImage: null, shareCan: false, shareCopy: canCopy(), shareBases: [],
      shareDem: false, shareViewer: false, shareFull: false, shareToken: 0, shareTitle: "",
      plansOpen: false, plansList: [], plansBusy: false, plansQuery: "", plansSort: "date",
      planId: this.planId0, dirty: false, busy: false, saving: false, canUndo: false, canRedo: false,
      // workflow: "setup" = start/destination + suggestions (tab "Vorschlag"), "route" = the route
      // to refine by hand; a new plan starts with setting up, a saved one / a tour with the route
      menu: null, hint: "", toast: null, narrow: NARROW.matches, sheetOpen: false, coarse: COARSE.matches,
      tab: this.planId0 || this.template ? "route" : "suggest", stage: this.planId0 || this.template ? "route" : "setup",
      profileOpen: true, profileInfo: "", band: [], hasProfile: false, errors: [], badPoints: new Set(),
      paces: null, showTiles: true, avoidKnown: false,
      gen: { km: 20, ascent: null, direction: "egal", via: [], novelty: 0, tiles: "off", stops: 0, seed: 0, start: null, end: null },
      profZoomed: false, // the elevation profile is zoomed in
      speeds: loadSpeeds(), // the user's average speed per profile (m/s), set on the slider
      ...loadStopOpts(), // preferStops, useHours, tripDate, tripTime
      places: Object.freeze([]), placesBox: null, placesBusy: false, genStops: 0, stopsAll: false, // Einkehr of the shown results; the whole list // places to stop in the area (frozen: no reactivity)
      lenMax: scaleFor(20, LENGTH_SCALES), ascMax: ASCENT_SCALES[0],
      genRange: null, // [min, max] climbing of variants about as long as wished: what the area gives
      terrain: null, // the height-map search: {text, busy}
      genJob: null, genProgress: 0, genMessage: "", genResults: [], genHover: null, genPick: 0, rerolling: false, genOptions: null,
      ALT_COLORS: ["#2A78D6", "#EB6834", "#1BAF7A", "#E87BA4", "#1F5F99"],
      STOP_LEVELS, directions: DIRECTIONS,
    };
  },

  computed: {
    shownPlans() {
      const q = (this.plansQuery || "").trim().toLowerCase();
      const rows = this.plansList.filter((p) => !q || p.name.toLowerCase().includes(q));
      if (this.plansSort === "length") rows.sort((a, b) => (b.length_m || 0) - (a.length_m || 0));
      else if (this.plansSort === "name") rows.sort((a, b) => a.name.localeCompare(b.name, "de"));
      return rows; // the server lists the newest first
    },
    ascentPerKm() {
      return this.gen.ascent > 0 && this.gen.km > 0 ? Math.round(this.gen.ascent / this.gen.km) : null;
    },
    lenStep() { return lengthStep(this.lenMax); },
    sport() { return sportOf(this.currentProfile?.type); },
    speedOverride() { return this.speeds[this.profile] || null; },
    // m/s in motion: the user's, else what the pace model gives for this route
    speedNow() {
      if (this.speedOverride) return this.speedOverride;
      const r = this.route, t = this.autoDuration(r);
      return r.total > 0 && t > 0 ? r.total / t : (this.currentProfile?.speed || 15) / 3.6;
    },
    paceNow() { return speedToPace(this.speedNow); },
    speedLabel() { return this.sport === "foot" ? fmtPace(this.paceNow) : `${NUM.format(this.speedNow * 3.6)} km/h`; },
    ascStep() { return ascentStep(this.ascMax); },
    kmLabel() { return `${String(this.gen.km).replace(".", DEC)} km`; },
    currentProfile() { return this.profiles.find((p) => p.key === this.profile) || null; },
    // climbing on/off is a routing wish (tab "Route"); suggestions have their own climbing target
    elevationParam() { return this.currentProfile?.params.find((q) => q.var === "consider_elevation") || null; },
    profileParams() { return (this.currentProfile?.params || []).filter((q) => q.var !== "consider_elevation"); },
    setupDistance() {
      const a = this.gen.start, b = this.gen.end;
      if (!a || !b) return 0;
      const k = Math.cos((a[1] * Math.PI) / 180);
      return Math.hypot((b[0] - a[0]) * k, b[1] - a[1]) * 111320;
    },
    showProfile() { return this.stage === "route" && this.hasProfile && (!this.narrow || !this.sheetOpen); },
    route() { return routeProfile(this.legs); },
    stats() {
      const r = this.route;
      if (!this.legs.some((l) => l && l.ok)) return null;
      const total = r.total || 1;
      const surfaces = SURFACES.map((s) => ({ ...s, pct: Math.round((r.surfaces[s.key] / total) * 100) }))
        .filter((s) => s.pct > 0);
      return {
        length: fmtKm(r.total), ascent: `${Math.round(r.ascent)} m`, descent: `${Math.round(r.descent)} m`,
        duration: fmtDuration(this.duration(r)), durationNote: this.paceNote(),
        maxEle: r.maxEle != null ? `${Math.round(r.maxEle)} m` : "–",
        maxGrade: r.maxEle != null ? `${NUM.format(maxGrade(r))} %` : "–",
        surfaces, cycle: r.cycle > 100 ? fmtKm(r.cycle) : "",
        newPct: r.known != null && r.total > 0 ? Math.max(0, Math.round((1 - r.known / r.total) * 100)) : null,
        newTiles: r.known != null ? r.newTiles.size : null,
      };
    },
    // the direction points belong to setting up a suggestion: only then on the map
    // the shortest tour through start, direction points and destination (km, whole)
    lenMin() {
      if (!this.gen.start || (!this.gen.end && !this.gen.via.length)) return 1;
      return Math.max(1, Math.ceil(minLength(this.gen.start, this.gen.end, this.gen.via) / 1000));
    },
    placesWish() { return this.gen.stops > 0 ? JSON.stringify([this.gen.start, this.gen.end, this.gen.km, this.gen.via]) : ""; },
    pickedAlt() { return this.genResults[this.genPick] || this.genResults[0] || {}; },
    stopOptsKey() { return [this.preferStops, this.useHours, this.tripDate, this.tripTime, this.routeStopsOn].join("|"); },
    // places to stop along each suggestion / the route (the same rule as the search); with opening
    // hours: arrival along a suggestion linear (no profile yet), along the route as in the profile
    altStops() {
      if (!this.genStops) return []; // searched without Einkehr: no list of places under it
      const t0 = this.tripStart(), v = this.speedNow;
      return this.genResults.map((r) => placesOn(altCoords(r), this.places, this.genStops, {
        preferred: this.preferStops ? this.isPreferred : null,
        arrive: t0 ? (d) => new Date(t0.getTime() + (d / v) * 1000) : null,
        window: t0 ? [t0, new Date(t0.getTime() + ((r.length_m || 0) / v) * 1000)] : null,
      }));
    },
    stopWps() { return this.wps.filter((w) => w.stop); },
    routeNeedsPlaces() { return this.stage === "route" && this.routeStopsOn && !!this.stats && !this.placesCover && !this.placesBusy; },
    wantStops() { return stopsWanted(this.gen.stops, this.gen.km || 10, this.sport); },
    // the route's places to stop: all that fit the opening hours; with "Bevorzugte" the preferred
    // ones stand out and the others are dimmed (still there to pick); preferred ones first
    shownStops() {
      const rows = this.preferStops ? [...this.routeStops].sort((a, b) => b.pref - a.pref) : this.routeStops;
      return this.stopsAll ? rows : rows.slice(0, 8);
    },
    routeCoords() { return this.route.lon.map((x, k) => [x, this.route.lat[k]]); },
    routeStops() {
      if (!this.placesCover) return [];
      const t0 = this.tripStart();
      return placesOn(this.routeCoords, this.places, 0, {
        preferred: this.preferStops ? this.isPreferred : null,
        arrive: t0 ? (d) => new Date(t0.getTime() + (this.timeTo(d) ?? 0) * 1000) : null,
        window: this.tourWindow(),
      });
    },
    placesCover() {
      const b = this.placesBox, c = this.routeCoords;
      if (!b || c.length < 2) return false;
      const [w, s, e, n] = boundsOf(c);
      return w >= b[0] && s >= b[1] && e <= b[2] && n <= b[3];
    },
    summary() {
      const r = this.route;
      if (this.stage === "setup") {
        if (this.genJob) return this.gen.end ? tr("Strecken zum Ziel werden gesucht …") : tr("Rundtour wird gesucht …");
        if (this.genResults.length) return tr`${this.genResults.length} Vorschläge – einen wählen`;
        if (!this.gen.start) return this.coarse ? tr("Start: lange drücken – oder Kartenmitte") : tr("Start anklicken – oder Kartenmitte");
        return this.gen.end ? tr`Start → Ziel · ${fmtKm(this.setupDistance)} Luftlinie` : tr("Rundtour ab Start");
      }
      if (!this.stats) {
        if (this.busy) return tr("Route wird berechnet …");
        if (this.wps.length === 1) return this.loop ? tr("Start gesetzt") : this.coarse ? tr("Start gesetzt – Ziel: lange drücken") : tr("Start gesetzt – Ziel anklicken");
        if (this.wps.length && this.errors.length) return tr("Keine Route");
        return this.wps.length ? tr("Route wird berechnet …") : tr("Neue Route");
      }
      return `${fmtKm(r.total)} · ↑ ${Math.round(r.ascent)} m · ${fmtDuration(this.duration(r))}`;
    },
    canSave() { return this.wps.length >= 2 && !this.busy && this.legs.length && this.legs.every((l) => l && l.ok); },
  },

  watch: {
    menu(v) { if (v) this.menuOpenedAt = Date.now(); },
    stopOptsKey() {
      try {
        localStorage.setItem("pf-plan-stop-opts", JSON.stringify({ preferStops: this.preferStops, useHours: this.useHours, tripTime: this.tripTime,
                                                                   routeStopsOn: this.routeStopsOn }));
      } catch (e) { /* convenience only */ }
      this.drawStops();
      this.recheckLater();
    },
    // another pace: other arrival times at the places to stop
    speedOverride() { this.recheckLater(); },
    // "Einkehr unterwegs" on: the places along the route (again when the route leaves them)
    routeNeedsPlaces(v) { if (v) this.placesForRoute(); },
    shareOpts: { deep: true, handler() { this.shareOptsChanged(); } },
    // direction points / destination far out: the wished length grows with them
    lenMin(v) {
      if (this.gen.km < v) this.gen.km = v;
      if (this.lenMax < v) this.lenMax = scaleFor(v, LENGTH_SCALES, this.lenMax);
    },
    placesWish() { this.prefetchPlaces(); },
    legs() { this.drawRoute(); this.renderProfile(); this.drawTiles(); this.drawStops(); },
    // the sheet's dragged height is for this opening only; on a wide screen it is a side panel
    sheetOpen(v) { if (!v) this.unsizeSheet(); },
    narrow(v) { if (!v) this.unsizeSheet(); },
    wps() { this.drawMarkers(); },
    // the tabs follow the workflow; the map shows either the setup or the route, never both
    tab(v, old) {
      if (v === "suggest") {
        // coming from the route: its start / destination are the setup's (unless set up anew)
        if (old === "route" && this.wps.length) {
          this.gen.start = [this.wps[0].lon, this.wps[0].lat];
          this.gen.end = !this.loop && this.wps.length >= 2 ? [this.wps.at(-1).lon, this.wps.at(-1).lat] : null;
          this.setupDirty = false;
        }
        this.setStage("setup");
      } else if (v === "route") {
        // no suggestion taken: the route goes straight from start to destination
        if (this.gen.start && (!this.wps.length || (this.setupDirty && this.gen.end))) {
          const ends = [this.gen.start, ...(this.gen.end ? [this.gen.end] : [])].map(([lon, lat]) => ({ lon, lat }));
          this.snapshot();
          this.wps = ends;
          this.loop = !this.gen.end;
          this.afterChange();
          if (this.gen.end) this.say(tr("Direkt von Start zu Ziel – Punkte lassen sich ziehen und einfügen."), "info");
        }
        this.setupDirty = false;
        this.setStage("route");
      }
    },
  },

  async mounted() {
    this.undoStack = new UndoStack();
    this.legCache = new Map();
    this.markers = [];
    this.onNarrow = () => { this.narrow = NARROW.matches; };
    NARROW.addEventListener("change", this.onNarrow);
    this.onKey = (e) => this.key(e);
    window.addEventListener("keydown", this.onKey);
    // the map underneath closes its own things first (filter sheet, search) and says so
    this.onBack = (e) => { if (!e.defaultPrevented && this.back()) e.preventDefault(); };
    window.addEventListener("pf-back", this.onBack);
    this.onUnload = (e) => { if (this.dirty) { e.preventDefault(); e.returnValue = ""; } };
    window.addEventListener("beforeunload", this.onUnload);
    // a click elsewhere closes a menu - not the very click on the map that opened it
    this.onDocClick = () => {
      if (Date.now() - (this.pressedAt || 0) > 800 && Date.now() - (this.menuOpenedAt || 0) > 300) this.menu = null;
    };
    document.addEventListener("click", this.onDocClick);

    // the chart itself: it starts hidden on the phone (sheet open) and must follow when it shows
    this.resizeObserver = new ResizeObserver(() => { this.chart?.resize(); this.groupMarks(); });
    this.resizeObserver.observe(this.$el);
    this.resizeObserver.observe(this.$refs.chart);
    this.bindSheetSwipe();
    this.map = await this.baseMap; // the overview map underneath, loaded (its layers below ours)
    this.map.doubleClickZoom.disable();
    this.$el.pfMap = this.map; // for the browser smoke tests
    this.$el.pfBase = this.$refs.base;
    this.$el.pfPlanner = this;
    if (this.start) this.map.jumpTo({ center: this.start, zoom: 13 });
    this.addLayers();
    this.bindMap();
    this.offTheme = onThemeChange(() => { this.paintRoute(); this.renderProfile(); });

    api("GET", "/api/route/personal").then((d) => { this.paces = d.paces; }).catch(() => {});
    try {
      const prof = await api("GET", "/api/route/profiles");
      this.profiles = prof.profiles;
      const want = this.profile0 || this.template?.profile;
      this.setProfileQuiet(want && prof.profiles.some((p) => p.key === want) ? want : prof.profile);
    } catch (e) {
      this.say(tr`Profile nicht ladbar: ${e.message}`, "bad");
    }
    this.setStage(this.stage);
    if (this.planId) {
      await this.loadPlan(this.planId);
    } else if (this.template?.points?.length >= 2) {
      this.wps = this.template.points.map(([lon, lat]) => ({ lon, lat }));
      this.loop = !!this.template.loop;
      const lons = this.wps.map((w) => w.lon), lats = this.wps.map((w) => w.lat);
      this.map.fitBounds([[Math.min(...lons), Math.min(...lats)], [Math.max(...lons), Math.max(...lats)]], { padding: 60, duration: 0 });
      this.dirty = true;
      this.recompute();
    } else if (this.start || this.end) {
      // "Route von / nach hier", "Rundtour von hier": the setup's start / destination
      this.gen.start = this.start ? [...this.start] : null;
      this.gen.end = this.end && !this.loopStart ? [...this.end] : null;
      if (!this.start) this.map.jumpTo({ center: this.end, zoom: 13 });
    }
    this.drawMarkers();
  },

  unmounted() {
    NARROW.removeEventListener("change", this.onNarrow);
    window.removeEventListener("keydown", this.onKey);
    window.removeEventListener("pf-back", this.onBack);
    window.removeEventListener("beforeunload", this.onUnload);
    document.removeEventListener("click", this.onDocClick);
    this.offTheme?.();
    this.resizeObserver?.disconnect();
    this.markers.forEach((m) => m.remove());
    this.chart?.dispose(); // the map belongs to the overview map underneath
  },

  created() {
    this.baseMap = new Promise((resolve) => { this.resolveBase = resolve; });
  },

  methods: {
    // ---------------------------------------------------------------- map layers
    onBaseReady(map) { this.resolveBase(map); },

    addLayers() {
      const width = (extra = 0) => ["interpolate", ["linear"], ["zoom"], 8, 2.5 + extra, 15, 5.5 + extra];
      this.map.addSource("plan", { type: "geojson", data: EMPTY });
      this.map.addSource("plan-cursor", { type: "geojson", data: EMPTY });
      this.map.addSource("plan-tiles", { type: "geojson", data: EMPTY });
      this.map.addSource("plan-alts", { type: "geojson", data: EMPTY });
      this.map.addSource("plan-region", { type: "geojson", data: EMPTY });
      this.map.addSource("plan-cands", { type: "geojson", data: EMPTY });
      // explorer tiles the route would add (below the route)
      this.map.addLayer({ id: "plan-tiles-fill", type: "fill", source: "plan-tiles", paint: { "fill-color": "#EDA100", "fill-opacity": 0.18 } });
      this.map.addLayer({ id: "plan-tiles-line", type: "line", source: "plan-tiles", paint: { "line-color": "#EDA100", "line-width": 1, "line-opacity": 0.7 } });
      // height-map search: the string's reach and the shapes tried / kept
      this.map.addLayer({ id: "plan-region", type: "line", source: "plan-region",
        paint: { "line-color": "#1f2937", "line-width": 1.5, "line-opacity": 0.6, "line-dasharray": [2, 2] } });
      this.map.addLayer({ id: "plan-cands", type: "line", source: "plan-cands",
        layout: { "line-cap": "round", "line-join": "round",
                  "line-sort-key": ["match", ["get", "kind"], "best", 3, "good", 2, 1] },
        paint: {
          "line-color": ["match", ["get", "kind"], "best", "#1C4D34", "good", "#2E8B57", "#4B5563"],
          "line-width": ["match", ["get", "kind"], "best", 2.2, "good", 1.1, 0.8],
          "line-opacity": ["match", ["get", "kind"], "best", 0.95, "good", 0.6, "faded", 0.08, 0.22],
        } });
      // the best shapes growing from their rough first form into the final one (own source:
      // only these few lines change per frame)
      this.map.addSource("plan-morph", { type: "geojson", data: EMPTY });
      this.map.addLayer({ id: "plan-morph", type: "line", source: "plan-morph",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": "#1C4D34", "line-width": 2.6, "line-opacity": 0.95 } });
      // generator alternatives: muted, the hovered one stronger
      // the hovered one on top of the others (sort key: higher draws later)
      this.map.addLayer({ id: "plan-alts", type: "line", source: "plan-alts",
        layout: { "line-cap": "round", "line-join": "round", "line-sort-key": ["case", ["get", "hover"], 1, 0] },
        paint: { "line-color": ["get", "color"], "line-width": ["case", ["get", "hover"], 6, 3.5],
                 "line-opacity": ["case", ["get", "hover"], 1, ["get", "dim"], 0.3, 0.6] } });
      // hovering a suggestion on the map highlights it here and in the list
      this.map.on("mousemove", "plan-alts", (e) => {
        const k = e.features?.[0]?.properties.k;
        if (k != null && k !== this.genHover) { this.genHover = k; this.drawAlternatives(); }
        this.map.getCanvas().style.cursor = "pointer";
      });
      this.map.on("mouseleave", "plan-alts", () => {
        this.genHover = null;
        this.drawAlternatives();
        this.map.getCanvas().style.cursor = "";
      });
      this.map.on("click", "plan-alts", (e) => {
        const f = e.features?.[0];
        if (!f) return;
        e.preventDefault();
        if (this.narrow) this.pickAlt(f.properties.k, false); else this.adopt(f.properties.k);
      });
      this.map.addLayer({ id: "plan-casing", type: "line", source: "plan", filter: ["==", ["get", "state"], "ok"],
        layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-width": width(3) } });
      this.map.addLayer({ id: "plan-line", type: "line", source: "plan", filter: ["==", ["get", "state"], "ok"],
        layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-width": width() } });
      // dasharray is not data-driven: own layers for pending/straight and failed legs
      this.map.addLayer({ id: "plan-pending", type: "line", source: "plan", filter: ["in", ["get", "state"], ["literal", ["pending", "straight"]]],
        paint: { "line-width": width(-0.5), "line-dasharray": [1.5, 1.5] } });
      this.map.addLayer({ id: "plan-error", type: "line", source: "plan", filter: ["==", ["get", "state"], "error"],
        paint: { "line-width": width(-0.5), "line-color": "#E34948", "line-dasharray": [1, 1.5] } });
      // wide invisible line: easier to hit (more on touch)
      this.map.addLayer({ id: "plan-hit", type: "line", source: "plan", paint: { "line-width": COARSE.matches ? 28 : 16, "line-opacity": 0 } });
      this.map.addLayer({ id: "plan-cursor", type: "circle", source: "plan-cursor",
        paint: { "circle-radius": 6, "circle-color": "#fff", "circle-stroke-width": 3, "circle-stroke-color": "#1f2937" } });
      // places to stop: small dots in the area, those along the shown line bigger, breaks filled
      this.map.addSource("plan-stops", { type: "geojson", data: EMPTY });
      this.map.addLayer({ id: "plan-stops", type: "circle", source: "plan-stops",
        layout: { "circle-sort-key": ["case", ["get", "brk"], 2, ["get", "on"], 1, 0] },
        paint: {
          "circle-radius": ["case", ["get", "brk"], 7, ["get", "on"], 6, 3.5],
          // breaks / waypoints filled, preferred ones filled light, the rest white; dimmed: not preferred
          "circle-color": ["case", ["get", "brk"], STOP_COLOR, ["get", "pref"], "#F4C989", "#ffffff"],
          "circle-stroke-color": ["case", ["get", "brk"], "#ffffff", STOP_COLOR],
          "circle-stroke-width": ["case", ["get", "on"], 2.5, 1.5],
          "circle-opacity": ["case", ["get", "dim"], 0.35, ["get", "on"], 1, 0.75],
          "circle-stroke-opacity": ["case", ["get", "dim"], 0.35, 1],
        } });
      this.map.on("click", "plan-stops", (e) => {
        const f = e.features?.[0];
        if (!f) return;
        e.preventDefault();
        this.placePopup(f.properties.i);
      });
      this.map.on("mouseenter", "plan-stops", () => { this.map.getCanvas().style.cursor = "pointer"; });
      this.map.on("mouseleave", "plan-stops", () => { this.map.getCanvas().style.cursor = ""; });
      this.paintRoute();
    },

    paintRoute() {
      if (!this.map?.getLayer("plan-line")) return;
      const p = palette();
      const dark = darkBasemap(this.mapConfig);
      this.map.setPaintProperty("plan-casing", "line-color", dark ? "#12110E" : "#ffffff");
      this.map.setPaintProperty("plan-line", "line-color", p.accent);
      this.map.setPaintProperty("plan-pending", "line-color", p.accent);
    },

    drawRoute() {
      const src = this.map?.getSource("plan");
      if (!src) return;
      const pairs = legPairs(this.wps, this.loop);
      const features = pairs.map((pair, i) => {
        const leg = this.legs[i];
        let state = "pending", coords = [pair[0], pair[1]];
        if (leg && leg.ok) { state = leg.straight ? "straight" : "ok"; coords = leg.coords.map((c) => [c[0], c[1]]); }
        else if (leg && !leg.ok) state = "error";
        return { type: "Feature", properties: { leg: i, state }, geometry: { type: "LineString", coordinates: coords } };
      });
      src.setData({ type: "FeatureCollection", features });
    },

    drawTiles() {
      const src = this.map?.getSource("plan-tiles");
      if (!src) return;
      const keys = this.showTiles ? [...this.route.newTiles] : [];
      src.setData({ type: "FeatureCollection", features: keys.map((k) => {
        const [w, s, e, n] = tileBounds(tileX(k), tileY(k));
        return { type: "Feature", properties: {}, geometry: { type: "Polygon", coordinates: [[[w, s], [e, s], [e, n], [w, n], [w, s]]] } };
      }) });
    },
    toggleTiles() { this.showTiles = !this.showTiles; this.drawTiles(); },

    fmtKm,

    // ---------------------------------------------------------------- generator
    setAvoidKnown(v) { this.snapshot(); this.avoidKnown = v; this.afterChange(); },

    // the area a suggestion can reach (start, direction points, destination, wished length)
    reach(start, end) {
      return stringRegion(start, end, (this.gen.km || 10) * 1000, DETOUR, 72, SPREAD, this.gen.via);
    },
    // a place from the search: start, destination or Zwischenziel - in the setup of a suggestion
    // or in the route itself
    onPlanPlace({ which, lon, lat }) {
      const ll = [lon, lat];
      if (this.stage === "setup") {
        if (which === "via") {
          if (this.gen.via.length >= 3) { this.say(tr("Höchstens 3 Zwischenziele"), "warning"); return; }
          this.gen.via.push(ll);
          this.drawGenVia();
        } else this.setSetup(which, ll);
        return;
      }
      this.menu = { lngLat: ll };
      if (which === "start") this.startHere();
      else if (which === "end") this.endHere();
      else if (this.wps.length >= 2) this.viaHere();
      else this.appendHere();
    },
    // long press / right click: a direction point there (at most 3)
    viaPointHere() {
      const ll = this.menu.lngLat;
      this.menu = null;
      if (this.gen.via.length >= 3) return;
      this.gen.via.push([ll[0], ll[1]]);
      this.drawGenVia();
    },
    clearVia() {
      this.gen.via = [];
      this.drawGenVia();
    },
    // "Ändern" on the suggestions bar: the settings come up in full; the suggestions and the
    // direction points stay until a new search starts
    editSuggestions() {
      this.tab = "suggest";
      this.sheetOpen = true;
      this.$nextTick(() => {
        const panel = this.$refs.panel;
        if (!panel || !this.narrow) return;
        panel.style.maxHeight = "none";
        panel.style.height = `${Math.round(this.$el.clientHeight * 0.86)}px`; // the pill stays clear above
      });
    },

    // ---------------------------------------------------------------- workflow stage
    setStage(stage) {
      this.stage = stage;
      if (!this.map?.getLayer("plan-line")) return;
      const route = stage === "route";
      for (const id of ["plan-tiles-fill", "plan-tiles-line", "plan-casing", "plan-line", "plan-pending", "plan-error", "plan-hit", "plan-cursor"]) {
        this.map.setLayoutProperty(id, "visibility", route ? "visible" : "none");
      }
      this.map.setLayoutProperty("plan-alts", "visibility", route ? "none" : "visible");
      if (route) { this.genToken = (this.genToken || 0) + 1; this.clearTerrain(); }
      this.menu = null;
      this.drawStops();
      this.drawGenVia();
      this.drawMarkers();
    },

    // let go of a slider: its scale follows the value (grows at the top, shrinks far down)
    // the release can land anywhere (the pointer moved on while dragging): listen on the page
    armRescale(which) {
      const done = () => {
        document.removeEventListener("pointerup", done, true);
        document.removeEventListener("touchend", done, true);
        this.rescale(which);
      };
      document.addEventListener("pointerup", done, true);
      document.addEventListener("touchend", done, true);
    },
    rescale(which) {
      // after the slider's own release handling (the value lands first); once per release
      clearTimeout(this.rescaleTimer);
      this.rescaleTimer = setTimeout(() => {
        if (which === "km") this.lenMax = scaleFor(this.gen.km, LENGTH_SCALES, this.lenMax);
        else this.ascMax = scaleFor(this.gen.ascent || 0, ASCENT_SCALES, this.ascMax);
      }, 60);
    },

    setSetup(which, ll) {
      this.gen[which] = ll ? [ll[0], ll[1]] : null;
      this.setupDirty = true;
      if (this.genJob || this.terrain) this.cancelGenerate(); // searching for the old start / destination
      if (this.genResults.length) this.dropAlternatives(); // they belong to the old start / destination
      this.drawMarkers();
    },
    setupHere(which) {
      const ll = this.menu.lngLat;
      this.menu = null;
      this.setSetup(which, ll);
    },

    drawSetupMarkers() {
      const ends = [["start", this.gen.start, "flag", "pf-dot-start"], ["end", this.gen.end, "sports_score", "pf-dot-end"]];
      return ends.filter(([, ll]) => ll).map(([which, ll, icon, cls]) => {
        const el = document.createElement("div");
        el.className = `pf-plan-marker pf-plan-setup-marker ${cls}`;
        el.dataset.which = which;
        el.innerHTML = `<span class="material-icons">${icon}</span>`;
        el.title = which === "start" ? tr("Start (ziehen verschiebt)") : tr("Ziel (ziehen verschiebt)");
        const m = new maplibregl.Marker({ element: el, draggable: true, anchor: "center" }).setLngLat(ll).addTo(this.map);
        m.on("dragstart", () => { this.menu = null; this.dragging = true; el.classList.add("pf-plan-marker--drag"); });
        m.on("dragend", () => {
          el.classList.remove("pf-plan-marker--drag");
          setTimeout(() => { this.dragging = false; }, 50);
          const p = m.getLngLat();
          setTimeout(() => this.setSetup(which, [p.lng, p.lat]), 0); // not inside MapLibre's own mouseup
        });
        el.addEventListener("click", (e) => e.stopPropagation());
        return m;
      });
    },

    drawGenVia() {
      (this.viaMarkers || []).forEach((m) => m.remove());
      if (this.stage !== "setup") { this.viaMarkers = []; return; }
      this.viaMarkers = this.gen.via.map(([lon, lat], k) => {
        const el = document.createElement("div");
        el.className = "pf-plan-gen-pin";
        el.innerHTML = '<span class="material-icons">navigation</span>';
        el.title = tr`Zwischenziel ${k + 1} (ziehen verschiebt, anklicken entfernt)`;
        let moved = false;
        el.addEventListener("click", (e) => {
          e.stopPropagation();
          if (moved) { moved = false; return; }
          this.gen.via.splice(k, 1);
          this.drawGenVia();
        });
        const m = new maplibregl.Marker({ element: el, draggable: true }).setLngLat([lon, lat]).addTo(this.map);
        m.on("dragstart", () => { moved = true; });
        m.on("dragend", () => {
          const ll = m.getLngLat();
          // after MapLibre's own mouseup (rebuilding markers inside it breaks it)
          setTimeout(() => { this.gen.via.splice(k, 1, [ll.lng, ll.lat]); this.drawGenVia(); }, 0);
        });
        return m;
      });
    },

    reroll() {
      this.rerolling = true;
      this.generate(true);
    },

    // any unexpected error of a search shows up instead of the button silently doing nothing
    async generate(reroll = false) {
      try {
        await this.runGenerate(reroll);
      } catch (e) {
        console.error("Suggestion search failed", e);
        this.genJob = null;
        this.rerolling = false;
        this.clearTerrain();
        this.say(tr`Vorschlag fehlgeschlagen: ${e.message || e}`, "bad", 8000);
      }
    },
    async runGenerate(reroll) {
      if (reroll) this.gen.seed += 1;
      else this.rerolling = false;
      // the same search again (e.g. back from "Route"): new variants, not the cached ones -
      // identical inputs would bring the same suggestions back at once
      const wish = JSON.stringify([this.profile, this.options, this.gen.start, this.gen.end, this.gen.km, this.gen.ascent,
                                   this.gen.direction, this.gen.via, this.gen.novelty, this.gen.tiles, this.gen.stops, this.gen.seed]);
      if (!reroll && wish === this.lastWish) this.gen.seed += 1;
      this.lastWish = JSON.stringify([this.profile, this.options, this.gen.start, this.gen.end, this.gen.km, this.gen.ascent,
                                      this.gen.direction, this.gen.via, this.gen.novelty, this.gen.tiles, this.gen.stops, this.gen.seed]);
      this.genOptions = null;
      const c = this.map.getCenter();
      if (!this.gen.start) this.setSetup("start", [c.lng, c.lat]); // the map centre, shown as the start
      const start = [...this.gen.start];
      // with a destination: A -> B with the wished length, else a round trip
      const end = this.gen.end ? [...this.gen.end] : null;
      this.genEnd = end;
      this.genResults = [];
      this.drawAlternatives();
      this.genMessage = "";
      this.hint = "";
      const token = (this.genToken = (this.genToken || 0) + 1);
      if (this.narrow) this.sheetOpen = false;
      await this.$nextTick();
      const region = this.reach(start, end);
      // the search is shown on the map (height map, places to stop): the whole reach first;
      // a plain search only keeps the start in view - the results bring the map to them
      // the search is shown on the map: the whole reach first, the results then bring the map to them
      this.showArea(region.bbox, { zoomIn: true, top: 130 });
      let want = 0;
      if (this.gen.stops > 0) { // places to stop in the area the string reaches
        this.terrain = { busy: true, text: tr("Einkehrmöglichkeiten suchen …") };
        try {
          await this.loadPlaces(region.bbox);
          want = this.wantStops;
        } catch (e) {
          this.say(tr`Einkehr: ${e.message}`, "warning", 5000);
        }
        if (token !== this.genToken) return;
        this.terrain = null;
      }
      let found = null;
      try {
        found = await this.terrainSeeds(start, end, token, want);
      } catch (e) {
        console.warn("Height-map search failed, searching blind", e);
        this.clearTerrain();
      }
      if (token !== this.genToken) return; // a newer search started meanwhile
      try {
        const r = await api("POST", "/api/route/generate", {
          profile: this.profile, options: this.options, start, end, length_m: (this.gen.km || 10) * 1000,
          ascent: this.gen.ascent > 0 ? this.gen.ascent : "any", // empty: whatever the area gives
          direction: this.gen.direction === "egal" ? null : this.gen.direction,
          via: this.gen.via, novelty: this.gen.novelty, tiles: this.gen.tiles, seed: this.gen.seed,
          // a climbing wish is what the user asks for: it may cost a little length
          priority: this.gen.ascent > 0 ? "ascent" : "length",
          seeds: found?.seeds || [],
          // breaks wished, the places to count them and those the shapes were built around
          want_stops: want, stops: want ? (found ? this.searchStops : this.stopPool()).slice(0, 3000).map((p) => [p[0], p[1]]) : [],
          pins: found?.pins || [],
        });
        if (this.terrain) this.terrain = { ...this.terrain, busy: true, text: tr`${this.terrain.found} · auf Wege legen …` };
        this.genJob = r.job;
        this.genStart = start;
        this.genStops = want;
        this.pollGenerate(r.job);
      } catch (e) {
        this.genMessage = e.message;
        this.clearTerrain();
      }
    },

    // ---------------------------------------------------------------- height-map search
    // With a climbing wish and an elevation model: zoom to the area the "string" reaches, read
    // the elevation tiles the map uses for 3D, try thousands of shapes on them (pathifier_hills)
    // and show it - relief (valleys blue, hills red), the string's reach, the shapes tried, the
    // best ones kept. Only those go to the server as via points; it lays them onto real ways.
    // Places to stop work the same way (also without a height map): shapes through them.
    async terrainSeeds(start, end, token, want = 0) {
      const dem = this.mapConfig?.dem;
      // always: shapes of exactly the wished length through start, direction points and
      // destination (+ height map with a climbing wish, + places to stop) - the server lays
      // them onto ways instead of guessing blindly (long A -> B searches hung on that)
      const climb = this.gen.ascent > 0 && !!dem;
      const length = (this.gen.km || 10) * 1000;
      const region = this.reach(start, end);
      let grid = null;
      if (climb) {
        this.terrain = { busy: true, text: tr("Gelände lesen …") };
        grid = await loadHeightGrid(dem, region.bbox);
        if (token !== this.genToken) return null;
        // no elevation data: the shapes still fit length and points
      }
      this.terrain = { busy: true, text: grid ? tr("Formen auf dem Höhenmodell prüfen …") : tr("Formen mit Einkehr prüfen …") };
      await new Promise((r) => requestAnimationFrame(() => setTimeout(r, 0))); // let the text show
      const direction = COMPASS[this.gen.direction] ?? null; // "egal": any
      const run = (list) => searchShapes(grid, { start, end, length, ascent: grid ? this.gen.ascent : 0, via: this.gen.via,
                                                 seed: this.gen.seed + 1, stops: list.map((p) => [p[0], p[1]]), wantStops: want, direction });
      // places to stop: the preferred ones first; the others only if those do not give the breaks
      const pool = want ? this.stopPool() : [];
      const preferred = want && this.preferStops ? pool.filter(this.isPreferred) : pool;
      let res = run(preferred);
      this.searchStops = preferred;
      if (want && preferred.length < pool.length && (res.best[0]?.stops ?? 0) < want) {
        const all = run(pool);
        if ((all.best[0]?.stops ?? 0) > (res.best[0]?.stops ?? 0)) { res = all; this.searchStops = pool; }
      }
      if (token !== this.genToken) return null;
      const parts = [res.tried ? tr`${res.tried.toLocaleString(LOCALE)} Formen` : tr("Keine Form passt in die Länge – der Server sucht trotzdem")];
      if (grid && res.tried) parts.push(tr`Gelände ${res.range[0]}–${res.range[1]} hm`);
      if (want) {
        const pref = this.preferStops ? tr` (${pool.filter(this.isPreferred).length} bevorzugt)` : "";
        parts.push(tr`${pool.length} Einkehrmöglichkeiten${pref}`);
      }
      const found = parts.join(" · ");
      this.terrain = { busy: false, text: found, found };
      this.drawStops();
      // drawn while the server lays the shapes onto ways (no waiting for the animation)
      this.drawTerrain(grid, region, res, token).catch((e) => console.warn("Drawing the search failed", e));
      return res;
    },

    // colours over the height range inside the string's reach (valleys blue, hills red)
    async drawRelief(grid, region, token) {
      const map = this.map;
      await addDem(map, this.mapConfig.dem); // the same source as relief / 3D
      if (token !== this.genToken) return;
      let lo = Infinity, hi = -Infinity;
      const [w, s, e, n] = region.bbox;
      for (let k = 0; k <= 24; k++) for (let j = 0; j <= 24; j++) {
        const v = grid.at(w + ((e - w) * k) / 24, s + ((n - s) * j) / 24);
        if (v === v) { lo = Math.min(lo, v); hi = Math.max(hi, v); }
      }
      if (!(hi > lo)) hi = lo + 1;
      const stops = RELIEF.flatMap((c, i) => [lo + ((hi - lo) * i) / (RELIEF.length - 1), c]);
      if (!map.getLayer("plan-relief") && map.getSource("dem-relief")) {
        const before = map.getLayer("tracks-casing") ? "tracks-casing" : "plan-tiles-fill";
        map.addLayer({ id: "plan-relief", type: "color-relief", source: "dem-relief",
          paint: { "color-relief-opacity": 0.5 } }, before);
      }
      if (map.getLayer("plan-relief")) {
        map.setPaintProperty("plan-relief", "color-relief-color", ["interpolate", ["linear"], ["elevation"], ...stops]);
        map.setLayoutProperty("plan-relief", "visibility", "visible");
      }
    },

    async drawTerrain(grid, region, res, token) {
      const map = this.map;
      if (grid) await this.drawRelief(grid, region, token);
      if (token !== this.genToken) return;
      map.getSource("plan-region")?.setData({ type: "FeatureCollection", features: [
        { type: "Feature", properties: {}, geometry: { type: "MultiLineString", coordinates: region.arcs } }] });
      // the shapes tried (a sample, worst first) pour in, then the best ones grow from their
      // rough first form into the final one - wrapping around the hills (or through the inns)
      const line = (sh, kind) => ({ type: "Feature", properties: { kind },
        geometry: { type: "LineString", coordinates: sh.pts } });
      const fc = (features) => ({ type: "FeatureCollection", features });
      const tried = res.shapes.map((sh) => line(sh, sh.err < 0.15 ? "good" : "tried"));
      const faded = tried.map((f) => ({ ...f, properties: { kind: "faded" } }));
      const top = res.best.slice(0, 8);
      const rest = res.best.slice(8).map((sh) => line(sh, "good"));
      const final = top.map((sh) => line(sh, "best"));
      const src = map.getSource("plan-cands"), morph = map.getSource("plan-morph");
      if (!src || !morph) return;
      const alive = () => token === this.genToken && !!this.terrain;
      if (REDUCED.matches) { src.setData(fc([...tried, ...rest, ...final])); return; }
      const batches = 24;
      for (let b = 1; b <= batches; b++) {
        if (!alive()) return;
        src.setData(fc(tried.slice(0, Math.ceil((tried.length * b) / batches))));
        await new Promise((r) => setTimeout(r, 45));
      }
      if (!alive()) return;
      src.setData(fc([...faded, ...rest])); // the tried ones step back, the kept ones stay
      const N = 72;
      const paths = top.map((sh) => [resample(sh.from || sh.pts, N), resample(sh.pts, N)]);
      const t0 = performance.now(), dur = 1500;
      await new Promise((done) => {
        const step = (now) => {
          if (!alive()) { morph.setData(EMPTY); done(); return; }
          const t = Math.max(0, Math.min(1, (now - t0) / dur));
          const e = t < 0.5 ? 2 * t * t : 1 - (-2 * t + 2) ** 2 / 2; // ease in-out
          morph.setData(fc(paths.map(([a, b]) => ({ type: "Feature", properties: {},
            geometry: { type: "LineString", coordinates: a.map((p, k) => [p[0] + (b[k][0] - p[0]) * e, p[1] + (b[k][1] - p[1]) * e]) } }))));
          if (t < 1) requestAnimationFrame(step); else done();
        };
        requestAnimationFrame(step);
      });
      if (!alive()) return;
      morph.setData(EMPTY);
      src.setData(fc([...faded, ...rest, ...final]));
    },

    clearTerrain() {
      this.terrain = null;
      const map = this.map;
      if (!map) return;
      if (map.getLayer("plan-relief")) map.setLayoutProperty("plan-relief", "visibility", "none");
      map.getSource("plan-region")?.setData(EMPTY);
      map.getSource("plan-cands")?.setData(EMPTY);
      map.getSource("plan-morph")?.setData(EMPTY);
      this.drawStops();
    },

    async pollGenerate(job) {
      while (this.genJob === job) {
        await new Promise((r) => setTimeout(r, 500));
        let d;
        try { d = await api("GET", `/api/route/generate/${job}`); } catch (e) { this.genMessage = e.message; break; }
        if (this.genJob !== job) return;
        this.genProgress = d.progress;
        this.genMessage = d.error || d.message;
        if (d.done) {
          this.genResults = d.results || [];
          this.genOptions = d.options || null;
          this.genRange = d.ascent_range || null;
          this.genPick = 0;
          this.clearTerrain(); // the suggestions take over the map
          this.genMessage = d.error || (this.genResults.length
            ? (this.narrow ? tr("Vorschläge über der Karte durchblättern.") : tr("Antippen übernimmt eine Runde.")) : d.message);
          // phone: close the sheet, the suggestions bar over the map takes over
          if (this.narrow && this.genResults.length) this.sheetOpen = false;
          this.drawAlternatives(true);
          break;
        }
      }
      if (this.genJob === job) {
        this.genJob = null;
        this.rerolling = false;
      }
    },

    async cancelGenerate() {
      const job = this.genJob;
      this.genJob = null;
      this.genToken = (this.genToken || 0) + 1; // a height-map search still running: drop it
      this.clearTerrain();
      this.rerolling = false;
      this.genMessage = tr("Abgebrochen");
      if (job) try { await api("DELETE", `/api/route/generate/${job}`); } catch (e) { /* gone already */ }
    },

    drawAlternatives(fit = false) {
      const src = this.map?.getSource("plan-alts");
      if (!src) return;
      const features = this.genResults.map((r, k) => {
        const hot = this.genHover ?? (this.narrow ? this.genPick : null);
        const hover = hot === k;
        return { type: "Feature", properties: { k, color: this.ALT_COLORS[k % this.ALT_COLORS.length], hover,
                                                dim: hot != null && !hover },
                 geometry: { type: "LineString", coordinates: altCoords(r) } };
      });
      features.sort((a, b) => a.properties.hover - b.properties.hover); // hovered last = on top
      src.setData({ type: "FeatureCollection", features });
      // new results: once onto all of them (also zooming in); flipping later never zooms in
      if (fit && features.length) this.showArea(boundsOf(features.flatMap((f) => f.geometry.coordinates)), { zoomIn: true });
      this.drawStops();
    },

    // ---------------------------------------------------------------- places to stop (Einkehr)
    // the places in bbox: nothing to do when loaded already, waits for a load of it running
    loadPlaces(bbox) {
      const covers = (b) => b && b[0] <= bbox[0] && b[1] <= bbox[1] && b[2] >= bbox[2] && b[3] >= bbox[3];
      if (covers(this.placesBox)) return Promise.resolve();
      if (covers(this.placesLoading?.bbox)) return this.placesLoading.promise;
      const promise = api("GET", `/api/route/stops?bbox=${bbox.map((v) => v.toFixed(4)).join(",")}`).then((d) => {
        this.places = Object.freeze(d.stops.map((p) => Object.freeze(p)));
        this.placesBox = bbox;
      });
      this.placesLoading = { bbox, promise };
      promise.finally(() => { if (this.placesLoading?.promise === promise) this.placesLoading = null; }).catch(() => {});
      return promise;
    },
    // Einkehr wished and a start set: load the places already while the wish is set up
    // (Overpass can take a while for a new area) - the search then finds them ready
    prefetchPlaces() {
      clearTimeout(this.prefetchTimer);
      if (!(this.gen.stops > 0) || !this.gen.start || this.stage !== "setup") return;
      this.prefetchTimer = setTimeout(() => {
        const region = this.reach(this.gen.start, this.gen.end);
        this.loadPlaces(region.bbox).catch(() => {}); // the search says it if it fails again
      }, 700);
    },
    // a saved / hand-made route: the places near it (on demand - the area goes to OSM)
    async placesForRoute() {
      const [w, s, e, n] = boundsOf(this.routeCoords);
      const m = 0.003; // a little around it (~300 m)
      this.placesBusy = true;
      try {
        await this.loadPlaces([w - m, s - m, e + m, n + m]);
        this.drawStops();
      } catch (err) {
        this.say(tr`Einkehr: ${err.message}`, "warning", 5000);
      } finally {
        this.placesBusy = false;
      }
    },
    // the dots: all places in the area, those along the shown line (route or suggestion) bigger
    drawStops() {
      const src = this.map?.getSource("plan-stops");
      if (!src) return;
      let along = [];
      let show = false;
      if (this.stage === "route") {
        // the route's places: only when switched on, only those that fit the opening hours
        show = this.routeStopsOn && this.placesCover;
        along = this.routeStops;
      } else if ((this.genResults.length && this.genStops) || (this.terrain && this.gen.stops > 0)) {
        show = true;
        const k = this.genHover ?? (this.narrow || this.genResults.length ? this.genPick : null);
        along = (k != null && this.altStops[k]) || [];
      }
      if (!show || !this.places.length) { src.setData(EMPTY); return; }
      const on = new Map(along.map((p) => [p.i, p.brk]));
      const win = this.useHours ? this.tourWindow() : null;
      const route = this.stage === "route";
      const features = [];
      this.places.forEach((p, i) => {
        if (win && !on.has(i) && openWithin(p[4], win[0], win[1]) === false) return; // closed the whole tour
        const pref = this.preferStops && this.isPreferred(p);
        const name = p[2] || (STOP_KINDS[p[3]] || STOP_KINDS.inn)[0];
        const brk = route ? this.stopWpIndex({ i, name }) >= 0 : !!on.get(i);
        features.push({ type: "Feature", geometry: { type: "Point", coordinates: [p[0], p[1]] },
                        properties: { i, on: on.has(i), brk, pref, dim: this.preferStops && !pref && !brk } });
      });
      src.setData({ type: "FeatureCollection", features });
    },
    // a popup with name, kind, opening hours and links (pathifier_stops.js: OSM text as text)
    placePopup(i) {
      const p = this.places[i];
      if (p) this.popup = showPopup(this.map, p, this.popup, this.isPreferred(p));
    },
    showPlace(i) {
      const p = this.places[i];
      if (!p) return;
      if (this.narrow) this.sheetOpen = false;
      this.showArea([p[0], p[1], p[0], p[1]]);
      this.placePopup(i);
    },
    // under a suggestion: the breaks it was built for, the other places only counted
    stopLine(list) {
      const brk = list.filter((p) => p.brk);
      const shown = brk.length ? brk : list;
      const more = list.length - shown.length;
      return shown.map((p) => `${p.name} (km ${p.km}${p.at ? ` · ${p.at}` : ""})`).join(" · ") + (more ? tr` · +${more} weitere` : "");
    },

    // Make a bbox visible without the map jumping around: only pans / zooms out if needed,
    // zooms in only when asked (the start of a search). Padding keeps it clear of the bars.
    showArea(bbox, { zoomIn = false, top = null } = {}) {
      const map = this.map;
      if (!map || !bbox) return;
      const pad = this.narrow ? { top: top ?? 190, bottom: 90, left: 20, right: 60 } : { top: 70, bottom: 70, left: 380, right: 70 }; // the panel covers the left
      const el = map.getContainer(), w = el.clientWidth, h = el.clientHeight;
      const [x0, y0, x1, y1] = bbox;
      const inside = [[x0, y0], [x1, y1], [x0, y1], [x1, y0]].every((ll) => {
        const p = map.project(ll);
        return p.x >= pad.left && p.x <= w - pad.right && p.y >= pad.top && p.y <= h - pad.bottom;
      });
      if (inside && !zoomIn) return;
      const cam = map.cameraForBounds([[x0, y0], [x1, y1]], { padding: pad, maxZoom: 15 });
      if (!cam) return;
      const zoom = zoomIn ? cam.zoom : Math.min(cam.zoom, map.getZoom());
      const opts = { center: cam.center, zoom, bearing: map.getBearing() };
      // a jump on the phone: an animation there got cancelled by the sheet closing
      if (this.narrow || REDUCED.matches) map.jumpTo(opts); else map.easeTo({ ...opts, duration: 600 });
    },

    // phone: one suggestion at a time on the map (bar over the map, list rows, tapping a line)
    pickAlt(k, fit = true) {
      if (!this.genResults[k]) return;
      this.genPick = k;
      this.drawAlternatives();
      if (fit) this.fitAlt(k);
    },
    stepAlt(d) {
      const n = this.genResults.length;
      if (n) this.pickAlt((this.genPick + d + n) % n);
    },
    showAlt(k) { this.sheetOpen = false; this.pickAlt(k); },
    fitAlt(k) {
      const coords = this.genResults[k] ? altCoords(this.genResults[k]) : [];
      if (coords.length) this.showArea(boundsOf(coords)); // only if it is not fully in view
    },
    dropAlternatives() {
      this.clearTerrain();
      this.genResults = [];
      this.genHover = null;
      this.genPick = 0;
      this.genMessage = "";
      this.drawAlternatives();
    },

    adopt(k) {
      const r = this.genResults[k];
      if (!r) return;
      const start = this.genStart;
      this.snapshot();
      const end = this.genEnd ? [{ lon: this.genEnd[0], lat: this.genEnd[1] }] : [];
      this.wps = this.withStopWaypoints({ lon: start[0], lat: start[1] }, r.via.map(([lon, lat]) => ({ lon, lat })), end, r, k);
      this.loop = !this.genEnd;
      // the search had to route differently (climbing wished, profile avoided it): take that over
      if (this.genOptions) {
        this.options = { ...this.options, ...this.genOptions };
        const p = this.currentProfile;
        if (p) p.options = { ...this.options };
        this.say(tr("Höhenmeter: „neutral“ – sonst umfährt die Route die gewünschten Anstiege."), "info", 5000);
      }
      // exactly the suggested line: its legs wait in the server's leg cache under the plain
      // routing options ("Bekannte Wege meiden" would route again, the search had its own wish)
      this.avoidKnown = false;
      this.generator = { ...this.gen, length_m: (this.gen.km || 10) * 1000 };
      this.genResults = [];
      this.genHover = null;
      this.genPick = 0;
      this.drawAlternatives();
      this.setupDirty = false; // the adopted route, not a straight start -> destination
      this.tab = "route"; // 3: refine it by hand
      if (this.narrow) this.sheetOpen = false; // show the adopted route
      this.afterChange();
    },

    // ---------------------------------------------------------------- markers
    dotClass(i) {
      if (i === 0) return "pf-dot-start";
      if (i === this.wps.length - 1 && !this.loop) return "pf-dot-end";
      return "pf-dot-via";
    },
    dotText(i) {
      if (i === 0) return "";
      if (i === this.wps.length - 1 && !this.loop) return "";
      return String(i);
    },
    wpLabel(i) {
      const w = this.wps[i];
      if (!w) return "";
      if (w.name) return w.name;
      if (i === 0) return this.loop ? tr("Start / Ziel") : "Start";
      if (i === this.wps.length - 1 && !this.loop) return tr("Ziel");
      return tr`Zwischenpunkt ${i}`;
    },

    drawMarkers() {
      if (!this.map) return;
      this.markers.forEach((m) => m.remove());
      if (this.stage === "setup") { this.markers = this.drawSetupMarkers(); return; }
      this.markers = this.wps.map((w, i) => {
        const el = document.createElement("div");
        el.className = `pf-plan-marker ${this.dotClass(i)}${w.stop ? " pf-plan-marker--stop" : ""}${this.badPoints.has(i) ? " pf-plan-marker--bad" : ""}`;
        el.dataset.index = i;
        const icon = i === 0 ? "flag" : i === this.wps.length - 1 && !this.loop ? "sports_score" : "";
        el.innerHTML = icon ? `<span class="material-icons">${icon}</span>` : `<span>${i}</span>`;
        el.title = this.wpLabel(i) + (this.badPoints.has(i) ? tr(" – kein Weg in der Nähe") : "");
        // touch: the marker sits above the finger while dragging
        const m = new maplibregl.Marker({ element: el, draggable: true, anchor: "center" })
          .setLngLat([w.lon, w.lat]).addTo(this.map);
        m.on("dragstart", () => { this.menu = null; this.dragging = true; el.classList.add("pf-plan-marker--drag"); });
        m.on("dragend", () => {
          el.classList.remove("pf-plan-marker--drag");
          setTimeout(() => { this.dragging = false; }, 50);
          const ll = m.getLngLat();
          // after MapLibre finished its own mouseup (rebuilding markers inside it breaks it)
          setTimeout(() => this.change(movePoint(this.wps, i, [ll.lng, ll.lat])), 0);
        });
        el.addEventListener("click", (e) => {
          e.stopPropagation();
          if (this.dragging) return;
          const r = this.$el.getBoundingClientRect(), b = el.getBoundingClientRect();
          this.menu = { kind: "marker", index: i, ...this.menuPos(b.right - r.left + 4, b.top - r.top) };
        });
        return m;
      });
    },

    hoverWp(i) {
      this.markers.forEach((m, k) => m.getElement().classList.toggle("pf-plan-marker--hover", k === i));
    },

    flyTo(i) {
      const w = this.wps[i];
      if (w) this.map.easeTo({ center: [w.lon, w.lat], zoom: Math.max(this.map.getZoom(), 13) });
    },

    menuPos(x, y) {
      const r = this.$el.getBoundingClientRect();
      return { x: Math.min(x, r.width - 230), y: Math.min(y, r.height - 200) };
    },

    // ---------------------------------------------------------------- map interaction
    bindMap() {
      const tol = COARSE.matches ? 24 : 10;
      const lineAt = (point) => {
        const box = [[point.x - tol, point.y - tol], [point.x + tol, point.y + tol]];
        return this.map.queryRenderedFeatures(box, { layers: ["plan-hit"] })[0] || null;
      };
      this.map.on("click", (e) => {
        if (this.dragging || e.defaultPrevented) return;
        if (Date.now() - (this.pressedAt || 0) < 800) return; // the end of a long press
        // a place of the map layer "Einkehr" (the overview map's own layer, it shows the popup)
        if (this.map.getLayer("stops-dots") && this.map.queryRenderedFeatures(e.point, { layers: ["stops-dots"] }).length) return;
        if (this.menu) { this.menu = null; return; }
        if (this.stage === "setup") { // 1: the first click is the start, the next one the destination
          // touch: only via the long-press menu - a tap is for the map; a click opens the menu
          // (Start, Ziel, Zwischenziel) - which one it is shows there, not guessed
          if (COARSE.matches) this.say(tr("Lange drücken: Start, Ziel oder Zwischenziel"), "info", 2500);
          else this.menu = { kind: "map", lngLat: [e.lngLat.lng, e.lngLat.lat], ...this.menuPos(e.point.x + 8, e.point.y - 10) };
          return;
        }
        const hit = lineAt(e.point);
        if (hit && this.wps.length >= 2) {
          this.menu = { kind: "line", lngLat: [e.lngLat.lng, e.lngLat.lat], ...this.menuPos(e.point.x + 8, e.point.y - 10) };
          return;
        }
        const ll = [e.lngLat.lng, e.lngLat.lat];
        if (this.endFirst) {  // "Route hierher": the destination came first
          this.endFirst = false;
          this.hint = "";
          this.change([{ lon: ll[0], lat: ll[1] }, ...this.wps]);
          return;
        }
        // touch: a tap is mostly meant for the map (panning, looking) - points only via the
        // long-press menu ("Am Ende hinzufügen", Start, Ziel)
        if (COARSE.matches) {
          this.say(tr("Lange drücken: Menü mit „Am Ende hinzufügen“, Start und Ziel"), "info", 2500);
          return;
        }
        this.append(ll);
      });
      this.map.on("contextmenu", (e) => {
        e.preventDefault();
        this.menu = { kind: "map", lngLat: [e.lngLat.lng, e.lngLat.lat], ...this.menuPos(e.point.x + 8, e.point.y) };
      });
      // long press on touch = context menu
      let pressTimer = null, pressStart = null;
      this.map.on("touchstart", (e) => {
        if (e.originalEvent.touches.length !== 1) { clearTimeout(pressTimer); return; }
        pressStart = e.point;
        pressTimer = setTimeout(() => {
          this.pressedAt = Date.now(); // the click some browsers send after it must not close the menu
          this.menu = { kind: "map", lngLat: [e.lngLat.lng, e.lngLat.lat], ...this.menuPos(e.point.x + 8, e.point.y - 40) };
        }, 550);
      });
      const cancel = (e) => {
        if (!pressStart || !e?.point || Math.hypot(e.point.x - pressStart.x, e.point.y - pressStart.y) > 8) clearTimeout(pressTimer);
      };
      this.map.on("touchmove", cancel);
      this.map.on("touchend", () => clearTimeout(pressTimer));
      // desktop: grab the line and drag = new point right away
      this.map.on("mousedown", "plan-hit", (e) => {
        if (e.originalEvent.button !== 0 || this.wps.length < 2) return;
        if (e.originalEvent.target?.closest?.(".pf-plan-marker")) return; // dragging a marker
        e.preventDefault();
        const startPt = e.point;
        let ghost = null;
        const move = (ev) => {
          if (!ghost && Math.hypot(ev.point.x - startPt.x, ev.point.y - startPt.y) < 5) return;
          if (!ghost) {
            const el = document.createElement("div");
            el.className = "pf-plan-marker pf-dot-via pf-plan-marker--drag";
            ghost = new maplibregl.Marker({ element: el }).setLngLat(ev.lngLat).addTo(this.map);
            this.map.dragPan.disable();
          }
          ghost.setLngLat(ev.lngLat);
        };
        const up = (ev) => {
          this.map.off("mousemove", move);
          this.map.dragPan.enable();
          if (!ghost) return;  // a plain click: handled by "click" (menu)
          ghost.remove();
          this.dragging = true;
          setTimeout(() => { this.dragging = false; }, 50);
          const idx = insertIndex(this.legCoords(), [e.lngLat.lng, e.lngLat.lat]);
          if (idx != null) setTimeout(() => this.change(insertPoint(this.wps, idx, [ev.lngLat.lng, ev.lngLat.lat])), 0);
        };
        this.map.on("mousemove", move);
        this.map.once("mouseup", up);
      });
      this.map.on("mouseenter", "plan-hit", () => { this.map.getCanvas().style.cursor = "copy"; });
      this.map.on("mouseleave", "plan-hit", () => { this.map.getCanvas().style.cursor = ""; this.sendHover(null); });
      this.map.on("mousemove", "plan-hit", (e) => this.sendHover([e.lngLat.lng, e.lngLat.lat]));
    },

    legCoords() {
      return legPairs(this.wps, this.loop).map((pair, i) => {
        const leg = this.legs[i];
        return leg && leg.ok ? leg.coords : [pair[0], pair[1]];
      });
    },

    insertFromMenu() {
      const ll = this.menu.lngLat;
      this.menu = null;
      const hit = nearestOnLegs(this.legCoords(), ll);
      if (!hit) return;
      this.change(insertPoint(this.wps, hit.leg + 1, hit.pt));
    },
    startHere() {
      const ll = this.menu.lngLat;
      this.menu = null;
      this.startAt(ll);
    },
    startAt(ll) {
      const w = { lon: ll[0], lat: ll[1] };
      this.change(this.wps.length ? [w, ...this.wps.slice(this.wps.length === 1 ? 0 : 1)] : [w]);
    },
    endHere() {
      const ll = this.menu.lngLat;
      this.menu = null;
      this.endAt(ll);
    },
    endAt(ll) {
      const w = { lon: ll[0], lat: ll[1] };
      if (!this.wps.length) { this.wps = [w]; this.endFirst = true; this.hint = tr("Start antippen – das Ziel ist gesetzt"); return; }
      if (this.loop) this.loop = false;
      this.change(this.wps.length === 1 ? [...this.wps, w] : [...this.wps.slice(0, -1), w]);
    },
    // GPS button at start / destination: the device's position (once), in the setup (Vorschlag)
    // or on the route; the map only pans / zooms out to show it
    async useMyPosition(which, stage) {
      if (this.locating) return;
      this.locating = which;
      try {
        const { ll } = await locate();
        if (stage === "setup") this.setSetup(which, ll);
        else if (which === "start") this.startAt(ll);
        else this.endAt(ll);
        this.showArea([ll[0], ll[1], ll[0], ll[1]]);
        this.say(which === "start" ? tr("Start: dein Standort") : tr("Ziel: dein Standort"), "good", 2500);
      } catch (e) {
        this.$q.notify({ message: locateHint(e?.code ?? null), type: "warning", timeout: 9000, multiLine: true, position: "top" });
      } finally {
        this.locating = null;
      }
    },
    viaHere() {
      const ll = this.menu.lngLat;
      this.menu = null;
      const idx = insertIndex(this.legCoords(), ll) ?? this.wps.length - 1;
      this.change(insertPoint(this.wps, idx, ll));
    },
    // the click some browsers send when the finger of a long press lifts lands in the menu that
    // just opened under it: not a choice
    menuGuard(e) {
      if (Date.now() - (this.pressedAt || 0) < 700) { e.stopPropagation(); e.preventDefault(); }
    },
    // ---------------------------------------------------------------- places to stop: details, opening hours
    // a stop waypoint in its menu: kind, arrival, open then, the OSM hours (as text)
    stopInfo(i) {
      const w = this.wps[i];
      if (!w?.stop) return {};
      const [kind] = STOP_KINDS[w.stop.kind] || STOP_KINDS.inn;
      const d = this.route?.marks?.[i];
      const t = d == null ? null : this.timeTo(d);
      const t0 = this.tripStart();
      const when = t0 && t != null ? new Date(t0.getTime() + t * 1000) : null;
      return { kind, hours: w.stop.hours ? hoursText(w.stop.hours) : "",
               at: when ? `${String(when.getHours()).padStart(2, "0")}:${String(when.getMinutes()).padStart(2, "0")}` : "",
               open: when && w.stop.hours ? openAt(w.stop.hours, when) : null };
    },
    stopGoogle(i) {
      const w = this.wps[i];
      const p = this.places.find((q) => q[2] === w.name && haversine([q[0], q[1]], [w.lon, w.lat]) < 400);
      return googleUrl(p || [w.lon, w.lat, w.name]);
    },
    // with opening hours: [start, end] of the tour (a place open at some time of it counts)
    tourWindow() {
      const t0 = this.tripStart();
      if (!t0) return null;
      return [t0, new Date(t0.getTime() + (this.duration(this.route) || 0) * 1000)];
    },
    recheckLater() {
      clearTimeout(this.recheckTimer);
      this.recheckTimer = setTimeout(() => this.recheckStops().catch((e) => console.warn("Einkehr check failed", e)), 700);
    },
    // Opening hours count and the day, start time or pace changed: a place to stop that is
    // closed at the new arrival gives way to an open one near it on the route (preferred ones
    // first with "Bevorzugte zuerst"). Unknown hours stay - never guessed closed.
    async recheckStops() {
      const t0 = this.tripStart();
      if (!t0 || !this.stopWps.length || !this.hasProfile || !this.route?.marks) return;
      const marks = this.route.marks;
      const arrive = (d) => new Date(t0.getTime() + (this.timeTo(d) ?? 0) * 1000);
      const [from, to] = this.tourWindow();
      const closed = this.wps.map((w) => !!w.stop?.hours && openWithin(w.stop.hours, from, to) === false);
      if (!closed.some(Boolean)) return;
      if (!this.placesCover) await this.placesForRoute();
      const coords = this.routeCoords;
      const rows = placesOn(coords, this.places, 0, { preferred: this.preferStops ? this.isPreferred : null, arrive, window: [from, to] });
      const last = this.loop ? this.wps.length : this.wps.length - 1;
      const inner = [];
      for (let i = 1; i < last; i++) inner.push({ d: marks[i], w: this.wps[i] });
      const taken = new Set(this.stopWps.map((w) => w.name));
      const window = Math.max(2000, 0.15 * (this.route.total || 0));
      const swapped = [], stuck = [];
      for (const it of inner) {
        const i = this.wps.indexOf(it.w);
        if (!closed[i]) continue;
        const near = rows.filter((p) => Math.abs(p.d - it.d) <= window && !taken.has(p.name));
        const pool = this.preferStops && near.some((p) => p.pref) ? near.filter((p) => p.pref) : near;
        pool.sort((a, b) => (b.open === true) - (a.open === true) || Math.abs(a.d - it.d) - Math.abs(b.d - it.d));
        const best = pool[0];
        if (!best) { stuck.push(it.w.name); continue; }
        taken.add(best.name);
        swapped.push(tr`${best.name} statt ${it.w.name}`);
        it.w = this.stopWaypoint(best, coords);
        it.d = best.d;
      }
      if (stuck.length) this.say(tr`${stuck.join(", ")}: während der Tour geschlossen – nichts Offenes in der Nähe`, "warning", 6000);
      if (!swapped.length) return;
      inner.sort((a, b) => a.d - b.d);
      const end = this.loop ? [] : [this.wps[this.wps.length - 1]];
      this.change([this.wps[0], ...inner.map((it) => it.w), ...end]);
      this.say(tr`Einkehr angepasst (Öffnungszeiten): ${swapped.join(", ")}`, "good", 6000);
    },

    // ---------------------------------------------------------------- share as a picture
    openShare() {
      const offer = this.$refs.base?.offer || {}; // what the map underneath offers
      this.shareBases = [{ label: tr("Karte"), value: "map" }, ...(offer.satellite ? [{ label: tr("Satellit"), value: "satellite" }] : [])];
      if (this.shareOpts.base === "satellite" && !offer.satellite) this.shareOpts.base = "map";
      this.shareDem = !!offer.dem;
      this.shareTitle = this.name || "Route";
      this.dropShareImage();
      this.shareError = "";
      this.shareOpen = true;
      this.makeImage(); // the preview right away
    },
    closeShare() {
      this.shareToken++; // a picture still being made is dropped
      this.shareBusy = false;
      this.dropShareImage();
    },
    // an option changed: a new picture (the newest wins, older ones are dropped)
    shareOptsChanged() {
      try { localStorage.setItem("pf-share-opts2", JSON.stringify(this.shareOpts)); } catch (e) { /* private mode */ }
      if (!this.shareOpen) return;
      clearTimeout(this.shareTimer);
      this.shareTimer = setTimeout(() => this.makeImage(), 250);
    },
    dropShareImage() {
      if (this.shareImage) URL.revokeObjectURL(this.shareImage.url);
      this.shareImage = null;
    },
    async makeImage() {
      const token = ++this.shareToken;
      this.shareBusy = true;
      this.shareError = "";
      try {
        const blob = await this.buildImage();
        if (token !== this.shareToken) return; // options changed meanwhile: a newer one comes
        const name = fileName(this.shareTitle || this.name || "Route");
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
        await shareFile(this.shareImage.blob, this.shareImage.name, this.name || "Route");
      } catch (e) {
        if (e?.name !== "AbortError") this.shareError = tr`Teilen nicht möglich: ${e.message || e}`;
      }
    },
    async copyShareImage() {
      try {
        await copyImage(this.shareImage.blob);
        this.say(tr("Bild in der Zwischenablage"), "good");
      } catch (e) {
        this.shareError = tr`Kopieren nicht möglich: ${e.message || e}`;
      }
    },
    // the picture: map (landscape or portrait after the route's shape), figures, profile,
    // surfaces, places to stop - the planner's own numbers
    async buildImage() {
      const r = this.route, coords = this.routeCoords;
      const marks = r.marks || [];
      const t0 = this.tripStart();
      const date = t0 ? new Intl.DateTimeFormat(LOCALE, { weekday: "long", day: "numeric", month: "long", year: "numeric" }).format(t0) : "";
      // points on the map: start, numbered waypoints (places to stop amber), destination
      const n = this.wps.length;
      const points = this.wps.map((w, i) => {
        const last = i === n - 1 && !this.loop;
        return { lon: w.lon, lat: w.lat, n: i, kind: i === 0 ? "start" : last ? "end" : w.stop ? "stop" : "via" };
      });
      if (this.loop) points.push({ ...points[0], kind: "end" });
      const order = { via: 0, stop: 0, start: 1, end: 2 }; // drawn in this order: start/flag on top
      points.sort((a, b) => order[a.kind] - order[b.kind]);
      const stops = [];
      this.wps.forEach((w, i) => {
        if (!w.stop || marks[i] == null) return;
        const t = this.timeTo(marks[i]);
        const [label] = STOP_KINDS[w.stop.kind] || STOP_KINDS.inn;
        const clock = t != null && t0 ? new Date(t0.getTime() + t * 1000) : null;
        stops.push({ n: i, name: w.name || label, kind: label, hours: hoursText(w.stop.hours || ""),
                     open: clock && w.stop.hours ? openAt(w.stop.hours, clock) : null, km: NUM.format(marks[i] / 1000),
                     after: t != null ? fmtDuration(t) : "–",
                     clock: clock ? tr`${String(clock.getHours()).padStart(2, "0")}:${String(clock.getMinutes()).padStart(2, "0")} Uhr` : "" });
      });
      const layout = layoutFor(orientation(coords), { stops: stops.length, surfaces: this.stats.surfaces.length > 0 });
      const top = layout.kind === "landscape" ? 210 : 230; // the title sits on the map
      const style = this.$refs.base.shareStyle({ ...this.shareOpts, bounds: paddedBounds(coords) });
      const [mapCanvas, profile] = await Promise.all([
        renderMap(style, { coords, points, box: layout.map, pad: { top, bottom: 70, left: 60, right: 60 }, config: this.mapConfig,
                           layers: { base: this.shareOpts.base, relief: !!this.shareOpts.relief, contours: !!this.shareOpts.contours } }),
        this.hasProfile ? this.profileImage(layout.profile.w, layout.profile.h) : null,
      ]);
      const st = this.stats;
      const notes = [tr`Dauer geschätzt (Ø ${this.speedLabel}, Steigung und Wegbelag eingerechnet)`];
      if (stops.some((s) => s.hours)) notes.push(tr("Öffnungszeiten laut OpenStreetMap – vorher prüfen"));
      const canvas = await compose(layout, mapCanvas, {
        title: this.shareTitle.trim() || this.name || "Route",
        kicker: [this.currentProfile?.label, this.loop ? tr("Rundtour") : tr("Strecke")].filter(Boolean).join(" · "),
        when: t0 ? tr`${date} · Start ${this.tripTime} Uhr` : "",
        stats: [
          { label: tr("Länge"), value: st.length }, { label: tr("Aufstieg"), value: `↑ ${st.ascent}` },
          { label: tr("Abstieg"), value: `↓ ${st.descent}` }, { label: tr("Dauer"), value: st.duration, note: tr`Ø ${this.speedLabel}` },
          { label: tr("Höchster Punkt"), value: st.maxEle }, { label: tr("Max. Steigung"), value: st.maxGrade },
        ],
        profile, stops, notes,
        surfaces: st.surfaces.map((s) => ({ label: s.label, color: s.color, pct: s.pct })),
        grades: this.gradeShares(),
        created: new Intl.DateTimeFormat(LOCALE, { day: "numeric", month: SHORT_MONTH, year: "numeric" }).format(new Date()),
      });
      return toBlob(canvas);
    },
    // how much of the route climbs/descends how steeply (the profile's colours explained)
    gradeShares() {
      const prof = this.prof || [];
      if (prof.length < 2) return [];
      const m = new Array(GRADES.length).fill(0);
      for (let i = 1; i < prof.length; i++) m[gradeClass(prof[i].grade)] += prof[i].d - prof[i - 1].d;
      const total = prof[prof.length - 1].d - prof[0].d || 1;
      return GRADES.map((g, k) => ({ label: g.label, color: g.color, pct: Math.round((m[k] / total) * 100) }))
        .filter((g) => g.pct > 0).sort((a, b) => b.pct - a.pct); // the most common first
    },
    // the profile as on screen, but for the picture: own chart offscreen, white
    async profileImage(w, h) {
      const echarts = await loadEcharts();
      const box = document.createElement("div");
      box.style.cssText = `position:fixed;left:-${w + 4000}px;top:0;width:${w}px;height:${h}px;`;
      document.body.appendChild(box);
      const chart = echarts.init(box, null, { renderer: "canvas", devicePixelRatio: SCALE, width: w, height: h });
      try {
        chart.setOption(this.profileOption(LIGHT, true), true);
        this.groupMarks(chart, true);
        return chart.getDataURL({ type: "png", pixelRatio: SCALE, backgroundColor: "#ffffff" });
      } finally {
        chart.dispose();
        box.remove();
      }
    },

    // ---------------------------------------------------------------- places to stop as waypoints
    // the waypoint of a place along the route: on the route itself (places lie a few metres
    // off the way - the route must not turn into their driveway), with the place's name
    stopWaypoint(p, coords) {
      const row = this.places[p.i];
      const foot = pointAlong(coords, p.d);
      return { lon: foot[0], lat: foot[1], name: p.name,
               stop: { kind: row[3] || "inn", hours: row[4] || null, web: row[5] || null } };
    },
    stopWpIndex(p) {
      const row = this.places[p.i];
      return this.wps.findIndex((w) => w.stop && w.name === p.name && haversine([w.lon, w.lat], [row[0], row[1]]) < 400);
    },
    toggleStopWaypoint(p) {
      const k = this.stopWpIndex(p);
      if (k >= 0) { this.removeAt(k); return; }
      const w = this.stopWaypoint(p, this.routeCoords);
      const idx = insertIndex(this.legCoords(), [w.lon, w.lat]) ?? this.wps.length - 1;
      const next = this.wps.slice();
      next.splice(idx, 0, w);
      this.change(next);
      this.say(tr`„${p.name}“ als Wegpunkt eingeplant`, "good");
    },
    // a suggestion with Einkehr: its counted breaks become waypoints (named, on the line) -
    // the pins it was built around are replaced by them, the others inserted in order
    withStopWaypoints(start, via, end, r, k) {
      const rows = (this.altStops[k] || []).filter((p) => p.brk);
      if (!rows.length) return [start, ...via, ...end];
      const coords = altCoords(r);
      const along = (ll) => {
        let best = Infinity, at = 0, acc = 0;
        for (let i = 1; i < coords.length; i++) {
          const seg = haversine(coords[i - 1], coords[i]);
          const dd = haversine(coords[i], ll);
          if (dd < best) { best = dd; at = acc + seg; }
          acc += seg;
        }
        return at;
      };
      const items = via.map((w) => ({ d: along([w.lon, w.lat]), w }));
      for (const p of rows) {
        const row = this.places[p.i];
        const stop = this.stopWaypoint(p, coords);
        const pin = items.findIndex((it) => !it.w.stop && haversine([it.w.lon, it.w.lat], [row[0], row[1]]) < 250);
        if (pin >= 0) items[pin] = { d: p.d, w: stop };
        else items.push({ d: p.d, w: stop });
      }
      items.sort((a, b) => a.d - b.d);
      return [start, ...items.map((it) => it.w), ...end];
    },

    // a new point at the end of the route (a round trip: before the return to the start)
    append(ll) {
      if (this.loop && this.wps.length >= 2) this.change(insertPoint(this.wps, this.wps.length, ll));
      else this.change(addPoint(this.wps, ll));
    },
    appendHere() {
      const ll = this.menu.lngLat;
      this.menu = null;
      this.append(ll);
    },
    loopHere() {
      const ll = this.menu.lngLat;
      this.menu = null;
      this.loop = true;
      this.change([{ lon: ll[0], lat: ll[1] }, ...this.wps.slice(1)]);
    },

    removeAt(i) { this.menu = null; this.change(removePoint(this.wps, i)); },
    asStart(i) { this.menu = null; this.change(makeStart(this.wps, i)); },
    asEnd(i) { this.menu = null; this.change(makeEnd(this.wps, i)); },
    toggleStraight(i) { this.menu = null; this.change(setPoint(this.wps, i, { straight: !this.wps[i].straight })); },
    renamePoint(i) {
      this.menu = null;
      const name = window.prompt(tr("Name des Punkts"), this.wps[i].name || "");
      if (name !== null) this.change(setPoint(this.wps, i, { name: name.trim() || undefined }));
    },
    moveUp(i) {
      if (i <= 0) return;
      const w = this.wps.slice();
      [w[i - 1], w[i]] = [w[i], w[i - 1]];
      this.change(w);
    },
    reverse() { this.change(reversePoints(this.wps, this.loop)); },
    clearAll() { this.change([]); },
    setLoop(v) { this.snapshot(); this.loop = v; this.afterChange(); },

    // ---------------------------------------------------------------- state, undo
    state() { return { wps: this.wps, loop: this.loop, profile: this.profile, options: this.options, avoidKnown: this.avoidKnown }; },
    snapshot() {
      this.undoStack.push(this.state());
      this.canUndo = true;
      this.canRedo = false;
    },
    change(wps) {
      this.snapshot();
      this.wps = wps;
      this.afterChange();
    },
    afterChange() {
      this.dirty = true;
      this.hint = "";
      this.recompute();
    },
    restore(s) {
      if (!s) return;
      this.wps = s.wps;
      this.loop = s.loop;
      this.options = s.options;
      this.profile = s.profile;
      this.avoidKnown = !!s.avoidKnown;
      this.canUndo = this.undoStack.canUndo();
      this.canRedo = this.undoStack.canRedo();
      this.dirty = true;
      this.recompute();
    },
    undo() { this.restore(this.undoStack.undo(this.state())); },
    redo() { this.restore(this.undoStack.redo(this.state())); },

    key(e) {
      const tag = (e.target?.tagName || "").toLowerCase();
      if (tag === "input" || tag === "textarea") return;
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {
        e.preventDefault();
        if (e.shiftKey) this.redo(); else this.undo();
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "y") {
        e.preventDefault();
        this.redo();
      } else if (e.key === "Escape") {
        this.menu = null;
      } else if ((e.key === "Delete" || e.key === "Backspace") && this.menu?.kind === "marker") {
        this.removeAt(this.menu.index);
      }
    },

    // phone back: menu -> sheet -> leave (asks when there are unsaved changes)
    back() {
      if (this.menu) { this.menu = null; return true; }
      if (this.genResults.length) { this.dropAlternatives(); return true; }
      if (this.narrow && this.sheetOpen) { this.sheetOpen = false; return true; }
      if (this.dirty) { this.close(); return true; }
      return false;
    },

    close() {
      if (this.dirty && this.wps.length && !window.confirm(tr("Ungespeicherte Änderungen verwerfen?"))) return;
      this.dirty = false;
      this.$emit("close");
    },

    // ---------------------------------------------------------------- bottom sheet (phone)
    headTap() {
      if (!this.narrow || this.swiped) return;
      this.sheetOpen = !this.sheetOpen;
    },
    unsizeSheet() {
      const panel = this.$refs.panel;
      if (panel) panel.style.height = panel.style.maxHeight = "";
    },
    // drag the sheet like the overview's filter sheet: from the head both ways, from the body
    // only down (and not while its content is scrolled or on a slider); it stays at any height,
    // only near the bottom does it snap closed
    bindSheetSwipe() {
      const panel = this.$refs.panel;
      let start = null;
      const headH = () => panel.querySelector(".pf-planner-sheet-head")?.offsetHeight || 56;
      const maxH = () => Math.round(this.$el.clientHeight * 0.92);
      const scrolled = (el) => {
        for (let n = el; n && n !== panel; n = n.parentElement) if (n.scrollTop > 0) return true;
        return false;
      };
      panel.addEventListener("touchstart", (e) => {
        if (!this.narrow || e.touches.length !== 1) return (start = null);
        const t = e.touches[0];
        const head = !!e.target.closest(".pf-planner-sheet-head");
        const blocked = !head && (!this.sheetOpen || scrolled(e.target) || e.target.closest(".q-slider, input"));
        start = { x: t.clientX, y: t.clientY, h: panel.offsetHeight, drag: blocked ? false : null, head };
      }, { passive: true });
      panel.addEventListener("touchmove", (e) => {
        if (!start || start.drag === false) return;
        const t = e.touches[0];
        const dx = t.clientX - start.x, dy = t.clientY - start.y;
        if (start.drag === null) {
          if (Math.abs(dx) < 6 && Math.abs(dy) < 6) return;
          start.drag = Math.abs(dy) > Math.abs(dx) && (dy > 0 || start.head);
          if (!start.drag) return;
          if (!this.sheetOpen) this.sheetOpen = true; // pulled up from the head: opens under the finger
          this.swiped = true;
        }
        e.preventDefault();
        start.height = Math.max(headH(), Math.min(maxH(), start.h - dy));
        panel.style.maxHeight = "none";
        panel.style.height = `${start.height}px`;
      }, { passive: false });
      const end = () => {
        const s = start;
        start = null;
        if (!s?.drag) return;
        setTimeout(() => { this.swiped = false; }, 50); // the click after the drag is no tap
        const h = s.height ?? s.h;
        if (h < headH() + 70) this.sheetOpen = false; // the watcher drops the height
      };
      panel.addEventListener("touchend", end);
      panel.addEventListener("touchcancel", end);
    },

    say(text, kind = "info", ms = 3500) {
      this.toast = { text, kind };
      clearTimeout(this.toastTimer);
      this.toastTimer = setTimeout(() => { this.toast = null; }, ms);
    },

    // ---------------------------------------------------------------- profiles
    setProfileQuiet(key) {
      this.profile = key;
      const p = this.currentProfile;
      this.options = p ? { ...p.options } : {};
    },
    setProfile(key) {
      if (key === this.profile) return;
      this.snapshot();
      this.setProfileQuiet(key);
      this.afterChange();
    },
    setOption(v, value) {
      this.snapshot();
      this.options = { ...this.options, [v]: value };
      const p = this.currentProfile;
      if (p) p.options = { ...this.options };
      this.afterChange();
    },

    paceNote() {
      const own = this.paces?.[this.profile];
      const label = this.currentProfile?.label || "";
      if (this.speedOverride) return tr`Aus deinem Ø Tempo ${this.speedLabel}`;
      return own?.tours ? tr`Dein Tempo beim ${label} (aus ${own.tours} Touren)` : tr("Schätzung (zu wenige eigene Touren)");
    },
    paceToSpeed,
    setSpeed(ms) {
      const next = { ...this.speeds };
      if (ms) next[this.profile] = ms; else delete next[this.profile];
      this.speeds = next;
      try { localStorage.setItem("pf-plan-speeds", JSON.stringify(next)); } catch (e) { /* convenience only */ }
    },
    duration(r) {
      return this.speedOverride && r.total > 0 ? r.total / this.speedOverride : this.autoDuration(r);
    },
    autoDuration(r) {
      // own pace (app/routing/pace.py), else BRouter's time for bikes / DIN 33466 on foot
      const own = this.paces?.[this.profile];
      if (own) return paceSeconds(own, r.total, r.ascent, r.descent);
      const p = this.currentProfile;
      if (!p) return r.time;
      if (["cycling", "mtb"].includes(p.type)) return r.time || (r.total / (p.speed / 3.6));
      const horiz = r.total / 1000 / p.speed, vert = r.ascent / 300 + r.descent / 500;
      return 3600 * (Math.max(horiz, vert) + Math.min(horiz, vert) / 2);
    },

    // ---------------------------------------------------------------- routing
    async recompute() {
      const pairs = legPairs(this.wps, this.loop);
      const prefix = `${this.profile}:${JSON.stringify(this.options)}:${this.avoidKnown ? 1 : 0}`;
      const legs = pairs.map((pair) => this.legCache.get(legKey(prefix, pair)) || null);
      this.legs = legs;
      this.updateBad();
      const missing = pairs.map((p, i) => [p, i]).filter(([, i]) => !legs[i]);
      if (!missing.length || !this.profile) return;
      const token = (this.token = (this.token || 0) + 1);
      this.busy = true;
      try {
        const res = await api("POST", "/api/route/legs", {
          profile: this.profile, options: this.options, legs: missing.map(([p]) => p), avoid_known: this.avoidKnown,
        });
        res.legs.forEach((raw, k) => {
          const leg = Object.freeze(decodeLeg(raw)); // big arrays: keep them out of Vue's reactivity
          const [pair] = missing[k];
          if (leg.ok) this.legCache.set(legKey(prefix, pair), leg);
          if (token === this.token) legs[missing[k][1]] = leg;
        });
        if (token === this.token) {
          this.legs = legs.slice();
          this.updateBad();
        }
      } catch (e) {
        if (token === this.token) this.say(tr`Routing fehlgeschlagen: ${e.message}`, "bad");
      } finally {
        if (token === this.token) this.busy = false;
      }
    },

    updateBad() {
      const bad = new Set(), errors = [];
      const n = this.wps.length;
      this.legs.forEach((leg, i) => {
        if (!leg) return;
        const a = i, b = (i + 1) % n;
        if (!leg.ok) {
          if (leg.index === 0) bad.add(a); else if (leg.index === 1) bad.add(b); else { bad.add(a); bad.add(b); }
          errors.push(`${this.wpLabel(a)} → ${this.wpLabel(b)}: ${ERROR_TEXT[leg.error] || leg.message}`);
        } else {
          for (const f of leg.far || []) bad.add(f === 0 ? a : b);
        }
      });
      if (this.legs.some((l) => l && l.ok && l.far?.length)) errors.push(tr("Rote Punkte: kein Weg in der Nähe, die Route beginnt am nächsten Weg."));
      this.badPoints = bad;
      this.errors = errors;
      this.drawMarkers();
    },

    // ---------------------------------------------------------------- saving
    async loadPlan(id) {
      try {
        const p = await api("GET", `/api/plans/${id}`);
        this.name = p.name;
        this.loop = p.loop;
        this.setProfileQuiet(p.profile);
        this.options = { ...this.options, ...p.options };
        this.wps = p.waypoints;
        this.generator = p.generator;
        const lons = this.wps.map((w) => w.lon), lats = this.wps.map((w) => w.lat);
        this.map.fitBounds([[p.min_lon ?? Math.min(...lons), p.min_lat ?? Math.min(...lats)],
          [p.max_lon ?? Math.max(...lons), p.max_lat ?? Math.max(...lats)]], { padding: 60, duration: 0 });
        await this.recompute();
        this.dirty = false;
      } catch (e) {
        this.say(tr`Route nicht ladbar: ${e.message}`, "bad");
      }
    },

    async save() {
      if (!this.canSave) return;
      this.saving = true;
      const body = { name: this.name || "Route", profile: this.profile, options: this.options, waypoints: this.wps,
        loop: this.loop, generator: this.generator || null };
      try {
        const p = this.planId ? await api("PUT", `/api/plans/${this.planId}`, body) : await api("POST", "/api/plans", body);
        this.planId = p.id;
        this.name = p.name;
        this.dirty = false;
        history.replaceState(history.state, "", `/plan/${p.id}`);
        this.say(tr("Gespeichert."), "good");
        this.$emit("saved", { id: p.id });
      } catch (e) {
        this.say(tr`Speichern fehlgeschlagen: ${e.message}`, "bad", 6000);
      } finally {
        this.saving = false;
      }
    },

    // ---------------------------------------------------------------- saved routes
    async openPlans() {
      this.plansOpen = true;
      this.plansBusy = true;
      try {
        this.plansList = (await api("GET", "/api/plans")).plans || [];
      } catch (e) {
        this.say(tr`Routen nicht ladbar: ${e.message}`, "bad");
      } finally {
        this.plansBusy = false;
      }
    },
    leaveOk() {
      return !this.dirty || !this.wps.length || window.confirm(tr("Ungespeicherte Änderungen verwerfen?"));
    },
    openPlan(id) {
      if (id === this.planId && !this.dirty) { this.plansOpen = false; return; }
      if (!this.leaveOk()) return;
      window.location.href = `/plan/${id}`;
    },
    newPlan() {
      if (!this.leaveOk()) return;
      window.location.href = "/plan";
    },
    async deletePlan(p) {
      if (!window.confirm(tr`„${p.name}“ löschen? Die Route verschwindet auch aus der Bibliothek.`)) return;
      try {
        await api("DELETE", `/api/plans/${p.id}`);
        this.plansList = this.plansList.filter((x) => x.id !== p.id);
        if (p.id === this.planId) { this.planId = null; this.dirty = true; history.replaceState(history.state, "", "/plan"); }
        this.say(tr("Gelöscht."), "good");
      } catch (e) {
        this.say(tr`Löschen fehlgeschlagen: ${e.message}`, "bad");
      }
    },
    profileIcon(key) { return this.profiles.find((x) => x.key === key)?.icon || "route"; },
    planLine(p) {
      const parts = [this.profiles.find((x) => x.key === p.profile)?.label];
      if (p.length_m) parts.push(`${NUM.format(p.length_m / 1000)} km`);
      if (p.ascent_m != null) parts.push(`↑ ${Math.round(p.ascent_m)} m`);
      if (p.updated_at) parts.push(new Intl.DateTimeFormat(LOCALE, { day: "numeric", month: "short", year: "numeric" }).format(p.updated_at * 1000));
      return parts.filter(Boolean).join(" · ");
    },

    // ---------------------------------------------------------------- elevation profile
    async renderProfile() {
      const r = this.route;
      const streams = { lat: r.lat, lon: r.lon, dist: r.dist, ele: r.ele };
      const prof = r.ele.some((v) => v != null) ? gradeProfile(streams, { maxSamples: 500 }) : [];
      // where the user is when: shares of the duration along the profile (not linear)
      this.timeline = Object.freeze({ d: prof.map((p) => p.d), share: timeShares(prof, r.sections, this.sport) });
      this.prof = prof;
      this.hasProfile = prof.length >= 2;
      const total = r.total || 1;
      this.band = r.sections.map((s) => ({ left: (s.from / total) * 100, width: Math.max(0.2, ((s.to - s.from) / total) * 100),
                                            color: SURFACES[s.surface]?.color || SURFACES[0].color }));
      if (!this.hasProfile) { this.chart?.clear(); return; }
      if (!this.chart) {
        const echarts = await loadEcharts();
        if (!this.$refs.chart) return;
        this.chart = echarts.init(this.$refs.chart, null, { renderer: "canvas" });
        this.$nextTick(() => this.chart?.resize());
        this.chart.on("updateAxisPointer", (e) => {
          const km = e.axesInfo?.[0]?.value;
          if (km == null || !this.prof?.length) return;
          const p = this.prof[Math.min(this.prof.length - 1, Math.max(0, Math.round((km * 1000) / (this.prof[1].d || 1))))];
          this.setCursor(p ? [p.lon, p.lat] : null);
        });
        this.chart.getZr().on("globalout", () => this.setCursor(null));
        this.chart.on("datazoom", () => {
          const dz = this.chart.getOption().dataZoom?.[0];
          this.profZoomed = !!dz && (dz.start > 0.5 || dz.end < 99.5);
          this.groupMarks();
        });
      }
      const cls = prof.map((p) => gradeClass(p.grade));
      const used = new Set(cls);
      this.seriesOf = {};
      GRADES.forEach((_, k) => { if (used.has(k)) this.seriesOf[k] = Object.keys(this.seriesOf).length; });
      const eles = prof.map((p) => p.ele);
      const lo = Math.min(...eles), hi = Math.max(...eles);
      const km = prof[prof.length - 1].d / 1000;
      this.profileInfo = `${NUM.format(km)} km · ${Math.round(lo)}–${Math.round(hi)} m`;
      // the waypoints between start and destination: dashed lines with a numbered dot on top
      // (above the plot, never on the curve) - the same numbers as on the map, places to stop amber
      this.markKm = r.marks.slice(1, -1).map((d, k) => ({ km: d / 1000, n: k + 1, stop: !!this.wps[k + 1]?.stop }));
      this.profZoomed = false;
      this.chart.setOption(this.profileOption(palette(), false), true);
      this.groupMarks();
    },

    // waypoint numbers on the profile: one dot each, close ones (< 22 px at the current zoom)
    // as one pill "2–4" - regrouped on zoom and resize
    // the profile's option: on screen (zoomable, tooltip) or for the PDF (print: larger, white)
    profileOption(th, print) {
      const prof = this.prof, r = this.route;
      const cls = prof.map((p) => gradeClass(p.grade));
      const used = new Set(cls);
      const eles = prof.map((p) => p.ele);
      const lo = Math.min(...eles), hi = Math.max(...eles), pad = Math.max(5, (hi - lo) * 0.1);
      const km = prof[prof.length - 1].d / 1000;
      const marks = this.markKm.map((m) => ({ xAxis: m.km }));
      return {
        animation: false,
        backgroundColor: print ? "#ffffff" : undefined,
        textStyle: print ? { fontFamily: "Inter, sans-serif" } : undefined,
        grid: print ? { left: 58, right: 18, top: marks.length ? 34 : 12, bottom: 30 }
          : { left: 46, right: 12, top: marks.length ? 24 : 8, bottom: 22 },
        // zoom: mouse wheel / pinch, drag moves along (the dots regroup, see groupMarks)
        dataZoom: print ? [] : [{ type: "inside", xAxisIndex: 0, filterMode: "none", minValueSpan: 0.2,
                     zoomOnMouseWheel: true, moveOnMouseMove: true, moveOnMouseWheel: false }],
        tooltip: print ? { show: false } : {
          trigger: "axis", backgroundColor: th.surface, borderColor: th.border, textStyle: { color: th.ink },
          formatter: (ps) => {
            const v = ps.find((p) => p.value?.[1] != null)?.value;
            if (!v) return "";
            const sec = r.sections.find((s) => v[0] * 1000 >= s.from && v[0] * 1000 <= s.to);
            const surf = sec ? ` · ${SURFACES[sec.surface]?.label}` : "";
            const t = this.timeTo(v[0] * 1000);
            const when = t == null ? "" : tr`<br>nach ${fmtDuration(t)}${this.clockAt(t)}`;
            return `${NUM.format(v[0])} km<br>${Math.round(v[1])} m · <b>${NUM.format(v[2])} %</b>${surf}${when}`;
          },
        },
        xAxis: { type: "value", min: 0, max: km, axisLabel: { color: th.muted, fontSize: print ? 13 : 12, formatter: (v) => `${NUM.format(v)} km` }, splitLine: { show: false } },
        yAxis: { type: "value", min: Math.floor(lo - pad), max: Math.ceil(hi + pad),
                 axisLabel: { color: th.muted, fontSize: print ? 13 : 12, formatter: (v) => `${Math.round(v)} m` }, splitLine: { lineStyle: { color: th.grid } } },
        series: GRADES.map((g, k) => ({
          type: "line", showSymbol: false, connectNulls: false, z: 2,
          lineStyle: { width: 2, color: g.color }, itemStyle: { color: g.color }, areaStyle: { color: g.color, opacity: print ? 0.55 : 0.45 },
          markLine: k === Math.min(...used) && marks.length ? markLineBase(th, marks, print) : undefined,
          data: prof.map((p, i) => [p.d / 1000, cls[i] === k || (i > 0 && cls[i - 1] === k) ? p.ele : null, Math.round(p.grade * 10) / 10]),
        })).filter((_, k) => used.has(k)),
      };
    },

    groupMarks(chart = this.chart, print = false) {
      const marks = this.markKm || [];
      const dot = print ? 22 : 16;
      if (!chart || !marks.length) return;
      const px = marks.map((m) => chart.convertToPixel({ xAxisIndex: 0 }, m.km));
      const data = marks.map((m) => ({ xAxis: m.km, label: { show: false } }));
      for (let i = 0; i < marks.length;) {
        let j = i;
        while (j + 1 < marks.length && px[j + 1] - px[j] < dot + 6) j++;
        const one = i === j;
        const color = marks.slice(i, j + 1).some((m) => m.stop) && marks.slice(i, j + 1).every((m) => m.stop) ? STOP_COLOR : "#2F6B4F";
        const label = { show: true, formatter: one ? String(marks[i].n) : `${marks[i].n}–${marks[j].n}`, backgroundColor: color,
                        color: "#fff", borderRadius: dot / 2, height: dot, lineHeight: dot, align: "center",
                        fontSize: print ? 13 : 10, width: one ? dot : undefined, padding: one ? 0 : [0, print ? 7 : 5] };
        // the lines stay where the waypoints are; a group's pill sits on an invisible line in its middle
        if (one) data[i].label = label;
        else data.push({ xAxis: (marks[i].km + marks[j].km) / 2, lineStyle: { color: "rgba(0,0,0,0)", width: 0 }, label });
        i = j + 1;
      }
      // the whole markLine again: ECharts drops the series-level look when only `data` is merged
      chart.setOption({ series: [{ markLine: markLineBase(print ? LIGHT : palette(), data, print) }] });
    },
    resetProfileZoom() {
      this.chart?.dispatchAction({ type: "dataZoom", start: 0, end: 100 });
    },

    // seconds from the start to the point `d` metres along (null without a profile)
    timeTo(d) {
      const tl = this.timeline;
      if (!tl?.d.length) return null;
      let lo = 0, hi = tl.d.length - 1;
      while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (tl.d[mid] <= d) lo = mid; else hi = mid; }
      const f = tl.d[hi] > tl.d[lo] ? Math.min(1, Math.max(0, (d - tl.d[lo]) / (tl.d[hi] - tl.d[lo]))) : 0;
      return this.duration(this.route) * (tl.share[lo] + f * (tl.share[hi] - tl.share[lo]));
    },
    // " · ca. 11:42 Uhr" when a start time is set (Einkehr: opening hours), else ""
    clockAt(sec) {
      const t0 = this.tripStart();
      if (!t0) return "";
      const t = new Date(t0.getTime() + sec * 1000);
      return tr` · ca. ${String(t.getHours()).padStart(2, "0")}:${String(t.getMinutes()).padStart(2, "0")} Uhr`;
    },
    // the planned start (date + time) when opening hours count, else null
    tripStart() {
      if (!this.useHours || !this.tripDate || !this.tripTime) return null;
      const t = new Date(`${this.tripDate}T${this.tripTime}:00`);
      return Number.isNaN(t.getTime()) ? null : t;
    },
    // a place whose name (or kind) holds one of the user's words
    isPreferred(p) { return isPreferred(p, this.stopWords); }, // the place's own name, not its category
    // the places a suggestion may stop at: not closed during the whole trip (with opening hours)
    stopPool() {
      const t0 = this.tripStart();
      if (!t0) return this.places;
      const t1 = new Date(t0.getTime() + ((this.gen.km || 10) * 1000 / this.speedNow) * 1000);
      return this.places.filter((p) => openWithin(p[4], t0, t1) !== false);
    },

    setCursor(lonlat) {
      const src = this.map?.getSource("plan-cursor");
      if (!src) return;
      src.setData(lonlat ? { type: "FeatureCollection", features: [{ type: "Feature", properties: {}, geometry: { type: "Point", coordinates: lonlat } }] } : EMPTY);
    },

    // map -> profile pointer
    sendHover(lonlat) {
      if (!this.chart || !this.prof?.length) return;
      if (!lonlat) {
        this.chart.dispatchAction({ type: "hideTip" });
        this.setCursor(null);
        return;
      }
      const i = nearestSample(this.prof, lonlat[1], lonlat[0]);
      const series = this.seriesOf?.[gradeClass(this.prof[i]?.grade)];
      if (i < 0 || series == null) return;
      this.chart.dispatchAction({ type: "showTip", seriesIndex: series, dataIndex: i });
      this.setCursor([this.prof[i].lon, this.prof[i].lat]);
    },
  },
};
