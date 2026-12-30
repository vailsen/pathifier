// Dashboard widgets for Garmin health values: resting pulse, weight, VO2max, sleep score, blood
// pressure, steps. The values come once per page view over HTTP (/api/garmin/wellness, ETag);
// period changes, widget toggles and the moving average stay in the browser. Which widgets are
// hidden and the moving average live on the server (emit "widgets", "smooth").
import {
  DAY_MS, RANGES, clampSpan, isoDay, zoomView, SMOOTH_MONTHS, firstValue, goalShare, grainFor, hasValues, lastValue, mean,
  monthsToDays, movingAverage, parseDay, points, windowFor,
} from "/static/js/pathifier_welldata.js";
import { EFFECTS, effectOf, hrProfile, loadOf, recovery } from "/static/js/pathifier_load.js";
import { onThemeChange, palette } from "/static/js/pathifier_theme.js";
import { DEC, LOCALE, tr, tpl } from "/static/js/pathifier_i18n.js";

const ORANGE = "#E08A2E";
// colours of the current light/dark palette (pathifier_theme.js), refreshed per drawing
let GREEN, GOAL, INK, MUTED, GRID, SURFACE;
function useTheme() {
  const p = palette();
  ({ accent: GREEN, ink: INK, muted: MUTED, grid: GRID, surface: SURFACE } = p);
  GOAL = p.dark ? "#77705F" : "#9A9388";
}
useTheme();
const RANGE_KEY = "pf-wellness-range";
const SPAN_KEY = "pf-wellness-span"; // the slider's own period: {from, to} as ISO days
const BODY_KEY = "pf-wellness-body";
// the weight widget's views: a smart scale also measures these (one at a time - 75 kg weight
// and 3 kg bone mass on one axis would flatten both)
const BODY = [
  { value: "weight", label: tr("Gewicht"), name: tr("Gewicht"), unit: "kg" },
  { value: "body_fat", label: tr("Körperfett"), name: tr("Körperfett"), unit: "%" },
  { value: "muscle", label: tr("Muskeln"), name: tr("Muskelmasse"), unit: "kg" },
  { value: "bone", label: tr("Knochen"), name: tr("Knochenmasse"), unit: "kg" },
  { value: "body_water", label: tr("Wasser"), name: tr("Körperwasser"), unit: "%" },
  { value: "bmi", label: "BMI", name: "BMI", unit: "" },
];

const NUM = new Intl.NumberFormat(LOCALE, { maximumFractionDigits: 0 });
const NUM1 = new Intl.NumberFormat(LOCALE, { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const DAY = new Intl.DateTimeFormat(LOCALE, { weekday: "short", day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });
const SHORT = new Intl.DateTimeFormat(LOCALE, { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
const MONTH = new Intl.DateTimeFormat(LOCALE, { month: "long", year: "numeric", timeZone: "UTC" });
const TICK_DAY = new Intl.DateTimeFormat(LOCALE, { day: "numeric", month: "short", timeZone: "UTC" });
const TICK_MONTH = new Intl.DateTimeFormat(LOCALE, { month: "short", year: "2-digit", timeZone: "UTC" });

const WIDGETS = [
  { key: "hr", label: tr("Ruhepuls"), icon: "favorite", metrics: ["rhr"],
    empty: tr("Noch keine Pulswerte von Garmin.") },
  // only shown when there are values: HRV status needs a newer watch (2022 on)
  { key: "hrv", label: tr("HRV (Herzfrequenzvariabilität)"), icon: "show_chart", metrics: ["hrv"], optional: true,
    empty: tr("Keine HRV-Werte im Zeitraum.") },
  { key: "weight", label: tr("Gewicht & Körper"), icon: "monitor_weight", metrics: BODY.map((b) => b.value),
    empty: tr("Keine Gewichtswerte – sie kommen von einer Garmin-Waage oder aus Garmin Connect (manuell eingetragen).") },
  { key: "vo2max", label: "VO2max", icon: "speed", metrics: ["vo2max", "vo2max_bike"],
    empty: tr("Noch kein VO2max – die Uhr schätzt ihn nach Läufen oder Radfahrten mit Puls.") },
  { key: "sleep", label: tr("Schlaf-Score"), icon: "bedtime", metrics: ["sleep"],
    empty: tr("Keine Schlafwerte – dafür die Uhr nachts tragen.") },
  { key: "bp", label: tr("Blutdruck"), icon: "monitor_heart", metrics: ["bp_sys", "bp_dia"],
    empty: tr("Keine Blutdruckwerte – Garmin hat sie nur von Index BPM oder manuell eingetragen.") },
  { key: "steps", label: tr("Schritte"), icon: "directions_walk", metrics: ["steps"],
    empty: tr("Noch keine Schrittzahlen von Garmin.") },
  // training (Garmin's activity summaries) against the next morning's values; no chart
  { key: "recovery", label: tr("Erholung nach Training"), icon: "battery_charging_full",
    metrics: ["hrv", "rhr", "sleep"], table: true,
    empty: tr("Zu wenige Trainingstage mit Werten am Morgen danach im Zeitraum."),
    info: [
      [tr("Was es zeigt"), tr("Wie dein Körper am Morgen nach einem Tag dasteht – verglichen mit deinem normalen ")
        + tr("Niveau, dem Median der 14 Tage davor. So wird sichtbar, was Training dich an Erholung kostet.")],
      [tr("Die Zeilen"), tr("Oben nach der Belastung des Vortags (alle Einheiten des Tages zusammen; Garmins Wert, ")
        + tr("sonst aus den Pulszonen bzw. Ø-Puls und Dauer geschätzt). Leicht, mittel und hart sind die Drittel ")
        + tr("deiner eigenen Trainingstage – die Grenzen stehen in Klammern. Unten dieselbe Auswertung nach Garmins ")
        + tr("Trainingseffekt (locker, intensiv aerob, anaerob, Kraft).")],
      [tr("Die Spalten"), tr("HRV in % (höher = besser erholt), Ruhepuls in bpm (niedriger = besser), Schlaf-Score in ")
        + tr("Punkten (höher = besser). Grün: besser als normal, orange: schlechter. „Tage“: wie viele Morgen in ")
        + tr("die Zeile eingehen – Zeilen mit wenigen Tagen sind unsicher.")],
      [tr("So liest du es"), tr("Vergleiche jede Zeile mit „Ruhetag“ – das ist deine eigentliche Null (auch nach ")
        + tr("Ruhetagen liegen die Werte selten genau bei 0). Ein deutlich schlechteres „Hart“ heißt: harte Tage ")
        + tr("kosten dich Erholung. Zeigt sich das vor allem im Schlaf, lohnt ein Blick unter „Touren“ → „Wann ")
        + tr("trainierst du?“, ob die harten Einheiten abends liegen; danach eher einen leichten Tag einplanen.")],
      [tr("HRV wieder normal"), tr("Nach harten Tagen: die Zahl der Morgen, bis die HRV wieder höchstens 3 % unter ")
        + tr("normal liegt (gezählt bis 5 Tage). Ohne HRV-Messung der Uhr fällt das und die HRV-Spalte weg.")],
    ] },
];
const LEVELS = [
  { key: "rest", label: tr("Ruhetag") }, { key: "light", label: tr("Leicht") },
  { key: "medium", label: tr("Mittel") }, { key: "hard", label: tr("Hart") },
];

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

// metric names for the "still loading" hint
const METRIC_NAMES = {
  rhr: tr("Ruhepuls"), hrv: "HRV", weight: tr("Gewicht"), vo2max: "VO2max", vo2max_bike: tr("VO2max Rad"),
  sleep: tr("Schlaf-Score"), bp_sys: tr("Blutdruck"), steps: tr("Schritte"),
};

const fmt = (v, digits = 0) => (v == null ? "–" : (digits ? NUM1 : NUM).format(v));
const signed = (v, digits = 1) => (v == null ? "–" : (v > 0 ? "+" : v < 0 ? "−" : "±") + fmt(Math.abs(v), digits));

export default {
  template: tpl(`
  <div class="pf-stats pf-well">
    <div class="pf-stats-filters">
      <q-btn-toggle v-model="range" :options="ranges" no-caps unelevated dense rounded size="sm"
                    toggle-color="primary" color="white" text-color="grey-8" class="pf-well-range" />
      <span v-if="lastDay" class="pf-muted text-caption">Garmin · bis {{ lastDay }}</span>
      <q-space />
      <q-btn flat dense no-caps icon="tune" label="Optionen" class="pf-well-options">
        <q-menu anchor="bottom right" self="top right">
          <div class="q-pa-md pf-well-optmenu">
            <q-toggle v-model="smoothOn" label="Gleitender Mittelwert" dense class="pf-well-smooth" />
            <div class="pf-muted text-caption q-mt-xs">
              Glättet die Verläufe: je Tag der Mittelwert der vorangehenden Monate. Die
              Einzelwerte bleiben blass dahinter.
            </div>
            <div class="text-caption q-mt-sm">Zeitfenster (Monate)</div>
            <q-btn-toggle v-model="smoothMonths" :options="monthOptions" :disable="!smoothOn"
                          no-caps unelevated dense rounded size="sm" toggle-color="primary"
                          color="white" text-color="grey-8" class="q-mt-xs pf-well-months" />
          </div>
        </q-menu>
      </q-btn>
      <q-btn flat dense no-caps icon="dashboard_customize" label="Widgets" class="pf-well-pick">
        <q-menu anchor="bottom right" self="top right">
          <q-list dense style="min-width: 200px">
            <q-item v-for="w in available" :key="w.key" tag="label" clickable>
              <q-item-section avatar><q-checkbox dense :model-value="!hiddenKeys.includes(w.key)"
                @update:model-value="toggle(w.key)" /></q-item-section>
              <q-item-section><q-item-label>{{ w.label }}</q-item-label></q-item-section>
              <q-item-section side><q-icon :name="w.icon" size="18px" /></q-item-section>
            </q-item>
            <q-separator />
            <q-item clickable v-close-popup :disable="!hiddenKeys.length" @click="showAll">
              <q-item-section avatar><q-icon name="visibility" size="18px" /></q-item-section>
              <q-item-section>Alle zeigen</q-item-section>
            </q-item>
          </q-list>
        </q-menu>
      </q-btn>
    </div>

    <!-- the period like the map's time slider: drag freely, the buttons above are presets -->
    <div v-if="days > 1" class="pf-well-scrub">
      <div class="pf-well-scrub-dates">
        <span>{{ scrubLabel.from }}</span>
        <span class="pf-muted">{{ scrubLabel.span }}
          <q-btn v-if="zoomed" flat round dense size="xs" icon="zoom_out_map" class="pf-well-zoomout"
                 @click="view = { min: 0, max: days - 1 }" aria-label="Ganzen Zeitraum zeigen">
            <q-tooltip>Ganze Geschichte auf dem Regler zeigen</q-tooltip></q-btn></span>
        <span>{{ scrubLabel.to }}</span>
      </div>
      <!-- after a change the selection fills 3/4 of the slider (fine steps, handles apart); the
           grey margins lead back out. Keyed by the view: Quasar keeps old handle ratios -->
      <q-range :key="view.min + '-' + view.max" :model-value="scrubModel" @update:model-value="onScrub"
               @change="commitScrub" :min="view.min" :max="view.max" :step="1" :drag-range="rangeDrag" dense
               color="primary" class="pf-well-scrubber pf-range" :class="{ 'pf-range--zoomed': zoomed }"
               aria-label="Zeitraum" />
    </div>

    <div v-if="loading" class="pf-muted q-pa-md"><q-spinner size="16px" color="primary" /> Lade Gesundheitswerte…</div>
    <div v-else-if="error" class="pf-muted q-pa-md">{{ error }}</div>
    <div v-else-if="!days" class="pf-card pf-muted">
      Noch keine Gesundheitswerte. Sie kommen mit dem nächsten Garmin-Sync (Seitenleiste → Garmin →
      Synchronisieren); ältere Werte folgen nach und nach mit jedem Sync.
    </div>
    <div v-else-if="!shown.length" class="pf-card pf-muted">
      Alle Widgets sind ausgeblendet – über „Widgets“ wieder einblenden.
    </div>
    <div v-else class="pf-well-grid">
      <section v-for="w in shown" :key="w.key" class="pf-card pf-well-card" :data-widget="w.key">
        <div class="pf-card-head">
          <q-icon :name="w.icon" size="18px" class="text-primary" />
          <div class="pf-section-title">{{ w.label }}</div>
          <q-space />
          <!-- the explanation on click (a tooltip would not open on phones) -->
          <q-btn v-if="w.info" flat dense round size="sm" icon="info_outline" class="pf-well-info"
                 :aria-label="w.label + ' erklärt'">
            <q-menu anchor="bottom right" self="top right" max-width="360px">
              <div class="q-pa-md pf-well-infotext">
                <div v-for="[head, text] in w.info" :key="head"><b>{{ head }}</b><p>{{ text }}</p></div>
              </div>
            </q-menu>
          </q-btn>
          <q-btn flat dense round size="sm" icon="visibility_off" @click="toggle(w.key)" :aria-label="w.label + ' ausblenden'">
            <q-tooltip>Widget ausblenden</q-tooltip>
          </q-btn>
        </div>
        <div class="pf-well-kpis">
          <div v-for="k in cards[w.key].kpis" :key="k.label" class="pf-well-kpi">
            <div class="pf-kpi-label">{{ k.label }}</div>
            <div class="pf-kpi-value">{{ k.value }} <span>{{ k.unit }}</span></div>
            <div class="pf-kpi-sub">{{ k.sub }}</div>
          </div>
        </div>
        <div v-if="w.key === 'weight' && bodyOptions.length > 1" class="pf-well-bodysel">
          <q-btn-toggle v-model="bodyView" :options="bodyOptions" no-caps unelevated dense rounded size="sm"
                        toggle-color="primary" color="white" text-color="grey-8" class="pf-well-body" />
        </div>
        <div v-if="cards[w.key].legend.length || (smoothOn && !cards[w.key].empty && !w.table)" class="pf-legend">
          <span v-for="l in cards[w.key].legend" :key="l.name"><i :style="{ background: l.color }"></i>{{ l.name }}</span>
          <span v-if="smoothOn && !cards[w.key].empty && !w.table" class="pf-muted">Linie: gleitender Ø {{ smoothMonths }} {{ smoothMonths === 1 ? 'Monat' : 'Monate' }}</span>
        </div>
        <div v-if="cards[w.key].empty" class="pf-muted pf-well-empty">{{ w.empty }}</div>
        <template v-else-if="w.table">
          <div class="pf-table-wrap"><table class="pf-table pf-recovery">
            <thead><tr><th>Am Vortag</th><th>Tage</th><th v-if="cards[w.key].cols.hrv">HRV</th>
              <th v-if="cards[w.key].cols.rhr">Ruhepuls</th><th v-if="cards[w.key].cols.sleep">Schlaf</th></tr></thead>
            <tbody><tr v-for="r in cards[w.key].rows" :key="r.key" :class="{ 'pf-recovery-sep': r.sep }">
              <td>{{ r.label }}<span v-if="r.hint" class="pf-muted q-ml-xs">{{ r.hint }}</span></td><td>{{ r.n }}</td>
              <td v-if="cards[w.key].cols.hrv" :class="tone(r.hrv, 1)">{{ r.hrv == null ? '–' : signedPct(r.hrv) }}</td>
              <td v-if="cards[w.key].cols.rhr" :class="tone(r.rhr, -1)">{{ r.rhr == null ? '–' : signedNum(r.rhr) + ' bpm' }}</td>
              <td v-if="cards[w.key].cols.sleep" :class="tone(r.sleep, 1)">{{ r.sleep == null ? '–' : signedNum(r.sleep) }}</td>
            </tr></tbody>
          </table></div>
          <div class="pf-muted text-caption">Der Morgen danach im Vergleich zu deinen 14 Tagen davor – am besten mit
            der Zeile „Ruhetag“ vergleichen. Mehr unter <q-icon name="info_outline" size="14px" />.</div>
        </template>
        <div v-else :ref="(el) => setChartEl(w.key, el)" class="pf-well-chart"></div>
        <div v-if="cards[w.key].pending" class="pf-muted pf-well-pending">
          <q-icon name="hourglass_top" size="14px" /> {{ cards[w.key].pending }}
        </div>
      </section>
    </div>
  </div>`),

  props: {
    dataUrl: { type: String, default: "/api/garmin/wellness" },
    activitiesUrl: { type: String, default: null }, // Garmin's activity summaries (recovery)
    hidden: { type: Array, default: () => [] },
    smooth: { type: Object, default: () => ({ on: false, months: 3 }) },
  },

  emits: ["widgets", "smooth"],

  data() {
    let range = "90", span = null;
    try {
      const saved = localStorage.getItem(RANGE_KEY);
      span = JSON.parse(localStorage.getItem(SPAN_KEY) || "null");
      if (RANGES.some((r) => r.value === saved) || (saved === "custom" && span?.from && span?.to)) range = saved;
    } catch { /* private mode: the default */ }
    let bodyView = "weight";
    try {
      const saved = localStorage.getItem(BODY_KEY);
      if (BODY.some((b) => b.value === saved)) bodyView = saved;
    } catch { /* private mode: the default */ }
    return {
      bodyView,
      loading: true,
      error: "",
      version: 0, // bumped when the values arrive (they live outside Vue's reactivity)
      range,
      span, // the slider's period (range "custom"): {from, to} as ISO days
      scrub: null, // {min, max} while the slider is dragged (charts follow on release)
      view: { min: 0, max: 0 }, // the part of the history the slider shows (zoom)
      ranges: RANGES.map((r) => ({ label: r.label, value: r.value })),
      hiddenKeys: [...this.hidden],
      smoothOn: !!this.smooth?.on,
      smoothMonths: SMOOTH_MONTHS.includes(this.smooth?.months) ? this.smooth.months : 3,
      monthOptions: SMOOTH_MONTHS.map((m) => ({ label: String(m), value: m })),
    };
  },

  computed: {
    days() {
      this.version;
      return this.data?.days ?? 0;
    },
    win() {
      this.version;
      return this.data ? windowFor(this.data, this.range, this.span) : { from: 0, to: -1 };
    },
    // dragging the whole span only while there is room to move it: Quasar treats every touch
    // inside the span as a span drag (only half a thumb width around a handle counts as the
    // handle, widened in CSS), so a span over (nearly) the whole slider would swallow a finger
    // aimed at a handle; then the nearest handle moves instead
    rangeDrag() {
      const { min, max } = this.scrubModel;
      return (max - min + 1) / Math.max(1, this.view.max - this.view.min + 1) < 0.9;
    },
    zoomed() {
      return this.days > 1 && (this.view.min > 0 || this.view.max < this.days - 1);
    },
    scrubModel() {
      return this.scrub || { min: this.win.from, max: this.win.to };
    },
    scrubLabel() {
      const { min, max } = this.scrubModel;
      const n = max - min + 1;
      const span = n >= 730 ? tr`${(n / 365.25).toFixed(1).replace(".", DEC)} Jahre`
        : n >= 60 ? tr`${Math.round(n / 30.4)} Monate` : tr`${n} Tage`;
      return { from: SHORT.format(this.dayMs(min)), to: SHORT.format(this.dayMs(max)), span };
    },
    lastDay() {
      this.version;
      return this.data?.days ? SHORT.format(this.dayMs(this.data.days - 1)) : "";
    },
    // widgets that make sense for this user: optional ones (HRV) only with values at all
    available() {
      this.version;
      const series = this.data?.series || {};
      const days = this.data?.days || 0;
      return WIDGETS.filter((w) => {
        if (w.key === "recovery") return this.trainingDays.size > 0 && hasValues(series, w.metrics, 0, days - 1);
        return !w.optional || hasValues(series, w.metrics, 0, days - 1);
      });
    },
    shown() {
      return this.available.filter((w) => !this.hiddenKeys.includes(w.key));
    },
    // the weight widget: the views with values in the period, and the one shown
    bodyOptions() {
      this.version;
      const { from, to } = this.win;
      const series = this.data?.series || {};
      return BODY.filter((b) => hasValues(series, [b.value], from, to))
        .map((b) => ({ label: b.label, value: b.value }));
    },
    body() {
      const ok = this.bodyOptions.some((o) => o.value === this.bodyView);
      return BODY.find((b) => b.value === (ok ? this.bodyView : "weight"));
    },
    // day index of the health series -> {load, effect} of that day's training
    trainingDays() {
      this.version;
      const out = new Map();
      if (!this.data?.days || !this.acts) return out;
      // the estimate's resting pulse: the median of Garmin's resting pulse values
      const rhr = (this.series("rhr") || []).filter((v) => v != null).sort((x, y) => x - y);
      const prof = hrProfile(this.acts, rhr.length ? rhr[Math.floor(rhr.length / 2)] : null);
      for (const a of this.acts) {
        const v = loadOf(a, prof);
        if (a.start == null || v == null) continue;
        const d = new Date(a.start * 1000); // the local day of the activity
        const iso = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
        const i = Math.round((parseDay(iso) - this.startMs) / DAY_MS);
        if (i < 0 || i >= this.data.days) continue;
        const day = out.get(i) || { load: 0, effect: null, top: -1 };
        day.load += v;
        if (v > day.top) { day.top = v; day.effect = effectOf(a); }
        out.set(i, day);
      }
      return out;
    },
    cards() {
      this.version;
      const out = {};
      for (const w of WIDGETS) out[w.key] = this.card(w);
      return out;
    },
  },

  watch: {
    range(v) {
      try { localStorage.setItem(RANGE_KEY, v); } catch { /* fine */ }
      this.fitScrub();
      this.drawSoon();
    },
    span(v) {
      try { localStorage.setItem(SPAN_KEY, JSON.stringify(v)); } catch { /* fine */ }
      this.fitScrub();
      this.drawSoon();
    },
    bodyView(v) {
      try { localStorage.setItem(BODY_KEY, v); } catch { /* fine */ }
      this.drawSoon();
    },
    hiddenKeys() {
      this.drawSoon();
    },
    smoothOn() {
      this.smoothChanged();
    },
    smoothMonths() {
      this.smoothChanged();
    },
  },

  created() {
    this.data = null; // the payload: not reactive (thousands of numbers)
    this.acts = null; // Garmin's activity summaries (recovery), not reactive either
    this.charts = {}; // widget key -> echarts instance
    this.chartEls = {};
  },

  async mounted() {
    this.resizeObserver = new ResizeObserver(() => {
      for (const c of Object.values(this.charts)) c.resize();
    });
    this.resizeObserver.observe(this.$el);
    const retheme = () => {
      useTheme();
      this.version++; // the legends follow
      this.drawSoon();
    };
    retheme(); // dark mode may have switched on after the legends were computed
    this.offTheme = onThemeChange(retheme);
    await this.refresh();
  },

  unmounted() {
    this.offTheme?.();
    this.resizeObserver?.disconnect();
    for (const c of Object.values(this.charts)) c.dispose();
  },

  methods: {
    async refresh() {
      try {
        const res = await fetch(this.dataUrl, { credentials: "same-origin" });
        if (!res.ok) throw new Error(String(res.status));
        this.data = await res.json();
        await this.loadActivities();
        this.startMs = this.data.start ? parseDay(this.data.start) : 0;
        this.error = "";
      } catch {
        this.error = tr("Die Gesundheitswerte konnten nicht geladen werden.");
      }
      this.loading = false;
      this.version++;
      this.fitScrub();
      this.drawSoon();
    },

    // Garmin's activity summaries for the recovery widget (the widget stays away without them)
    async loadActivities() {
      if (!this.activitiesUrl) return;
      try {
        const r = await fetch(this.activitiesUrl, { cache: "no-cache", credentials: "same-origin" });
        if (!r.ok) return;
        const d = await r.json();
        this.acts = d.rows.map((row) => Object.fromEntries(d.fields.map((f, i) => [f, row[i]])));
      } catch {
        /* fine without */
      }
    },

    dayMs(i) {
      return this.startMs + i * DAY_MS;
    },

    series(metric) {
      return this.data?.series?.[metric];
    },

    // the slider: its labels follow while dragging, the charts on release (many widgets)
    onScrub(v) {
      this.scrub = v;
    },
    fitScrub() {
      const { from, to } = this.win;
      this.view = this.days > 1 ? zoomView(from, to, this.days) : { min: 0, max: 0 };
    },
    commitScrub(v) {
      this.scrub = null;
      const w = clampSpan(v.min, v.max, this.days);
      this.span = { from: isoDay(this.dayMs(w.from)), to: isoDay(this.dayMs(w.to)) };
      this.range = "custom"; // no preset button lit
    },

    setChartEl(key, el) {
      if (el) this.chartEls[key] = el;
      else {
        delete this.chartEls[key];
        this.charts[key]?.dispose();
        delete this.charts[key];
      }
    },

    toggle(key) {
      const set = new Set(this.hiddenKeys);
      set.has(key) ? set.delete(key) : set.add(key);
      this.hiddenKeys = WIDGETS.map((w) => w.key).filter((k) => set.has(k));
      this.$emit("widgets", { hidden: this.hiddenKeys });
    },

    smoothChanged() {
      this.$emit("smooth", { on: this.smoothOn, months: this.smoothMonths });
      this.drawSoon();
    },

    showAll() {
      this.hiddenKeys = [];
      this.$emit("widgets", { hidden: [] });
    },

    // key figures, legend and whether there is anything to draw
    card(w) {
      const { from, to } = this.win;
      const empty = !this.data || !hasValues(this.data.series || {}, w.metrics, from, to);
      const s = (m) => this.series(m);
      const when = (hit) => (hit ? SHORT.format(this.dayMs(hit.i)) : "");
      const kpi = (label, value, unit, sub = "") => ({ label, value, unit, sub });
      const avgSub = (m, unit, digits = 0) => {
        const v = mean(s(m), from, to);
        return v == null ? "" : tr`Ø ${fmt(v, digits)} ${unit} im Zeitraum`;
      };
      let kpis = [], legend = [];
      if (w.key === "hr") {
        const rhr = lastValue(s("rhr"), from, to), first = firstValue(s("rhr"), from, to);
        kpis = [
          kpi(tr("Zuletzt"), fmt(rhr?.v), "bpm", [when(rhr), avgSub("rhr", "bpm")].filter(Boolean).join(" · ")),
          kpi(tr("Veränderung"), signed(rhr && first ? rhr.v - first.v : null, 0), "bpm",
              first ? tr`seit ${when(first)}` : ""),
        ];
      } else if (w.key === "hrv") {
        const night = lastValue(s("hrv"), from, to), week = lastValue(s("hrv_week"), from, to);
        const lo = week ? s("hrv_low")?.[week.i] : null, hi = week ? s("hrv_high")?.[week.i] : null;
        const where = !week || lo == null || hi == null ? ""
          : week.v < lo ? tr("unter dem Normalbereich") : week.v > hi ? tr("über dem Normalbereich") : tr("im Normalbereich");
        kpis = [
          kpi(tr("Letzte Nacht"), fmt(night?.v), "ms", when(night)),
          kpi(tr("7-Tage-Ø"), fmt(week?.v), "ms", [where, lo != null && hi != null ? `${fmt(lo)}–${fmt(hi)} ms` : ""]
            .filter(Boolean).join(" · ")),
        ];
        legend = [{ name: tr("Nacht"), color: ORANGE }, { name: tr("7-Tage-Ø"), color: GREEN },
                  { name: tr("Normalbereich"), color: "rgba(47, 107, 79, 0.25)" }];
      } else if (w.key === "weight") {
        const b = this.body; // weight, body fat, muscle or bone mass
        const last = lastValue(s(b.value), from, to), first = firstValue(s(b.value), from, to);
        kpis = [
          kpi(b.value === "weight" ? tr("Zuletzt") : tr`${b.name} zuletzt`, fmt(last?.v, 1), b.unit, when(last)),
          kpi(tr("Veränderung"), signed(last && first ? last.v - first.v : null), b.unit === "%" ? tr("%-Punkte") : b.unit,
              first ? tr`seit ${when(first)}` : ""),
        ];
      } else if (w.key === "vo2max") {
        const run = lastValue(s("vo2max"), from, to), bike = lastValue(s("vo2max_bike"), from, to);
        const first = firstValue(s("vo2max"), from, to);
        kpis = [kpi(tr("Aktuell"), fmt(run?.v, 1), "", when(run))];
        if (bike) kpis.push(kpi(tr("Rad"), fmt(bike.v, 1), "", when(bike)));
        else kpis.push(kpi(tr("Veränderung"), signed(run && first ? run.v - first.v : null), "",
                           first ? tr`seit ${when(first)}` : ""));
        if (bike) legend = [{ name: tr("Allgemein (Laufen)"), color: GREEN }, { name: tr("Rad"), color: ORANGE }];
      } else if (w.key === "sleep") {
        const last = lastValue(s("sleep"), from, to);
        const hours = last ? s("sleep_h")?.[last.i] : null;
        kpis = [
          kpi(tr("Letzte Nacht"), fmt(last?.v), "", [when(last), hours != null ? `${fmt(hours, 1)} h` : ""].filter(Boolean).join(" · ")),
          kpi(tr("Durchschnitt"), fmt(mean(s("sleep"), from, to)), "", avgSub("sleep_h", tr("h Schlaf"), 1)),
        ];
      } else if (w.key === "bp") {
        const sys = lastValue(s("bp_sys"), from, to);
        const dia = sys ? s("bp_dia")?.[sys.i] : null, pulse = sys ? s("bp_pulse")?.[sys.i] : null;
        const msys = mean(s("bp_sys"), from, to), mdia = mean(s("bp_dia"), from, to);
        kpis = [
          kpi(tr("Zuletzt"), sys ? `${fmt(sys.v)}/${fmt(dia)}` : "–", "mmHg",
              [when(sys), pulse != null ? tr`Puls ${fmt(pulse)}` : ""].filter(Boolean).join(" · ")),
          kpi(tr("Durchschnitt"), msys != null ? `${fmt(msys)}/${fmt(mdia)}` : "–", "mmHg", tr("im Zeitraum")),
        ];
        legend = [{ name: tr("Systolisch"), color: ORANGE }, { name: tr("Diastolisch"), color: GREEN }];
      } else if (w.key === "steps") {
        const last = lastValue(s("steps"), from, to);
        const share = goalShare(s("steps"), s("step_goal"), from, to);
        kpis = [
          kpi(tr("Ø pro Tag"), fmt(mean(s("steps"), from, to)), "",
              share != null ? tr`Ziel an ${fmt(share * 100)} % der Tage erreicht` : ""),
          kpi(tr("Zuletzt"), fmt(last?.v), "", when(last)),
        ];
        legend = [{ name: tr("Schritte"), color: GREEN }, { name: tr("Ziel§goal"), color: GOAL }];
      }
      if (w.key === "recovery") return this.recoveryCard(w, from, to);
      return { kpis, legend: empty ? [] : legend, empty, pending: this.pendingNote(w) };
    },

    recoveryCard(w, from, to) {
      const rec = recovery(this.trainingDays, { hrv: this.series("hrv"), rhr: this.series("rhr"),
                                                 sleep: this.series("sleep") }, from, to);
      const g = rec.groups;
      const trained = ["light", "medium", "hard"].reduce((n, k) => n + (g[k]?.n || 0), 0);
      if (trained < 3) return { kpis: [], legend: [], empty: true, pending: "", rows: [], cols: {} };
      const [c1, c2] = rec.cuts.map((c) => fmt(c));
      const hint = { light: `(< ${c1})`, medium: c1 === c2 ? `(${c1})` : `(${c1}–${c2})`, hard: `(> ${c2})` };
      const rows = LEVELS.filter((l) => g[l.key]).map((l) => ({ key: l.key, label: l.label, hint: hint[l.key], ...g[l.key] }));
      EFFECTS.forEach((e, i) => {
        const r = g[`fx:${e.key}`];
        if (r) rows.push({ key: e.key, label: e.label, sep: !rows.some((x) => x.sep), ...r });
      });
      // only the columns the watch measures (no HRV status: no HRV column)
      const cols = Object.fromEntries(["hrv", "rhr", "sleep"].map((m) => [m, rows.some((r) => r[m] != null)]));
      const hard = g.hard || g.medium;
      const kpis = [];
      if (hard) {
        // the headline: HRV if measured, else the sleep score, else the resting pulse
        const parts = [
          { m: "hrv", name: "HRV", unit: "% HRV", text: (v) => this.signedPct(v) },
          { m: "sleep", name: tr("Schlaf"), unit: tr("Schlaf"), text: (v) => this.signedNum(v) },
          { m: "rhr", name: tr("Ruhepuls"), unit: tr("bpm Ruhepuls"), text: (v) => `${this.signedNum(v)} bpm` },
        ].filter((p) => hard[p.m] != null);
        if (parts.length) {
          const [main, ...rest] = parts;
          kpis.push({ label: g.hard ? tr("Nach harten Tagen") : tr("Nach mittleren Tagen"),
                      value: main.m === "rhr" ? this.signedNum(hard.rhr) : main.m === "hrv"
                        ? signed(hard.hrv, 0) : this.signedNum(hard.sleep),
                      unit: main.unit,
                      sub: rest.map((p) => `${p.name} ${p.text(hard[p.m])}`).join(" · ") });
        }
      }
      if (rec.bounce != null) {
        kpis.push({ label: tr("HRV wieder normal"), value: fmt(rec.bounce, 1), unit: tr("Tage"),
                    sub: tr`im Schnitt nach harten Tagen (${rec.bounceN}×)` });
      }
      return { kpis, legend: [], empty: false, pending: "", rows, cols };
    },

    signedPct(v) {
      return `${signed(v, 0)} %`;
    },
    signedNum(v) {
      return signed(v, Math.abs(v) < 10 ? 1 : 0);
    },
    // good (green) or poor (orange) for the body: `better` = +1 when higher is better
    tone(v, better) {
      if (v == null || Math.abs(v) < 1) return "";
      return v * better > 0 ? "pf-good" : "pf-poor";
    },

    // older values of this widget still being fetched (the history fills in sync by sync)?
    pendingNote(w) {
      const waiting = this.data?.pending || {};
      const { from } = this.win;
      let day = null;
      const names = [];
      for (const m of w.metrics) {
        if (!waiting[m] || !METRIC_NAMES[m]) continue;
        const ms = parseDay(waiting[m]);
        if (ms <= this.dayMs(from)) continue; // the period is complete
        if (!names.includes(METRIC_NAMES[m])) names.push(METRIC_NAMES[m]);
        day = day == null ? ms : Math.max(day, ms);
      }
      if (!names.length) return "";
      return tr`${names.join(", ")} bisher ab ${SHORT.format(day)} – ältere Werte lädt jeder Garmin-Sync nach.`;
    },

    drawSoon() {
      this.$nextTick(() => this.draw());
    },

    async draw() {
      useTheme();
      if (!this.data?.days) return;
      const echarts = await loadEcharts();
      for (const w of this.shown) {
        const el = this.chartEls[w.key];
        if (!el || this.cards[w.key].empty) continue;
        let chart = this.charts[w.key];
        if (!chart || chart.getDom() !== el) {
          chart?.dispose();
          chart = this.charts[w.key] = echarts.init(el, null, { renderer: "canvas" });
        }
        chart.setOption(this.option(w), true);
      }
    },

    // moving average on: the single values pale behind, a smooth line per value series on top
    // (computed over the whole history, so the first days of the period have a full window)
    smoothed(series, grain) {
      const { from, to } = this.win;
      const days = monthsToDays(this.smoothMonths);
      const out = [];
      for (const sr of series) {
        if (!sr.metric || sr.noSmooth || sr.metric === "step_goal") {
          out.push(sr);
          continue;
        }
        const pale = sr.type === "bar"
          ? { ...sr, itemStyle: { ...sr.itemStyle, opacity: 0.3 } }
          : { ...sr, showSymbol: sr.showSymbol && grain === "day" && sr.data.length <= 40,
              symbolSize: 3, lineStyle: { width: 1, opacity: 0.3 }, itemStyle: { opacity: 0.35 },
              areaStyle: undefined };
        out.push(pale);
        const avg = movingAverage(this.series(sr.metric), days);
        const data = points(avg, this.startMs, from, to, grain);
        if (data.length) {
          out.push({
            name: tr`${sr.name} (Ø ${this.smoothMonths} M.)`, type: "line", data, color: sr.color,
            unit: sr.unit, digits: sr.digits, smooth: true, showSymbol: false, // smooth: also the flag
            connectNulls: true, lineStyle: { width: 2.5 }, z: 3, emphasis: { focus: "none" },
          });
        }
      }
      return out;
    },

    // one widget's chart: lines over time (bars for steps), weekly/monthly means for long periods
    option(w) {
      const { from, to } = this.win;
      const grain = grainFor(to - from + 1);
      const pts = (m) => points(this.series(m), this.startMs, from, to, grain);
      const line = (name, metric, color, unit, digits = 0) => {
        const data = pts(metric);
        return {
          name, type: "line", data, color, unit, digits, metric, connectNulls: true,
          showSymbol: data.length <= 40, symbolSize: 5, lineStyle: { width: 2 },
          emphasis: { focus: "none" },
        };
      };
      let series = [], yAxis = { scale: true };
      if (w.key === "hr") {
        series = [line(tr("Ruhepuls"), "rhr", GREEN, "bpm")];
      } else if (w.key === "hrv") {
        // the personal normal range as a band: stacked lower edge (invisible) + width
        const low = pts("hrv_low"), high = new Map(pts("hrv_high"));
        const width = low.filter(([t]) => high.has(t)).map(([t, v]) => [t, high.get(t) - v]);
        const base = low.filter(([t]) => high.has(t));
        series = [
          { name: tr("Normalbereich unten"), type: "line", data: base, stack: "band", band: true,
            symbol: "none", lineStyle: { opacity: 0 }, silent: true, emphasis: { disabled: true } },
          { name: tr("Normalbereich"), type: "line", data: width, stack: "band", band: true,
            symbol: "none", lineStyle: { opacity: 0 }, silent: true, emphasis: { disabled: true },
            areaStyle: { color: GREEN, opacity: 0.12 } },
          { ...line(tr("Nacht"), "hrv", ORANGE, "ms"), lineStyle: { width: 1.5 } },
          { ...line(tr("7-Tage-Ø"), "hrv_week", GREEN, "ms"), showSymbol: false, noSmooth: true },
        ];
        this.bandRange = { low: new Map(base), high };
      } else if (w.key === "weight") {
        const b = this.body;
        series = [line(b.name, b.value, GREEN, b.unit, 1)];
      } else if (w.key === "vo2max") {
        series = [line("VO2max", "vo2max", GREEN, "", 1), line(tr("Rad"), "vo2max_bike", ORANGE, "", 1)];
      } else if (w.key === "sleep") {
        series = [{ ...line(tr("Schlaf-Score"), "sleep", GREEN, ""), areaStyle: { color: GREEN, opacity: 0.08 } }];
        yAxis = { min: 0, max: 100 };
      } else if (w.key === "bp") {
        series = [line(tr("Systolisch"), "bp_sys", ORANGE, "mmHg"), line(tr("Diastolisch"), "bp_dia", GREEN, "mmHg")];
        for (const sr of series) sr.showSymbol = true;
      } else if (w.key === "steps") {
        series = [
          { name: tr("Schritte"), type: "bar", data: pts("steps"), color: GREEN, metric: "steps",
            unit: "", barMaxWidth: 14, itemStyle: { borderRadius: [3, 3, 0, 0] } },
          { ...line(tr("Ziel§goal"), "step_goal", GOAL, ""), showSymbol: false, step: "end",
            lineStyle: { width: 1.5, type: "dashed" } },
        ];
        yAxis = { min: 0 };
      }
      series = series.filter((sr) => sr.data.length);
      if (this.smoothOn) series = this.smoothed(series, grain);
      const label = (ms) => grain === "day" ? DAY.format(ms)
        : grain === "week" ? tr`Woche ab ${SHORT.format(ms)}` : MONTH.format(ms);
      return {
        animation: false,
        useUTC: true, // the points are calendar days at 00:00 UTC
        grid: { left: 8, right: 12, top: 10, bottom: 4, containLabel: true },
        xAxis: {
          type: "time", min: this.dayMs(from), max: this.dayMs(to),
          axisLine: { lineStyle: { color: GRID } }, axisTick: { show: false },
          axisLabel: { color: MUTED, fontSize: 11, hideOverlap: true,
                       formatter: (ms) => (grain === "day" ? TICK_DAY : TICK_MONTH).format(ms) },
          splitLine: { show: false },
        },
        yAxis: {
          type: "value", ...yAxis, splitLine: { lineStyle: { color: GRID } },
          // close values (weight, VO2max): one decimal instead of "78, 78, 78"
          axisLabel: { color: MUTED, fontSize: 11, formatter: (v) => (Number.isInteger(v) ? NUM : NUM1).format(v) },
        },
        tooltip: {
          trigger: "axis", backgroundColor: SURFACE, borderColor: GRID, textStyle: { color: INK, fontSize: 12 },
          formatter: (params) => {
            if (!params.length) return "";
            const mean = grain === "day" ? "" : "Ø ";
            const rows = params.filter((p) => !series[p.seriesIndex].band).map((p) => {
              const sr = series[p.seriesIndex];
              const v = Array.isArray(p.value) ? p.value[1] : p.value;
              const prefix = sr.smooth ? "" : mean; // the moving average is already a mean
              return `${p.marker}${sr.name}: <b>${prefix}${fmt(v, sr.digits || 0)}</b> ${sr.unit || ""}`;
            });
            if (w.key === "hrv") {
              const t = params[0].value[0], lo = this.bandRange?.low.get(t), hi = this.bandRange?.high.get(t);
              if (lo != null && hi != null) rows.push(tr`<span style="color:${MUTED}">Normalbereich: ${fmt(lo)}–${fmt(hi)} ms</span>`);
            }
            return `${label(params[0].value[0])}<br>${rows.join("<br>")}`;
          },
        },
        series,
      };
    },
  },
};
