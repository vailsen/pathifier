// Dashboard: totals, km/hm/tours per year or month by type, calendar heatmap, records.
// Everything is computed in the browser from the same overview data (IndexedDB copy +
// delta) and with the same filter predicate as the map, so both always agree and the
// dashboard costs no extra server upload. Garmin activities without a track (strength
// training, treadmill, manual entries) come from /api/garmin/activities and count, too.
import {
  MONTHS, OverviewStore, formatDate, formatDuration, loadLastFilter, matchesFilter, typeInfo,
} from "/static/js/pathifier_data.js";
import {
  EFFECTS, ZONE_COLORS, acuteChronic, autoGrain, bucketStart, buckets, consistency, dailyLoads, effectOf,
  hrProfile, loadOf, loadSource, polarClass, polarisation, punchCard, ratioStatus, trend,
} from "/static/js/pathifier_load.js";
import { onThemeChange, palette } from "/static/js/pathifier_theme.js";
import { clampSpan, isoDay, parseDay, zoomView } from "/static/js/pathifier_welldata.js";
import { DEC, LOCALE, tr, tpl } from "/static/js/pathifier_i18n.js";

// polarisation: easy / moderate / hard (zone colours 2, 3, 4); outdoor / indoor (blue/orange)
const POLAR = [
  { key: "easy", label: tr("Locker (Zone 1–2)"), color: ZONE_COLORS[1] },
  { key: "mid", label: tr("Mittel (Zone 3)"), color: ZONE_COLORS[2] },
  { key: "hard", label: tr("Hart (Zone 4–5)"), color: ZONE_COLORS[3] },
];
const OUTDOOR = "#1F5F99", INDOOR = "#EB6834";
const YEAR_S = 365.25 * 86400;

const LOAD_VIEWS = [
  { label: tr("Typ"), value: "type" }, { label: tr("Effekt"), value: "effect" },
  { label: tr("Zonen"), value: "zones" }, { label: tr("Kalorien"), value: "kcal" },
];
const WEEKDAYS = [0, 1, 2, 3, 4, 5, 6].map((d) => // Monday first: "Mo", "Mon"
  new Intl.DateTimeFormat(LOCALE, { weekday: "short", timeZone: "UTC" }).format(Date.UTC(2024, 0, 1 + d)).replace(".", ""));
// the time charts' buckets: "auto" = as fine as the bars still fit the chart's width
const GRAIN_OPTIONS = [
  { label: "Auto", value: "auto" }, { label: tr("Wochen"), value: "week" }, { label: tr("Monate"), value: "month" },
  { label: tr("Quartale"), value: "quarter" }, { label: tr("Jahre"), value: "year" },
];
const GRAIN_NAMES = { week: tr("Woche"), month: tr("Monat"), quarter: tr("Quartal"), year: tr("Jahr") };
const BAR_PX = 9; // the narrowest bar "auto" allows
const GRAIN_KEY = "pf-stats-grain";
const SUGGESTIONS = 8;
const edwardsOk = (a) => !!a.zones && a.zones.some((z) => z > 0);

const METRICS = [
  { value: "dist", label: "km", unit: "km", get: (it) => (it.dist ?? 0) / 1000 },
  { value: "asc", label: tr("Höhenmeter"), unit: tr("hm"), get: (it) => it.asc ?? 0 },
  { value: "count", label: tr("Anzahl"), unit: "", get: () => 1 },
  { value: "time", label: tr("Stunden"), unit: "h", get: (it) => (it.moving ?? it.dur ?? 0) / 3600 },
];
// chart colours of the current light/dark palette (pathifier_theme.js), refreshed per drawing
let SURFACE, INK, MUTED, GRID;
function useTheme() {
  ({ surface: SURFACE, ink: INK, muted: MUTED, grid: GRID } = palette());
}
useTheme();
const DAY_S = 86400;
const CELL = 11, GAP = 2;

const NUM = new Intl.NumberFormat(LOCALE, { maximumFractionDigits: 0 });
const NUM1 = new Intl.NumberFormat(LOCALE, { maximumFractionDigits: 1 });
const DAY_FORMAT = new Intl.DateTimeFormat(LOCALE, { weekday: "short", day: "2-digit", month: "long", year: "numeric" });

// stacked bars: a white edge keeps the segments apart - but on narrow bars (many months on a
// phone) the edges cover the whole bar, so below ~8 px per column the bars go without
function barStyle(color, el, columns) {
  const wide = (el?.clientWidth || 0) / Math.max(1, columns) >= 8;
  return { color, borderColor: SURFACE, borderWidth: wide ? 1 : 0 };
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

// local calendar day (the tours happened in the viewer's time zone, near enough)
function dayKey(ts) {
  const d = new Date(ts * 1000);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

// axis label and tooltip title of a bucket (its start in ms)
function bucketLabel(k, grain) {
  const d = new Date(k), yy = String(d.getFullYear()).slice(2);
  if (grain === "week") return `${d.getDate()}.${d.getMonth() + 1}.`;
  if (grain === "quarter") return `Q${Math.floor(d.getMonth() / 3) + 1} ${yy}`;
  if (grain === "year") return String(d.getFullYear());
  return `${MONTHS[d.getMonth()]} ${yy}`;
}

function bucketTitle(k, grain) {
  const d = new Date(k);
  if (grain === "week") return tr`Woche ab ${formatDate(k / 1000)}`;
  if (grain === "quarter") return tr`${Math.floor(d.getMonth() / 3) + 1}. Quartal ${d.getFullYear()}`;
  if (grain === "year") return String(d.getFullYear());
  return `${MONTHS[d.getMonth()]} ${d.getFullYear()}`;
}

const SHORT_DATE = new Intl.DateTimeFormat(LOCALE, { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });

function compact(v) {
  if (v >= 100000) return tr`${NUM1.format(v / 1000)} Tsd.`;
  return v >= 100 ? NUM.format(v) : NUM1.format(v);
}

export default {
  template: tpl(`
  <div class="pf-stats">
    <div class="pf-stats-filters">
      <!-- substring of the title, live while typing (like the map); below it the existing
           titles that contain the text, a tap takes one over whole -->
      <q-input v-model="text" dense outlined clearable placeholder="Nach Titel filtern" debounce="150"
               class="pf-stats-search" @focus="textFocus = true" @keydown.enter="textFocus = false"
               @keydown.esc="textFocus = false" aria-label="Nach Titel filtern">
        <template v-slot:prepend><q-icon name="search" /></template>
        <q-menu :model-value="textFocus && suggestions.length > 0" @update:model-value="(v) => { if (!v) textFocus = false; }"
                no-parent-event no-focus fit anchor="bottom left" self="top left" class="pf-suggest-menu">
          <q-list dense>
            <q-item v-for="o in suggestions" :key="o.name" clickable @click="pickText(o.name)">
              <q-item-section><q-item-label class="pf-suggest">{{ o.pre }}<b>{{ o.hit }}</b>{{ o.post }}</q-item-label></q-item-section>
              <q-item-section side>{{ o.count }}×</q-item-section>
            </q-item>
          </q-list>
        </q-menu>
      </q-input>
      <q-btn-dropdown flat dense no-caps icon="category" :label="typesLabel" class="pf-stats-typepick">
        <q-list dense style="min-width: 220px">
          <q-item v-for="t in presentTypes" :key="t.key" tag="label" clickable>
            <q-item-section avatar><q-checkbox dense :model-value="activeTypes.includes(t.key)"
              @update:model-value="toggleType(t.key)" /></q-item-section>
            <q-item-section><q-item-label><span class="pf-swatch" :style="{ background: t.color }"></span>{{ t.name }}</q-item-label></q-item-section>
          </q-item>
          <q-separator />
          <q-item>
            <q-btn flat dense no-caps label="Alle" :disable="activeTypes.length === presentTypes.length" @click="allTypes(true)" />
            <q-btn flat dense no-caps label="Keine" :disable="!activeTypes.length" @click="allTypes(false)" />
          </q-item>
        </q-list>
      </q-btn-dropdown>
      <q-btn flat dense no-caps icon="tune" label="Optionen" class="pf-stats-options">
        <q-menu anchor="bottom right" self="top right">
          <div class="q-pa-md pf-stats-optmenu">
            <div class="text-caption">Einteilung der Diagramme</div>
            <q-btn-toggle v-model="grain" :options="grainOptions" no-caps unelevated dense rounded size="sm"
                          toggle-color="primary" color="white" text-color="grey-8" class="q-mt-xs pf-stats-grain" />
            <div class="pf-muted text-caption q-mt-xs">Auto: so fein, wie die Balken noch lesbar sind –
              über Jahre Monate oder Quartale, über wenige Monate Wochen.</div>
            <template v-if="mapFilter || smartFolders.length">
              <div class="text-caption q-mt-md">Filter übernehmen</div>
              <q-list dense>
                <q-item v-if="mapFilter" clickable v-close-popup @click="applyFilter(mapFilter, 'Filter der Karte')">
                  <q-item-section avatar><q-icon name="map" size="18px" /></q-item-section>
                  <q-item-section>Filter der Karte</q-item-section>
                </q-item>
                <q-item v-for="sf in smartFolders" :key="sf.id" clickable v-close-popup @click="applyFilter(sf.filter, sf.name)">
                  <q-item-section avatar><q-icon name="filter_alt" size="18px" /></q-item-section>
                  <q-item-section>{{ sf.name }}</q-item-section>
                </q-item>
              </q-list>
            </template>
          </div>
        </q-menu>
      </q-btn>
      <q-chip v-if="extraLabel" removable dense @remove="clearExtra" class="pf-stats-extra">{{ extraLabel }}</q-chip>
      <q-space />
      <q-btn v-if="filterActive" flat dense round icon="restart_alt" @click="reset" aria-label="Filter zurücksetzen">
        <q-tooltip>Filter zurücksetzen</q-tooltip></q-btn>
    </div>

    <!-- the period like on the map and in the health tab: presets, then drag freely -->
    <div v-if="history.days > 1" class="pf-stats-period pf-well-scrub">
      <div class="pf-stats-period-head">
        <q-select :model-value="period" @update:model-value="setPeriod" :options="periodOptions" dense borderless
                  emit-value map-options options-dense class="pf-stats-preset" aria-label="Zeitraum" />
        <q-space />
        <span class="pf-muted text-caption">{{ scrubLabel }}</span>
        <q-btn v-if="zoomed" flat round dense size="xs" icon="zoom_out_map" @click="view = { min: 0, max: history.days - 1 }"
               aria-label="Ganzen Zeitraum zeigen"><q-tooltip>Ganze Geschichte auf dem Regler zeigen</q-tooltip></q-btn>
      </div>
      <svg class="pf-histogram" :viewBox="'0 0 ' + hist.n + ' 30'" preserveAspectRatio="none" aria-hidden="true">
        <rect v-for="b in hist.bars" :key="b.i" :x="b.i + 0.1" width="0.8" :y="30 - b.h" :height="b.h"
              :class="b.in ? 'pf-bar-in' : 'pf-bar-out'" />
      </svg>
      <!-- keyed by the view: Quasar keeps the old handle ratios when only min/max change -->
      <q-range :key="view.min + '-' + view.max" :model-value="scrubModel" @update:model-value="(v) => (scrub = v)"
               @change="commitScrub" :min="view.min" :max="view.max" :step="1" :drag-range="rangeDrag" dense
               color="primary" class="pf-well-scrubber pf-range pf-stats-scrubber" :class="{ 'pf-range--zoomed': zoomed }"
               aria-label="Zeitraum" />
    </div>

    <div v-if="loading" class="pf-muted q-pa-md"><q-spinner size="16px" color="primary" /> Lade Daten…</div>
    <div v-else-if="!totals.count" class="pf-muted q-pa-md">Keine {{ countLabel }} für diesen Filter.</div>
    <template v-else>
      <div class="pf-kpis">
        <div class="pf-kpi"><div class="pf-kpi-label">{{ countLabel }}</div><div class="pf-kpi-value">{{ fmt(totals.count) }}</div>
          <div v-if="totals.noTrack" class="pf-kpi-sub">davon {{ fmt(totals.noTrack) }} ohne Strecke</div></div>
        <div class="pf-kpi"><div class="pf-kpi-label">Distanz</div><div class="pf-kpi-value">{{ fmt(totals.dist) }} <span>km</span></div>
          <div class="pf-kpi-sub" v-if="totals.withDist">Ø {{ fmt1(totals.dist / totals.withDist) }} km pro Tour</div></div>
        <div class="pf-kpi"><div class="pf-kpi-label">Aufstieg</div><div class="pf-kpi-value">{{ fmt(totals.asc) }} <span>hm</span></div>
          <div class="pf-kpi-sub">{{ everest }}</div></div>
        <div class="pf-kpi"><div class="pf-kpi-label">In Bewegung</div><div class="pf-kpi-value">{{ fmt(totals.time) }} <span>h</span></div>
          <div class="pf-kpi-sub">an {{ fmt(activeDays) }} Tagen</div></div>
      </div>

      <section class="pf-card">
        <div class="pf-card-head">
          <div class="pf-section-title">{{ metricLabel }} pro {{ grainName }}</div>
          <q-space />
          <q-btn-toggle v-model="metric" :options="metrics" no-caps unelevated dense rounded size="sm"
                        toggle-color="primary" color="white" text-color="grey-8" class="pf-metric-toggle" />
          <q-btn flat dense round size="sm" :icon="showTable ? 'bar_chart' : 'table_rows'" @click="showTable = !showTable"
                 :aria-label="showTable ? 'Diagramm' : 'Tabelle'"><q-tooltip>{{ showTable ? 'Diagramm' : 'Als Tabelle' }}</q-tooltip></q-btn>
        </div>
        <div class="pf-legend">
          <span v-for="t in chartTypes" :key="t.key"><i :style="{ background: t.color }"></i>{{ t.name }}</span>
        </div>
        <div v-show="!showTable" ref="chart" class="pf-stats-chart"></div>
        <div v-if="showTable" class="pf-table-wrap">
          <table class="pf-table">
            <thead><tr><th>{{ grainName }}</th><th v-for="t in chartTypes" :key="t.key">{{ t.name }}</th><th>Summe</th></tr></thead>
            <tbody><tr v-for="row in tableRows" :key="row.label">
              <td>{{ row.label }}</td><td v-for="(v, i) in row.values" :key="i">{{ v ? fmt1(v) : '–' }}</td><td><b>{{ fmt1(row.total) }}</b></td>
            </tr></tbody>
          </table>
        </div>
      </section>

      <section v-if="loadRows.length" class="pf-card" data-pf="load">
        <div class="pf-card-head">
          <div class="pf-section-title">{{ loadTitle }}</div>
          <q-space />
          <q-btn-toggle v-model="loadView" :options="loadViews" no-caps unelevated dense rounded size="sm"
                        toggle-color="primary" color="white" text-color="grey-8" class="pf-metric-toggle" />
        </div>
        <div v-if="acwr" class="pf-acwr">
          <span>Letzte 7 Tage <b>{{ fmt(acwr.acute) }}</b></span>
          <span>Ø Woche (28 Tage) <b>{{ fmt(acwr.chronic) }}</b></span>
          <span :class="'pf-acwr-' + acwr.status.key">Verhältnis <b>{{ acwr.ratio != null ? fmt1(acwr.ratio) : '–' }}</b>
            · {{ acwr.status.text }}<q-tooltip max-width="320px">Belastung der letzten 7 Tage im Verhältnis zum
            Wochenschnitt der letzten 28 Tage{{ acwr.until }}. Zwischen 0,8 und 1,3 passt die Steigerung, ab etwa 1,5
            steigt die Belastung schneller, als der Körper sich anpasst.</q-tooltip></span>
        </div>
        <div class="pf-legend">
          <span v-for="c in loadSeries.cats" :key="c.key"><i :style="{ background: c.color }"></i>{{ c.name }}
            <q-tooltip v-if="c.hint">{{ c.hint }}</q-tooltip></span>
          <span v-if="loadSeries.chronic"><i class="pf-legend-line"></i>Ø 4 Wochen</span>
        </div>
        <div v-if="loadSeries.empty" class="pf-muted q-pa-md pf-load-empty">{{ loadEmpty }}</div>
        <div v-else ref="load" class="pf-stats-chart"></div>
        <div class="pf-muted text-xs">{{ loadNote }}</div>
      </section>

      <section v-if="polar" class="pf-card" data-pf="polar">
        <div class="pf-card-head">
          <div class="pf-section-title">Intensitätsverteilung</div>
          <q-space />
          <span class="pf-muted text-xs">{{ polar.cls.text }}</span>
        </div>
        <div class="pf-zones pf-polar-bar">
          <div v-for="p in polar.parts" :key="p.key" :style="{ flex: p.share + ' 1 0', background: p.color }">
            <q-tooltip>{{ p.label }}: {{ fmt(p.share * 100) }} % · {{ fmt1(p.hours) }} h</q-tooltip></div>
        </div>
        <div class="pf-legend q-mt-xs">
          <span v-for="p in polar.parts" :key="p.key"><i :style="{ background: p.color }"></i>{{ p.label }} {{ fmt(p.share * 100) }} %</span>
        </div>
        <div ref="polarChart" class="pf-stats-chart pf-chart-small"></div>
        <div class="pf-muted text-xs">Zeit in den Herzfrequenz-Zonen. Ausdauer gilt als gut verteilt, wenn rund
          80 % locker sind und der Rest eher hart als mittel („polarisiert“).</div>
      </section>

      <section v-if="loops.length" class="pf-card" data-pf="loops">
        <div class="pf-card-head">
          <div class="pf-section-title">Fitness auf deinen Hausrunden</div>
          <q-space />
          <q-btn-dropdown v-if="loops.length > 1" flat dense no-caps :label="loop ? loop.name : ''" class="pf-loop-pick">
            <q-list dense>
              <q-item v-for="g in loops" :key="g.id" clickable v-close-popup @click="loopId = g.id"
                      :active="loop && g.id === loop.id" :class="'pf-loop-item pf-loop-item-' + g.id">
                <q-item-section avatar><q-icon name="repeat" size="18px" /></q-item-section>
                <q-item-section>{{ g.name }}</q-item-section>
                <q-item-section side>{{ g.points.length }}×</q-item-section>
                <!-- the default: the card opens with it (per user, all devices) -->
                <q-item-section side>
                  <q-btn flat round dense size="sm" :icon="g.id === defaultLoopId ? 'star' : 'star_border'"
                         :color="g.id === defaultLoopId ? 'amber-8' : 'grey-6'" class="pf-loop-default"
                         :aria-label="g.id === defaultLoopId ? 'Standard' : 'Als Standard'"
                         @click.stop="setDefaultLoop(g.id)">
                    <q-tooltip>{{ g.id === defaultLoopId ? 'Standard – öffnet immer mit dieser Runde' : 'Als Standard' }}</q-tooltip>
                  </q-btn>
                </q-item-section>
              </q-item>
            </q-list>
          </q-btn-dropdown>
          <span v-else class="pf-muted text-xs">{{ loop?.name }}</span>
        </div>
        <div v-if="loopStats" class="pf-acwr">
          <span>Zuletzt <b>{{ fmt2(loopStats.last) }}</b> m pro Herzschlag</span>
          <span v-if="loopStats.change != null" :class="loopStats.change >= 0 ? 'pf-acwr-ok' : 'pf-acwr-high'">
            Trend <b>{{ (loopStats.change >= 0 ? '+' : '−') + fmt1(Math.abs(loopStats.change)) }} %</b> pro Jahr</span>
          <span>{{ loopStats.n }} Touren mit Puls</span>
        </div>
        <div v-if="loopStats" ref="loopChart" class="pf-stats-chart pf-chart-small"></div>
        <div v-else class="pf-muted q-pa-sm">Zu wenige Touren mit Puls in diesem Zeitraum.</div>
        <div class="pf-muted text-xs">Gleiche Runde, gleiche Strecke: Mehr Meter pro Herzschlag heißt, das gleiche
          Tempo kostet weniger Puls. Wetter und Tagesform streuen – entscheidend ist die Linie.</div>
      </section>

      <section class="pf-card">
        <div class="pf-card-head">
          <div class="pf-section-title">Kalender</div>
          <q-space />
          <q-btn v-if="calYears.length > 1" flat dense round size="sm" icon="chevron_left" :disable="calYearIndex <= 0" @click="calYearIndex--" aria-label="Jahr zurück" />
          <div class="pf-cal-year">{{ calYear }}</div>
          <q-btn v-if="calYears.length > 1" flat dense round size="sm" icon="chevron_right" :disable="calYearIndex >= calYears.length - 1" @click="calYearIndex++" aria-label="Jahr vor" />
        </div>
        <div class="pf-cal-scroll" ref="cal">
          <svg :width="cal.width" :height="cal.height" class="pf-cal" role="img" :aria-label="'Aktive Tage ' + calYear">
            <text v-for="m in cal.months" :key="m.x" :x="m.x" y="9" class="pf-cal-label">{{ m.label }}</text>
            <text v-for="d in cal.weekdays" :key="d.y" x="0" :y="d.y" class="pf-cal-label">{{ d.label }}</text>
            <rect v-for="c in cal.cells" :key="c.key" :x="c.x" :y="c.y" :width="cal.cell" :height="cal.cell" rx="2"
                  :fill="c.fill" :class="{ 'pf-cal-hit': c.n }"
                  @mouseenter="hoverDay(c, $event)" @mouseleave="hover = null" @click="pickDay(c)" />
          </svg>
          <div v-if="hover" class="pf-tip" :class="{ 'pf-tip--above': hover.above }" :style="{ left: hover.x + 'px', top: hover.y + 'px' }">
            <b>{{ hover.title }}</b><br>{{ hover.text }}
          </div>
        </div>
        <div class="pf-cal-foot">
          <span class="pf-muted">{{ fmt(calStats.days) }} aktive Tage · längste Serie {{ calStats.streak }} Tage</span>
          <q-space />
          <span class="pf-muted">weniger</span>
          <i v-for="c in [theme.empty, ...theme.ramp]" :key="c" class="pf-cal-key" :style="{ background: c }"></i>
          <span class="pf-muted">mehr {{ calUnit }}</span>
        </div>
        <div v-if="picked" class="pf-day-list">
          <div class="text-sm text-weight-medium">{{ picked.title }}</div>
          <q-item v-for="it in picked.items" :key="it.id" clickable dense @click="openEntry(it)">
            <q-item-section avatar><q-icon :name="it.icon" :style="{ color: it.color }" /></q-item-section>
            <q-item-section><q-item-label>{{ it.name || 'Ohne Titel' }}</q-item-label>
              <q-item-label caption>{{ it.caption }}</q-item-label></q-item-section>
          </q-item>
        </div>
      </section>

      <section v-if="punch.max" class="pf-card" data-pf="punch">
        <div class="pf-card-head">
          <div class="pf-section-title">Wann trainierst du?</div>
          <q-space />
          <span class="pf-muted text-xs">{{ punch.top }}</span>
        </div>
        <svg :viewBox="'0 0 ' + punch.width + ' ' + punch.height" class="pf-punch" role="img" aria-label="Wochentag und Uhrzeit">
          <text v-for="h in [0, 6, 12, 18]" :key="'h' + h" :x="punch.left + h * punch.step + punch.step / 2" y="10"
                class="pf-cal-label" text-anchor="middle">{{ h }} Uhr</text>
          <text v-for="(d, i) in weekdays" :key="d" x="0" :y="punch.top0 + i * punch.step + punch.step / 2 + 4" class="pf-cal-label">{{ d }}</text>
          <template v-for="(row, i) in punch.cells" :key="'r' + i">
            <circle v-for="(c, h) in row" :key="h" :cx="punch.left + h * punch.step + punch.step / 2"
                    :cy="punch.top0 + i * punch.step + punch.step / 2" :r="c.r" :fill="c.n ? theme.dot : theme.empty">
              <title>{{ weekdays[i] }} {{ h }}–{{ h + 1 }} Uhr: {{ c.n }} × · {{ fmt1(c.h) }} h</title>
            </circle>
          </template>
        </svg>
      </section>

      <section v-if="outdoor" class="pf-card" data-pf="outdoor">
        <div class="pf-card-head">
          <div class="pf-section-title">Draußen und drinnen</div>
          <q-space />
          <span class="pf-muted text-xs">{{ fmt(outdoor.share * 100) }} % der Zeit draußen</span>
        </div>
        <div class="pf-legend">
          <span><i :style="{ background: '${OUTDOOR}' }"></i>Draußen (mit Strecke)</span>
          <span><i :style="{ background: '${INDOOR}' }"></i>Drinnen (ohne Strecke)</span>
        </div>
        <div ref="outdoorChart" class="pf-stats-chart pf-chart-small"></div>
      </section>

      <section v-if="steady" class="pf-card" data-pf="steady">
        <div class="pf-section-title q-mb-sm">Regelmäßigkeit</div>
        <div class="pf-kpis pf-kpis-small">
          <div class="pf-kpi"><div class="pf-kpi-label">Aktive Wochen</div>
            <div class="pf-kpi-value">{{ steady.activeWeeks }} <span>von {{ steady.weeks }}</span></div>
            <div class="pf-kpi-sub">Ø {{ fmt1(steady.daysPerWeek) }} Trainingstage pro Woche</div></div>
          <div class="pf-kpi"><div class="pf-kpi-label">Aktuelle Serie</div>
            <div class="pf-kpi-value">{{ steady.currentStreak }} <span>{{ steady.currentStreak === 1 ? 'Woche' : 'Wochen' }}</span></div>
            <div class="pf-kpi-sub">Wochen mit Training in Folge</div></div>
          <div class="pf-kpi"><div class="pf-kpi-label">Längste Serie</div>
            <div class="pf-kpi-value">{{ steady.longestStreak }} <span>{{ steady.longestStreak === 1 ? 'Woche' : 'Wochen' }}</span></div>
            <div class="pf-kpi-sub">im Zeitraum</div></div>
          <div class="pf-kpi"><div class="pf-kpi-label">Längste Pause</div>
            <div class="pf-kpi-value">{{ steady.gap.days }} <span>Tage</span></div>
            <div class="pf-kpi-sub">{{ steady.gapText }}</div></div>
        </div>
      </section>

      <section class="pf-card">
        <div class="pf-section-title q-mb-sm">Rekorde</div>
        <div class="pf-records">
          <div v-for="r in records" :key="r.label" class="pf-record" :class="{ 'pf-record-link': r.id }"
               @click="r.id && $emit('open', { id: r.id })">
            <div class="pf-kpi-label">{{ r.label }}</div>
            <div class="pf-record-value">{{ r.value }}</div>
            <div class="pf-record-sub">
              <q-icon v-if="r.icon" :name="r.icon" size="14px" :style="{ color: r.color }" /> {{ r.sub }}
            </div>
          </div>
        </div>
        <div class="pf-table-wrap q-mt-md">
          <table class="pf-table">
            <thead><tr><th>Typ</th><th>Anzahl</th><th>km</th><th>hm</th><th>Stunden</th><th>Längste</th><th>Meiste hm</th></tr></thead>
            <tbody><tr v-for="row in typeRows" :key="row.key">
              <td><span class="pf-swatch" :style="{ background: row.color }"></span>{{ row.name }}</td>
              <td>{{ fmt(row.count) }}</td><td>{{ fmt(row.dist) }}</td><td>{{ fmt(row.asc) }}</td><td>{{ fmt(row.time) }}</td>
              <td><a v-if="row.longest.id" class="pf-link" @click="$emit('open', { id: row.longest.id })">{{ fmt1(row.longest.v) }} km</a><span v-else>–</span></td>
              <td><a v-if="row.highest.id" class="pf-link" @click="$emit('open', { id: row.highest.id })">{{ fmt(row.highest.v) }} hm</a><span v-else>–</span></td>
            </tr></tbody>
          </table>
        </div>
      </section>
    </template>
  </div>`),

  props: {
    dataUrl: { type: String, default: "/api/overview" },
    activitiesUrl: { type: String, default: null }, // Garmin's summaries (own activities)
    loopsUrl: { type: String, default: null }, // fitness on the home loops (own groups)
    cacheKey: String,
    smartFolders: { type: Array, default: () => [] },
    defaultLoop: { type: Number, default: null }, // the home loop the card opens with
  },

  emits: ["open", "bar", "activity", "default-loop"],

  data() {
    let grain = "auto";
    try {
      const saved = localStorage.getItem(GRAIN_KEY);
      if (GRAIN_OPTIONS.some((g) => g.value === saved)) grain = saved;
    } catch { /* private mode: the default */ }
    return {
      loading: true,
      version: 0, // bumped when the items change (they live outside Vue's reactivity)
      types: [],
      text: "",
      period: "all", // "all", "90d", "12m", a year or "custom" (the slider's span)
      span: null, // period "custom": {from, to} as ISO days
      scrub: null, // {min, max} (day indices) while the slider is dragged
      view: { min: 0, max: 0 }, // the part of the history the slider shows (zoom)
      textFocus: false, // the title suggestions show while the search field has the focus
      activeTypes: [],
      extra: null, // distance/duration/date bounds from a map filter or smart folder
      extraLabel: "",
      metric: "dist",
      grain, // "auto" or a fixed bucket, for all time charts
      grainOptions: GRAIN_OPTIONS,
      chartWidth: 0,
      showTable: false,
      calYearIndex: 0,
      hover: null,
      picked: null,
      calWidth: 0,
      mapFilter: null,
      theme: palette(), // light or dark (the calendar's ramp, the punch card)
      activities: [], // Garmin's summaries (own activities, also without a track)
      loadView: "type",
      loadViews: LOAD_VIEWS,
      loopGroups: [], // [{id, name, type, points: [[start, m per beat, item id]]}]
      loopId: null,
      defaultLoopId: this.defaultLoop,
      weekdays: WEEKDAYS,
      metrics: METRICS.map((m) => ({ label: m.label, value: m.value })),
    };
  },

  computed: {
    allTracks() {
      void this.version;
      if (!this.store) return []; // watchers evaluate before created()
      // statistics count what was done: planned routes stay out; Garmin activities without a
      // track (kind "activity", no geometry) count as well, but are never on the map
      const tracks = [...this.store.visible()].filter((it) => it.kind === "track" && it.geom && !it.plan);
      return tracks.concat(this.noTrack);
    },
    // Garmin activities without a track, shaped like overview items
    noTrack() {
      void this.version;
      return (this.activities || []).filter((a) => a.item == null).map((a) => ({
        id: `g${a.aid}`, aid: a.aid, kind: "activity", type: a.type, start: a.start, dist: a.dist,
        dur: a.dur, moving: a.moving, asc: a.asc, name: a.name, geom: null,
      }));
    },
    countLabel() {
      return this.noTrack.length ? tr("Aktivitäten") : tr("Touren");
    },
    presentTypes() {
      const keys = new Set(this.allTracks.map((it) => typeInfo(this.types, it.type).key));
      return this.types.filter((t) => keys.has(t.key)).sort((a, b) => (a.ord ?? 99) - (b.ord ?? 99));
    },
    years() {
      const ys = new Set(this.allTracks.filter((it) => it.start != null).map((it) => new Date(it.start * 1000).getFullYear()));
      return [...ys].sort();
    },
    periodOptions() {
      const out = [
        { label: tr("Alles"), value: "all" },
        { label: tr("Letzte 90 Tage"), value: "90d" },
        { label: tr("Letzte 12 Monate"), value: "12m" },
        ...[...this.years].reverse().map((y) => ({ label: String(y), value: String(y) })),
      ];
      if (this.period === "custom") out.push({ label: tr("Eigener Zeitraum"), value: "custom", disable: true });
      return out;
    },
    typesLabel() {
      const on = this.activeTypes.length, all = this.presentTypes.length;
      if (on === all) return tr("Alle Typen");
      if (on <= 2) return this.presentTypes.filter((t) => this.activeTypes.includes(t.key)).map((t) => t.name).join(", ") || tr("Keine Typen");
      return tr`${on} von ${all} Typen`;
    },
    // the effective filter, in the map's format (see matchesFilter)
    filter() {
      const f = { text: (this.text || "").trim().toLowerCase(), pois: false, ...(this.extra || {}) };
      f.types = this.activeTypes.length === this.presentTypes.length ? null : this.activeTypes;
      if (this.period === "custom" && this.span) {
        f.from = parseDay(this.span.from) / 1000;
        f.to = parseDay(this.span.to) / 1000 + DAY_S;
      } else if (this.period === "90d") {
        const today = Math.floor(Date.now() / 1000 / DAY_S) * DAY_S;
        f.from = today - 89 * DAY_S;
        f.to = today + DAY_S;
      } else if (this.period === "12m") {
        const now = new Date();
        f.from = Date.UTC(now.getUTCFullYear() - 1, now.getUTCMonth() + 1, 1) / 1000;
        f.to = Date.UTC(now.getUTCFullYear(), now.getUTCMonth() + 1, 1) / 1000;
      } else if (/^\d{4}$/.test(this.period)) {
        const y = Number(this.period);
        f.from = Date.UTC(y, 0, 1) / 1000;
        f.to = Date.UTC(y + 1, 0, 1) / 1000;
      }
      return f;
    },
    filterActive() {
      return !!this.text || this.period !== "all" || !!this.extra || this.activeTypes.length !== this.presentTypes.length;
    },
    // existing titles containing the typed text, those starting with it first, then the most
    // frequent (counted among the other filters); none once the text is a whole title
    suggestions() {
      const q = (this.text || "").trim().toLowerCase();
      if (!q) return [];
      const f = { ...this.filter, text: "" };
      const counts = new Map();
      for (const it of this.allTracks) {
        const name = (it.name || "").trim();
        const i = name.toLowerCase().indexOf(q);
        if (i < 0 || !matchesFilter(it, f, typeInfo(this.types, it.type).key)) continue;
        const key = name.toLowerCase();
        const c = counts.get(key) || { name, i, count: 0 };
        c.count++;
        counts.set(key, c);
      }
      if (counts.size === 1 && counts.has(q)) return [];
      return [...counts.values()]
        .sort((a, b) => (b.i === 0) - (a.i === 0) || b.count - a.count || a.name.localeCompare(b.name, "de"))
        .slice(0, SUGGESTIONS)
        .map((c) => ({ ...c, pre: c.name.slice(0, c.i), hit: c.name.slice(c.i, c.i + q.length), post: c.name.slice(c.i + q.length) }));
    },
    // everything the filter lets through apart from the period (the slider's histogram)
    untimed() {
      const f = { ...this.filter, from: null, to: null };
      return this.allTracks.filter((it) => matchesFilter(it, f, typeInfo(this.types, it.type).key));
    },
    tracks() {
      const f = this.filter;
      if (f.from == null) return this.untimed;
      return this.untimed.filter((it) => it.start != null && it.start >= f.from && it.start < f.to);
    },
    // the slider's days (UTC): from the first activity to today
    history() {
      const starts = this.allTracks.filter((it) => it.start != null).map((it) => it.start);
      if (!starts.length) return { start: 0, days: 0 };
      const first = Math.floor(Math.min(...starts) / DAY_S);
      const today = Math.max(Math.floor(Date.now() / 1000 / DAY_S), Math.floor(Math.max(...starts) / DAY_S));
      return { start: first * DAY_S, days: today - first + 1 };
    },
    // the period as day indices on the slider
    win() {
      const { start, days } = this.history, f = this.filter;
      if (f.from == null) return { from: 0, to: days - 1 };
      const clamp = (i) => Math.max(0, Math.min(days - 1, i));
      return { from: clamp(Math.floor((f.from - start) / DAY_S)), to: clamp(Math.ceil((f.to - start) / DAY_S) - 1) };
    },
    scrubModel() {
      return this.scrub || { min: this.win.from, max: this.win.to };
    },
    scrubLabel() {
      const { min, max } = this.scrubModel;
      const n = max - min + 1;
      const len = n >= 730 ? tr`${(n / 365.25).toFixed(1).replace(".", DEC)} Jahre`
        : n >= 60 ? tr`${Math.round(n / 30.4)} Monate` : tr`${n} Tage`;
      const day = (i) => SHORT_DATE.format((this.history.start + i * DAY_S) * 1000);
      return `${day(min)} – ${day(max)} · ${len}`;
    },
    // dragging the whole span only while there is room to move it (see the health tab)
    rangeDrag() {
      const { min, max } = this.scrubModel;
      return (max - min + 1) / Math.max(1, this.view.max - this.view.min + 1) < 0.9;
    },
    zoomed() {
      return this.history.days > 1 && (this.view.min > 0 || this.view.max < this.history.days - 1);
    },
    // activities over the slider's visible part, about a hundred bars
    hist() {
      const { start } = this.history, { min, max } = this.view;
      const per = Math.max(1, Math.ceil((max - min + 1) / 100));
      const n = Math.max(1, Math.ceil((max - min + 1) / per));
      const counts = new Array(n).fill(0);
      for (const it of this.untimed) {
        if (it.start == null) continue;
        const b = Math.floor((Math.floor((it.start - start) / DAY_S) - min) / per);
        if (b >= 0 && b < n) counts[b]++;
      }
      const top = Math.max(1, ...counts);
      const sel = this.scrubModel;
      return {
        n,
        bars: counts.map((c, i) => ({ i, h: c ? 2 + 28 * Math.sqrt(c / top) : 0,
                                      in: min + (i + 1) * per - 1 >= sel.min && min + i * per <= sel.max }))
          .filter((b) => b.h),
      };
    },
    // the time charts' bucket: fixed, or as fine as the bars fit the chart's width
    effGrain() {
      if (this.grain !== "auto") return this.grain;
      const f = this.filter, now = Date.now() / 1000;
      const from = f.from ?? this.history.start;
      const to = f.to != null ? Math.min(f.to - 1, now) : now;
      return autoGrain(from, to, Math.max(12, Math.floor((this.chartWidth - 70) / BAR_PX)));
    },
    grainName() {
      return GRAIN_NAMES[this.effGrain];
    },
    totals() {
      const t = { count: 0, dist: 0, asc: 0, time: 0, withDist: 0, noTrack: 0 };
      for (const it of this.tracks) {
        t.count++;
        if (it.kind === "activity") t.noTrack++;
        if (it.dist) t.withDist++;
        t.dist += (it.dist ?? 0) / 1000;
        t.asc += it.asc ?? 0;
        t.time += (it.moving ?? it.dur ?? 0) / 3600;
      }
      return t;
    },
    everest() {
      const n = this.totals.asc / 8849;
      return n >= 0.1 ? `${NUM1.format(n)}× Everest` : "";
    },
    activeDays() {
      return new Set(this.tracks.filter((it) => it.start != null).map((it) => dayKey(it.start))).size;
    },
    metricLabel() {
      return { dist: tr("Kilometer"), asc: tr("Höhenmeter"), count: this.countLabel, time: tr("Stunden in Bewegung") }[this.metric];
    },
    calUnit() {
      return { dist: "km", asc: tr("hm"), count: this.countLabel, time: tr("Stunden") }[this.metric];
    },
    chartTypes() {
      const keys = new Set(this.tracks.map((it) => typeInfo(this.types, it.type).key));
      return this.presentTypes.filter((t) => keys.has(t.key));
    },
    // periods (weeks ... years, gap-free) x types
    series() {
      const m = METRICS.find((x) => x.value === this.metric);
      const dated = this.tracks.filter((it) => it.start != null);
      if (!dated.length) return { labels: [], titles: [], rows: [] };
      const grain = this.effGrain;
      const starts = dated.map((it) => it.start);
      let lo = Math.min(...starts), hi = Math.max(...starts);
      const f = this.filter;
      if (f.from != null) { // a chosen period shows all its buckets, including empty ones
        lo = Math.min(lo, f.from);
        hi = Math.max(hi, Math.min(f.to - 1, Date.now() / 1000));
      }
      const keys = buckets(lo, hi, grain);
      const at = new Map(keys.map((k, i) => [k, i]));
      const index = new Map(this.chartTypes.map((t, i) => [t.key, i]));
      const rows = keys.map((k) => ({ key: k, values: new Array(this.chartTypes.length).fill(0),
                                      ids: this.chartTypes.map(() => []) }));
      for (const it of dated) {
        const row = rows[at.get(bucketStart(it.start, grain))];
        const ti = index.get(typeInfo(this.types, it.type).key);
        row.values[ti] += m.get(it);
        // a click on the bar lists these tours (activities without a track have no map)
        if (it.kind !== "activity") row.ids[ti].push(it.id);
      }
      return { labels: keys.map((k) => bucketLabel(k, grain)), titles: keys.map((k) => bucketTitle(k, grain)), rows };
    },
    // Garmin's summaries that pass the filter apart from its time range (the acute/chronic
    // load needs the weeks before the period); hidden activities stay out like on the map
    loadAll() {
      void this.version;
      const f = { ...this.filter, from: null, to: null };
      return this.activities.filter((a) => {
        if (a.start == null) return false;
        if (a.item > 0 && this.store?.items.get(a.item)?.hidden) return false;
        return matchesFilter({ ...a, kind: "activity", geom: null }, f, typeInfo(this.types, a.type).key);
      });
    },
    loadRows() {
      const f = this.filter;
      return this.loadAll.filter((a) => f.from == null || (a.start >= f.from && a.start < f.to));
    },
    loadTitle() {
      const per = this.grainName;
      return { type: tr("Belastung"), effect: tr("Belastung nach Effekt"), zones: tr("Stunden in Herzfrequenz-Zonen"),
               kcal: tr("Kalorien") }[this.loadView] + tr` pro ${per}`;
    },
    // the heart rate profile for load estimates (max from the activities, rest 60)
    hrProfile() {
      return hrProfile(this.activities || []);
    },
    loadSeries() {
      const view = this.loadView;
      const prof = this.hrProfile;
      const has = (a) => (view === "zones" ? edwardsOk(a) : view === "kcal" ? a.kcal != null : loadOf(a, prof) != null);
      const rows = this.loadRows.filter(has);
      if (!rows.length) return { labels: [], cats: [], values: [], chronic: null, empty: true };
      const now = Date.now() / 1000;
      const f = this.filter;
      // without a period: from the first activity with a value (older ones would only add blank)
      const from = f.from ?? Math.min(...rows.map((a) => a.start));
      const to = f.to != null ? Math.min(f.to - 1, now) : Math.max(now, ...rows.map((a) => a.start));
      const grain = this.effGrain;
      const week = grain === "week";
      const keys = buckets(from, to, grain);
      const index = new Map(keys.map((k, i) => [k, i]));
      let cats;
      if (view === "effect") {
        const present = new Set(rows.map(effectOf));
        cats = EFFECTS.filter((e) => present.has(e.key)).map((e) => ({ key: e.key, name: e.label, color: e.color, hint: e.hint }));
      } else if (view === "zones") {
        cats = ZONE_COLORS.map((color, i) => ({ key: i, name: `Zone ${i + 1}`, color }));
      } else {
        // every type with values, also one the map has no tour of (e.g. only indoor sessions)
        const seen = new Map();
        for (const a of rows) { const t = typeInfo(this.types, a.type); seen.set(t.key, t); }
        cats = [...seen.values()].sort((a, b) => (a.ord ?? 99) - (b.ord ?? 99))
          .map((t) => ({ key: t.key, name: t.name, color: t.color }));
      }
      const ci = new Map(cats.map((c, i) => [c.key, i]));
      const values = cats.map(() => new Array(keys.length).fill(0));
      for (const a of rows) {
        const b = index.get(bucketStart(a.start, grain));
        if (b == null) continue;
        if (view === "zones") {
          (a.zones || []).forEach((s, i) => { values[i][b] += (s || 0) / 3600; });
          continue;
        }
        const v = view === "kcal" ? a.kcal : loadOf(a, prof);
        if (v == null) continue;
        const k = view === "effect" ? effectOf(a) : typeInfo(this.types, a.type).key;
        if (ci.has(k)) values[ci.get(k)][b] += v;
      }
      // only what has values in this period (types without load values, zone 5 never reached)
      const keep = cats.map((_, i) => values[i].some((v) => v > 0));
      cats = cats.filter((_, i) => keep[i]);
      const kept = values.filter((_, i) => keep[i]);
      // the chronic load (weekly average of 28 days) as a line over the weekly load bars
      let chronic = null;
      if (week && (view === "type" || view === "effect")) {
        const days = dailyLoads(this.loadAll, prof);
        chronic = keys.map((k) => Math.round(acuteChronic(days, Math.min(k + 6 * 86400000, to * 1000)).chronic));
      }
      const labels = keys.map((k) => bucketLabel(k, grain));
      const titles = keys.map((k) => bucketTitle(k, grain));
      return { labels, titles, cats, values: kept, chronic };
    },
    loadEmpty() {
      return {
        zones: tr("Keine Zeiten in Herzfrequenz-Zonen in diesem Zeitraum – Garmin liefert sie mit dem nächsten Sync (Uhr mit Puls)."),
        kcal: tr("Keine Kalorien in diesem Zeitraum."),
      }[this.loadView] ?? tr("Keine Belastungswerte in diesem Zeitraum – dafür braucht es Pulsdaten (Garmins Werte kommen mit dem nächsten Sync).");
    },
    acwr() {
      if (this.loadView === "zones" || this.loadView === "kcal") return null;
      const days = dailyLoads(this.loadAll, this.hrProfile);
      if (!days.size) return null;
      const f = this.filter;
      const now = Date.now();
      const at = f.to != null ? Math.min(f.to * 1000 - 1, now) : now;
      const r = acuteChronic(days, at);
      return { ...r, status: ratioStatus(r.ratio), until: at < now - 86400000 ? tr` (bis ${formatDate(at / 1000)})` : "" };
    },
    loadNote() {
      if (this.loadView === "kcal") return tr("Kalorien laut Garmin (Gesamtverbrauch während der Aktivität).");
      if (this.loadView === "zones") return tr("Zeit in Garmins Herzfrequenz-Zonen (nur Aktivitäten mit Pulsdaten).");
      const n = { garmin: 0, zones: 0, pulse: 0, none: 0 };
      for (const a of this.loadRows) n[loadSource(a, this.hrProfile) || "none"]++;
      const parts = [tr`${n.garmin} von Garmin`];
      if (n.zones) parts.push(tr`${n.zones} aus den Pulszonen`);
      if (n.pulse) parts.push(tr`${n.pulse} aus Ø-Puls und Dauer geschätzt`);
      if (n.none) parts.push(tr`${n.none} ohne Pulsdaten (zählen nicht)`);
      return tr`Belastung: ${parts.join(", ")}.` +
        (n.pulse && !n.garmin ? tr(" Garmins eigene Werte kommen mit dem nächsten Garmin-Sync.") : "");
    },
    polar() {
      const p = polarisation(this.loadRows);
      const total = p.easy + p.mid + p.hard;
      if (!total) return null;
      return {
        cls: polarClass(p),
        parts: POLAR.map((x) => ({ ...x, share: p[x.key] / total, hours: p[x.key] / 3600 })),
      };
    },
    polarSeries() {
      if (!this.polar) return null;
      const rows = this.loadRows.filter((a) => a.zones);
      const grain = this.effGrain;
      const keys = [...new Set(rows.map((a) => bucketStart(a.start, grain)))].sort((a, b) => a - b);
      const index = new Map(keys.map((k, i) => [k, i]));
      const sums = keys.map(() => ({ easy: 0, mid: 0, hard: 0 }));
      for (const a of rows) {
        const p = polarisation([a]);
        const s = sums[index.get(bucketStart(a.start, grain))];
        s.easy += p.easy; s.mid += p.mid; s.hard += p.hard;
      }
      return { labels: keys.map((k) => bucketLabel(k, grain)), titles: keys.map((k) => bucketTitle(k, grain)), sums };
    },
    // the home loops of the active types; points within the period
    loops() {
      const f = this.filter;
      const types = new Set(this.activeTypes);
      return this.loopGroups.filter((g) => !this.activeTypes.length || types.has(typeInfo(this.types, g.type).key))
        .map((g) => ({ ...g, points: g.points.filter((p) => f.from == null || (p[0] >= f.from && p[0] < f.to)) }))
        .filter((g) => g.points.length);
    },
    loop() {
      return this.loops.find((g) => g.id === this.loopId) || this.loops.find((g) => g.id === this.defaultLoopId)
        || this.loops[0] || null;
    },
    loopStats() {
      const pts = this.loop?.points || [];
      if (pts.length < 2) return null;
      const t = trend(pts.map((p) => [p[0], p[1]]));
      const mean = pts.reduce((s, p) => s + p[1], 0) / pts.length;
      const span = pts[pts.length - 1][0] - pts[0][0];
      // a trend needs some time: under two months it would be noise
      const change = t && span > 60 * 86400 ? (100 * t.slope * YEAR_S) / mean : null;
      return { n: pts.length, last: pts[pts.length - 1][1], change, trend: t };
    },
    outdoor() {
      if (!this.noTrack.length) return null;
      const rows = this.tracks.filter((it) => it.start != null);
      const grain = this.effGrain;
      const keys = [...new Set(rows.map((it) => bucketStart(it.start, grain)))].sort((a, b) => a - b);
      if (!keys.length) return null;
      const index = new Map(keys.map((k, i) => [k, i]));
      const out = keys.map(() => 0), inn = keys.map(() => 0);
      for (const it of rows) {
        const h = (it.moving ?? it.dur ?? 0) / 3600;
        (it.kind === "activity" ? inn : out)[index.get(bucketStart(it.start, grain))] += h;
      }
      const sumOut = out.reduce((a, b) => a + b, 0), sumIn = inn.reduce((a, b) => a + b, 0);
      if (!sumIn) return null;
      return { labels: keys.map((k) => bucketLabel(k, grain)), titles: keys.map((k) => bucketTitle(k, grain)),
               out, inn, share: sumOut / (sumOut + sumIn) };
    },
    steady() {
      const dated = this.tracks.filter((it) => it.start != null);
      if (!dated.length) return null;
      const f = this.filter;
      const now = Date.now() / 1000;
      const from = f.from ?? Math.min(...dated.map((it) => it.start));
      const to = f.to != null ? Math.min(f.to, now) : now;
      const c = consistency(dated, from, to);
      if (!c.weeks) return null;
      const gapText = c.gap.days ? `${formatDate(c.gap.from / 1000)} – ${formatDate(c.gap.to / 1000)}` : "";
      return { ...c, gapText };
    },
    punch() {
      const cells = punchCard(this.tracks);
      const max = Math.max(0, ...cells.flat().map((c) => c.n));
      const step = 26, left = 26, top0 = 16;
      let best = null;
      cells.forEach((row, i) => row.forEach((c, h) => { if (!best || c.n > best.n) best = { n: c.n, i, h }; }));
      return {
        max, step, left, top0, width: left + 24 * step, height: top0 + 7 * step,
        cells: cells.map((row) => row.map((c) => ({ ...c, r: c.n ? 3 + (step / 2 - 4) * Math.sqrt(c.n / max) : 2 }))),
        top: best && best.n ? tr`am häufigsten: ${WEEKDAYS[best.i]} ${best.h}–${best.h + 1} Uhr` : "",
      };
    },
    tableRows() {
      return this.series.rows.map((r, i) => ({
        label: this.series.titles[i], values: r.values, total: r.values.reduce((a, b) => a + b, 0),
      })).reverse();
    },
    // the years the calendar can show: all of them, or only those of the chosen period (a year
    // filter would otherwise let it page to years without a single tour)
    calYears() {
      const f = this.filter;
      if (f.from == null) return this.years;
      const a = new Date(f.from * 1000).getUTCFullYear();
      const b = new Date(Math.min(f.to - 1, Date.now() / 1000) * 1000).getUTCFullYear();
      const out = [];
      for (let y = a; y <= b; y++) if (this.years.includes(y) || y === b) out.push(y);
      return out;
    },
    calYear() {
      return this.calYears[Math.min(this.calYearIndex, this.calYears.length - 1)];
    },
    dayMap() {
      const m = METRICS.find((x) => x.value === this.metric);
      const days = new Map();
      for (const it of this.tracks) {
        if (it.start == null) continue;
        const k = dayKey(it.start);
        const d = days.get(k) || { km: 0, value: 0, time: 0, items: [] };
        d.km += (it.dist ?? 0) / 1000;
        d.value += m.get(it); // the calendar's shade follows the chart's metric
        d.time += (it.moving ?? it.dur ?? 0) / 3600;
        d.items.push(it);
        days.set(k, d);
      }
      return days;
    },
    cal() {
      const year = this.calYear;
      // cells grow with the card (11-18 px); on phones the calendar scrolls instead
      const cell = Math.max(CELL, Math.min(18, Math.floor((this.calWidth - 24) / 54) - GAP));
      const step = cell + GAP;
      const out = { cells: [], months: [], weekdays: [], width: 0, height: 7 * step + 16, cell };
      if (year == null) return out;
      const kms = [...this.dayMap.entries()].filter(([k]) => k.startsWith(`${year}-`)).map(([, d]) => d.value).sort((a, b) => a - b);
      const q = (p) => kms[Math.min(kms.length - 1, Math.floor(p * kms.length))] ?? 0;
      const cuts = [q(0.2), q(0.4), q(0.6), q(0.8)];
      const left = 22, top = 14;
      const first = new Date(year, 0, 1);
      const offset = (first.getDay() + 6) % 7; // Monday first
      for (let d = new Date(first); d.getFullYear() === year; d.setDate(d.getDate() + 1)) {
        const doy = Math.round((d - first) / (DAY_S * 1000));
        const col = Math.floor((doy + offset) / 7), row = (doy + offset) % 7;
        const k = `${year}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
        const day = this.dayMap.get(k);
        let fill = this.theme.empty;
        if (day) fill = this.theme.ramp[cuts.filter((c) => day.value > c).length];
        out.cells.push({ key: k, x: left + col * step, y: top + row * step, fill, n: day ? day.items.length : 0,
                         km: day ? day.km : 0, time: day ? day.time : 0, date: new Date(d),
                         items: day ? day.items : [] });
        if (d.getDate() === 1) out.months.push({ x: left + col * step, label: MONTHS[d.getMonth()] });
      }
      out.weekdays = [{ y: top + 1 * step + cell - 2, label: WEEKDAYS[1] }, { y: top + 3 * step + cell - 2, label: WEEKDAYS[3] },
                      { y: top + 5 * step + cell - 2, label: WEEKDAYS[5] }];
      out.width = left + 54 * step;
      return out;
    },
    calStats() {
      const days = this.cal.cells.filter((c) => c.n);
      let streak = 0, run = 0;
      for (const c of this.cal.cells) {
        run = c.n ? run + 1 : 0;
        streak = Math.max(streak, run);
      }
      return { days: days.length, streak };
    },
    records() {
      const tours = this.tracks.filter((it) => it.geom); // records are tours
      if (!tr.length) return [];
      const best = (fn, filter = () => true) => {
        let top = null, v = -Infinity;
        for (const it of tours) {
          if (!filter(it)) continue;
          const x = fn(it);
          if (x != null && x > v) { v = x; top = it; }
        }
        return top ? { it: top, v } : null;
      };
      const card = (label, r, value) => {
        if (!r) return null;
        const t = typeInfo(this.types, r.it.type);
        return { label, id: r.it.id, value: value(r.v), sub: `${r.it.name || tr("Ohne Titel")} · ${formatDate(r.it.start)}`,
                 icon: t.icon, color: t.color };
      };
      const out = [
        card(tr("Längste Tour"), best((it) => (it.dist ?? 0) / 1000), (v) => `${NUM1.format(v)} km`),
        card(tr("Meiste Höhenmeter"), best((it) => it.asc ?? 0), (v) => tr`${NUM.format(v)} hm`),
        card(tr("Längste Dauer"), best((it) => it.dur), (v) => formatDuration(v)),
        card(tr("Schnellste Tour (ab 10 km)"), best((it) => (it.dist / 1000) / ((it.moving ?? it.dur) / 3600),
             (it) => it.dist >= 10000 && (it.moving ?? it.dur) > 0), (v) => `${NUM1.format(v)} km/h`),
      ];
      // busiest month by distance
      const months = new Map();
      for (const it of tours) {
        if (it.start == null) continue;
        const d = new Date(it.start * 1000), k = d.getFullYear() * 12 + d.getMonth();
        months.set(k, (months.get(k) || 0) + (it.dist ?? 0) / 1000);
      }
      if (months.size) {
        const [k, km] = [...months.entries()].sort((a, b) => b[1] - a[1])[0];
        out.push({ label: tr("Aktivster Monat"), value: `${NUM.format(km)} km`, sub: `${MONTHS[k % 12]} ${Math.floor(k / 12)}` });
      }
      const streak = this.longestStreak();
      if (streak.n > 1) out.push({ label: tr("Längste Serie"), value: tr`${streak.n} Tage`, sub: tr`bis ${streak.end}` });
      return out.filter(Boolean);
    },
    typeRows() {
      const rows = new Map();
      for (const it of this.tracks) {
        const t = typeInfo(this.types, it.type);
        const r = rows.get(t.key) || { key: t.key, name: t.name, color: t.color, ord: t.ord ?? 99, count: 0, dist: 0, asc: 0, time: 0,
                                       longest: { v: -1 }, highest: { v: -1 } };
        const km = (it.dist ?? 0) / 1000;
        r.count++; r.dist += km; r.asc += it.asc ?? 0; r.time += (it.moving ?? it.dur ?? 0) / 3600;
        if (it.geom && km > r.longest.v) r.longest = { v: km, id: it.id }; // records: tours only
        if (it.geom && (it.asc ?? 0) > r.highest.v) r.highest = { v: it.asc ?? 0, id: it.id };
        rows.set(t.key, r);
      }
      return [...rows.values()].sort((a, b) => a.ord - b.ord);
    },
  },

  watch: {
    series() { this.renderChart(); },
    loadSeries() { this.$nextTick(() => this.renderLoad()); },
    polarSeries() { this.$nextTick(() => this.renderExtras()); },
    loopStats() { this.$nextTick(() => this.renderExtras()); },
    outdoor() { this.$nextTick(() => this.renderExtras()); },
    showTable(v) { if (!v) this.$nextTick(() => this.chart?.resize()); },
    calYears(ys) { this.calYearIndex = Math.max(0, ys.length - 1); },
    cal() { // narrow screens: show the latest weeks first
      this.$nextTick(() => { if (this.$refs.cal) this.$refs.cal.scrollLeft = this.$refs.cal.scrollWidth; });
    },
    win() { this.fitScrub(); },
    "history.days"() { this.fitScrub(); },
    grain(v) {
      try { localStorage.setItem(GRAIN_KEY, v); } catch { /* fine */ }
    },
    tracks() { this.picked = null; },
  },

  created() {
    this.store = new OverviewStore(this.dataUrl, this.cacheKey); // not reactive: thousands of items
  },

  async mounted() {
    this.mapFilter = loadLastFilter(this.cacheKey);
    await this.refresh();
    this.resizeObserver = new ResizeObserver(() => {
      this.chartWidth = this.$el.clientWidth || 0;
      this.chart?.resize();
      this.loadChart?.resize();
      for (const c of Object.values(this.extraCharts || {})) c.resize();
      this.calWidth = this.$refs.cal?.clientWidth || 0;
    });
    this.resizeObserver.observe(this.$el);
    this.fitScrub();
    // dark mode may have switched on after data() (Quasar sets it when the page mounts)
    this.theme = palette();
    this.offTheme = onThemeChange(() => {
      this.theme = palette();
      this.redraw();
    });
  },

  unmounted() {
    this.offTheme?.();
    this.resizeObserver?.disconnect();
    this.chart?.dispose();
    this.loadChart?.dispose();
    for (const c of Object.values(this.extraCharts || {})) c.dispose();
  },

  methods: {
    // a star in the loop menu: this one by default from now on (again: no default)
    setDefaultLoop(id) {
      this.defaultLoopId = this.defaultLoopId === id ? null : id;
      this.loopId = id;
      this.$emit("default-loop", { id: this.defaultLoopId });
    },
    redraw() {
      this.$nextTick(() => {
        this.renderChart();
        this.renderLoad();
        this.renderExtras();
      });
    },

    async refresh() {
      try {
        await Promise.all([this.store.load(), this.loadActivities(), this.loadLoops()]);
        this.types = this.store.types;
        const keys = new Set(this.activeTypes);
        this.version++;
        await this.$nextTick();
        this.activeTypes = keys.size ? this.presentTypes.map((t) => t.key).filter((k) => keys.has(k))
          : this.presentTypes.map((t) => t.key);
      } finally {
        this.loading = false;
      }
      await this.$nextTick();
      this.renderChart();
      this.renderLoad();
      this.renderExtras();
    },

    // Garmin's summaries (ETag: the browser revalidates, unchanged data costs a 304)
    async loadActivities() {
      if (!this.activitiesUrl) return;
      try {
        const r = await fetch(this.activitiesUrl, { cache: "no-cache", credentials: "same-origin" });
        if (!r.ok) return;
        const data = await r.json();
        this.activities = data.rows.map((row) => Object.fromEntries(data.fields.map((f, i) => [f, row[i]])));
      } catch (e) {
        /* the dashboard works without them */
      }
    },

    async loadLoops() {
      if (!this.loopsUrl) return;
      try {
        const r = await fetch(this.loopsUrl, { cache: "no-cache", credentials: "same-origin" });
        if (r.ok) this.loopGroups = (await r.json()).groups || [];
      } catch (e) {
        /* the dashboard works without them */
      }
    },

    fmt2(v) { return new Intl.NumberFormat(LOCALE, { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(v); },

    // the smaller charts (polarisation, home loops, outdoor/indoor): one instance per ref
    async drawChart(ref, option, onClick) {
      useTheme();
      const el = this.$refs[ref];
      this.extraCharts ??= {};
      if (!el) {
        this.extraCharts[ref]?.dispose();
        delete this.extraCharts[ref];
        return;
      }
      const echarts = await loadEcharts();
      if (!this.$refs[ref]) return;
      let chart = this.extraCharts[ref];
      if (!chart || chart.getDom() !== this.$refs[ref]) {
        chart?.dispose();
        chart = this.extraCharts[ref] = echarts.init(this.$refs[ref], null, { renderer: "canvas" });
        if (onClick) chart.on("click", onClick);
      }
      chart.setOption({
        animation: false,
        grid: { left: 8, right: 8, top: 12, bottom: 4, containLabel: true },
        textStyle: { fontFamily: "Inter, system-ui, sans-serif" },
        tooltip: { confine: true, backgroundColor: SURFACE, borderColor: GRID, textStyle: { color: INK, fontSize: 12 } },
        ...option,
      }, true);
    },

    renderExtras() {
      useTheme();
      if (this.loading) return;
      const axis = (labels) => ({ type: "category", data: labels, axisTick: { show: false },
        axisLine: { lineStyle: { color: GRID } }, axisLabel: { color: MUTED, fontSize: 11 } });
      const value = (fmtV) => ({ type: "value", splitLine: { lineStyle: { color: GRID } },
        axisLabel: { color: MUTED, fontSize: 11, formatter: fmtV } });
      const ps = this.polarSeries;
      if (ps) {
        const total = ps.sums.map((s) => s.easy + s.mid + s.hard || 1);
        this.drawChart("polarChart", {
          xAxis: axis(ps.labels), yAxis: { ...value((v) => `${v} %`), max: 100 },
          tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, confine: true, backgroundColor: SURFACE,
                     borderColor: GRID, textStyle: { color: INK, fontSize: 12 },
                     valueFormatter: (v) => `${NUM.format(v)} %` },
          series: POLAR.map((p) => ({ name: p.label, type: "bar", stack: "p", barMaxWidth: 24,
            itemStyle: barStyle(p.color, this.$refs.polarChart, ps.labels.length),
            data: ps.sums.map((s, i) => Math.round((100 * s[p.key]) / total[i])) })),
        });
      } else this.drawChart("polarChart");
      const ls = this.loopStats;
      if (ls) {
        const pts = this.loop.points;
        const years = pts[pts.length - 1][0] - pts[0][0] > 2 * YEAR_S;
        const series = [{ type: "scatter", name: this.loop.name, symbolSize: 8, cursor: "pointer",
          itemStyle: { color: palette().dot }, data: pts.map((p) => [p[0] * 1000, p[1], p[2]]) }];
        if (ls.trend) {
          const x0 = pts[0][0], x1 = pts[pts.length - 1][0];
          series.push({ type: "line", name: "Trend", symbol: "none", silent: true,
            lineStyle: { color: INK, width: 1.5, type: "dashed" },
            data: [[x0 * 1000, ls.trend.at(x0)], [x1 * 1000, ls.trend.at(x1)]] });
        }
        this.drawChart("loopChart", {
          xAxis: { type: "time", axisLine: { lineStyle: { color: GRID } },
                   // over more than two years: whole years only (month ticks crowd on phones)
                   minInterval: years ? 365 * 86400000 : undefined,
                   axisLabel: { color: MUTED, fontSize: 11, hideOverlap: true,
                                formatter: years ? (v) => String(new Date(v).getFullYear()) : undefined },
                   splitLine: { show: false } },
          yAxis: { ...value((v) => v.toFixed(2).replace(".", DEC)), scale: true },
          tooltip: { trigger: "item", confine: true, backgroundColor: SURFACE, borderColor: GRID,
                     textStyle: { color: INK, fontSize: 12 },
                     formatter: (p) => p.seriesType === "scatter"
                       ? tr`<b>${formatDate(p.value[0] / 1000)}</b><br>${this.fmt2(p.value[1])} m pro Herzschlag` : "" },
          series,
        }, (p) => { if (p.seriesType === "scatter" && p.value[2]) this.$emit("open", { id: p.value[2] }); });
      } else this.drawChart("loopChart");
      const od = this.outdoor;
      if (od) {
        this.drawChart("outdoorChart", {
          xAxis: axis(od.labels), yAxis: value((v) => NUM.format(v)),
          tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, confine: true, backgroundColor: SURFACE,
                     borderColor: GRID, textStyle: { color: INK, fontSize: 12 }, valueFormatter: (v) => `${NUM1.format(v)} h` },
          series: [
            { name: tr("Draußen"), type: "bar", stack: "o", barMaxWidth: 24, itemStyle: barStyle(OUTDOOR, this.$refs.outdoorChart, od.labels.length), data: od.out },
            { name: tr("Drinnen"), type: "bar", stack: "o", barMaxWidth: 24, itemStyle: barStyle(INDOOR, this.$refs.outdoorChart, od.labels.length), data: od.inn },
          ],
        });
      } else this.drawChart("outdoorChart");
    },

    openEntry(it) {
      if (it.kind === "activity") this.$emit("activity", { aid: it.aid });
      else this.$emit("open", { id: it.id });
    },

    fmt(v) { return NUM.format(v); },
    fmt1(v) { return NUM1.format(v); },

    toggleType(key) {
      this.activeTypes = this.activeTypes.includes(key) ? this.activeTypes.filter((k) => k !== key) : [...this.activeTypes, key];
    },

    allTypes(on) {
      this.activeTypes = on ? this.presentTypes.map((t) => t.key) : [];
    },

    pickText(name) {
      this.text = name;
      this.textFocus = false;
    },

    // period presets; the slider makes a "custom" one
    setPeriod(p) {
      if (p !== "custom") this.span = null;
      this.period = p;
    },
    fitScrub() {
      const { days } = this.history;
      const { from, to } = this.win;
      this.view = days > 1 ? zoomView(from, to, days, 90) : { min: 0, max: 0 };
    },
    commitScrub(v) {
      this.scrub = null;
      const { start, days } = this.history;
      if (v.min === 0 && v.max === days - 1) { this.setPeriod("all"); return; }
      const w = clampSpan(v.min, v.max, days);
      this.span = { from: isoDay((start + w.from * DAY_S) * 1000), to: isoDay((start + w.to * DAY_S) * 1000) };
      this.period = "custom";
    },

    reset() {
      this.text = "";
      this.span = null;
      this.period = "all";
      this.extra = null;
      this.extraLabel = "";
      this.activeTypes = this.presentTypes.map((t) => t.key);
    },

    clearExtra() {
      this.extra = null;
      this.extraLabel = "";
    },

    // a map filter or smart folder: text and types into the controls, the rest as one chip
    applyFilter(f, name) {
      if (!f) return;
      this.text = f.text || "";
      this.activeTypes = f.types ? this.presentTypes.map((t) => t.key).filter((k) => f.types.includes(k))
        : this.presentTypes.map((t) => t.key);
      // its time range onto the slider
      if (f.from != null && f.to != null) {
        this.span = { from: isoDay(f.from * 1000), to: isoDay((f.to - 1) * 1000) };
        this.period = "custom";
      } else this.setPeriod("all");
      const extra = {};
      for (const k of ["distMin", "distMax", "durMin", "durMax", "ascMin", "ascMax", "spdMin", "spdMax", "wx", "tempMin", "tempMax",
                       "gear", "clockFrom", "clockTo", "sunFrom", "sunTo", "timeMode"]) if (f[k] != null) extra[k] = f[k];
      this.extra = Object.keys(extra).length ? extra : null;
      this.extraLabel = this.extra ? name : "";
    },

    setFilterState(f) {
      this.applyFilter(f, tr("Smart Folder"));
    },

    longestStreak() {
      const days = [...this.dayMap.keys()].sort();
      let best = { n: 0, end: "" }, run = 0, prev = null;
      for (const k of days) {
        const t = Date.parse(`${k}T12:00:00`);
        run = prev != null && Math.round((t - prev) / (DAY_S * 1000)) === 1 ? run + 1 : 1;
        prev = t;
        if (run > best.n) best = { n: run, end: formatDate(t / 1000) };
      }
      return best;
    },

    hoverDay(c, ev) {
      const box = ev.target.closest(".pf-cal-scroll").getBoundingClientRect();
      const r = ev.target.getBoundingClientRect();
      const x = Math.min(r.left - box.left + ev.target.closest(".pf-cal-scroll").scrollLeft, box.width - 180);
      // lower rows: the tip goes above the day, else the scroll box would clip it at the bottom
      const above = r.top - box.top > box.height / 2;
      this.hover = {
        x: Math.max(0, x), y: above ? r.top - box.top - 6 : r.bottom - box.top + 6, above,
        title: DAY_FORMAT.format(c.date),
        text: c.n ? [`${c.n} ${c.n === 1 ? tr("Aktivität") : tr("Aktivitäten")}`, c.km ? `${NUM1.format(c.km)} km` : null,
                     c.time ? formatDuration(c.time * 3600) : null].filter(Boolean).join(" · ") : tr("keine Aktivität"),
      };
    },

    pickDay(c) {
      if (!c.n) return;
      if (c.n === 1) {
        this.openEntry(c.items[0]);
        return;
      }
      this.picked = {
        title: DAY_FORMAT.format(c.date),
        items: c.items.map((it) => {
          const t = typeInfo(this.types, it.type);
          return { id: it.id, aid: it.aid, kind: it.kind, name: it.name, icon: t.icon, color: t.color,
                   caption: [it.dist ? `${NUM1.format(it.dist / 1000)} km` : null, formatDuration(it.dur),
                             it.kind === "activity" ? tr("ohne Strecke") : null].filter(Boolean).join(" · ") };
        }),
      };
    },

    async renderLoad() {
      useTheme();
      const el = this.$refs.load;
      if (this.loading || !el || this.loadSeries.empty) return;
      const echarts = await loadEcharts();
      if (!this.$refs.load) return;
      if (!this.loadChart || this.loadChart.getDom() !== this.$refs.load) {
        this.loadChart?.dispose();
        this.loadChart = echarts.init(this.$refs.load, null, { renderer: "canvas" });
      }
      const { labels, titles, cats, values, chronic } = this.loadSeries;
      const unit = { type: "", effect: "", zones: " h", kcal: " kcal" }[this.loadView];
      const num = this.loadView === "zones" ? NUM1 : NUM;
      const totals = labels.map((_, i) => values.reduce((s, v) => s + v[i], 0));
      const series = cats.map((c, si) => ({
        name: c.name, type: "bar", stack: "total", barMaxWidth: 28, barCategoryGap: "22%",
        itemStyle: barStyle(c.color, this.$refs.load, labels.length),
        emphasis: { focus: "none" },
        data: values[si],
      }));
      if (chronic) {
        series.push({ name: tr("Ø 4 Wochen"), type: "line", data: chronic, symbol: "none", smooth: true, z: 5,
                      lineStyle: { color: INK, width: 1.5, type: "dashed" }, itemStyle: { color: INK } });
      }
      try {
        this.drawLoad(labels, titles, series, unit, num, totals);
      } catch (e) {
        console.error("load chart", e); // eslint-disable-line no-console
      }
      // drawn while the card was still being laid out: size it once it is
      requestAnimationFrame(() => this.loadChart?.resize());
    },

    drawLoad(labels, titles, series, unit, num, totals) {
      this.loadChart.setOption({
        animation: false,
        grid: { left: 8, right: 8, top: 12, bottom: 4, containLabel: true },
        textStyle: { fontFamily: "Inter, system-ui, sans-serif" },
        xAxis: { type: "category", data: labels, axisTick: { show: false },
                 axisLine: { lineStyle: { color: GRID } }, axisLabel: { color: MUTED, fontSize: 11 } },
        yAxis: { type: "value", splitLine: { lineStyle: { color: GRID } },
                 axisLabel: { color: MUTED, fontSize: 11, formatter: (v) => num.format(v) } },
        tooltip: {
          trigger: "axis", confine: true, backgroundColor: SURFACE, borderColor: GRID,
          textStyle: { color: INK, fontSize: 12 }, axisPointer: { type: "shadow" },
          formatter: (ps) => {
            const i = ps[0].dataIndex;
            const lines = ps.filter((p) => p.value).map((p) =>
              `<span style="display:inline-block;width:8px;height:8px;border-radius:2px;background:${p.color};margin-right:6px"></span>` +
              `${p.seriesName}: ${num.format(p.value)}${p.seriesType === "line" ? "" : unit}`);
            return `<b>${titles[i]}</b><br>${lines.join("<br>")}` +
              tr`<br><span style="color:${MUTED}">Summe: ${num.format(totals[i])}${unit}</span>`;
          },
        },
        series,
      }, true);
    },

    async renderChart() {
      useTheme();
      if (this.loading || !this.$refs.chart || !this.tracks.length) return;
      const echarts = await loadEcharts();
      if (!this.$refs.chart) return;
      if (!this.chart) {
        this.chart = echarts.init(this.$refs.chart, null, { renderer: "canvas" });
        // a bar segment (one type in one year/month): its tours in a list with a map
        this.chart.on("click", (p) => {
          const row = this.series.rows[p.dataIndex];
          const ids = row?.ids[p.seriesIndex] || [];
          if (ids.length) this.$emit("bar", { ids, title: `${p.seriesName} · ${this.series.titles[p.dataIndex]}` });
        });
      }
      const { labels, titles, rows } = this.series;
      const m = METRICS.find((x) => x.value === this.metric);
      // rounded top only on the topmost non-empty segment of each column
      const topIndex = rows.map((r) => r.values.reduce((top, v, i) => (v > 0 ? i : top), -1));
      const totals = rows.map((r) => r.values.reduce((a, b) => a + b, 0));
      const unit = m.unit ? ` ${m.unit}` : "";
      this.chart.setOption({
        animation: false,
        grid: { left: 8, right: 8, top: 12, bottom: 4, containLabel: true },
        textStyle: { fontFamily: "Inter, system-ui, sans-serif" },
        xAxis: {
          type: "category", data: labels, axisTick: { show: false },
          axisLine: { lineStyle: { color: GRID } }, axisLabel: { color: MUTED, fontSize: 11 },
        },
        yAxis: {
          type: "value", splitLine: { lineStyle: { color: GRID } },
          axisLabel: { color: MUTED, fontSize: 11, formatter: (v) => NUM.format(v) },
        },
        tooltip: {
          trigger: "item", confine: true, backgroundColor: SURFACE, borderColor: GRID,
          textStyle: { color: INK, fontSize: 12 },
          formatter: (p) => `<b>${titles[p.dataIndex]}</b><br>` +
            `<span style="display:inline-block;width:8px;height:8px;border-radius:2px;background:${p.color};margin-right:6px"></span>` +
            `${p.seriesName}: ${NUM1.format(p.value)}${unit}<br>` +
            tr`<span style="color:${MUTED}">Summe: ${NUM1.format(totals[p.dataIndex])}${unit}</span>`,
        },
        series: this.chartTypes.map((t, si) => ({
          name: t.name, type: "bar", stack: "total", barMaxWidth: 36, barCategoryGap: "28%", cursor: "pointer",
          itemStyle: barStyle(t.color, this.$refs.chart, labels.length),
          emphasis: { focus: "none", itemStyle: { borderColor: INK, borderWidth: 1 } },
          data: rows.map((r, i) => ({
            value: r.values[si],
            itemStyle: topIndex[i] === si ? { borderRadius: [4, 4, 0, 0] } : undefined,
          })),
        })),
      }, true);
    },
  },
};
