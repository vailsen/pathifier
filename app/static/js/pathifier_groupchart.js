// Progress over time for a group or a segment: one point per tour, date on the x axis, the
// chosen metric (time, tempo, heart rate, power) on the y axis. Python passes the few numbers
// per tour; switching the metric and hovering happen here. Clicking a point selects the tour.
import { onThemeChange, palette } from "/static/js/pathifier_theme.js";
import { DEC, LOCALE, tr, tpl, SHORT_MONTH } from "/static/js/pathifier_i18n.js";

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

const DATE = new Intl.DateTimeFormat(LOCALE, { day: "2-digit", month: SHORT_MONTH, year: "numeric" });
const MONTH_YEAR = new Intl.DateTimeFormat(LOCALE, { month: "short", year: "numeric" });
const DAY_MONTH = new Intl.DateTimeFormat(LOCALE, { day: "numeric", month: "short", year: "2-digit" });

function clock(s) {
  if (s == null) return "–";
  s = Math.round(s);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}` : `${m}:${String(sec).padStart(2, "0")}`;
}

const FORMAT = {
  time: clock,
  speed: (v) => (v == null ? "–" : `${v.toFixed(1).replace(".", DEC)} km/h`),
  pace: (v) => (v == null ? "–" : `${clock(v)} /km`), // seconds per km
  hr: (v) => (v == null ? "–" : `${Math.round(v)} bpm`),
  power: (v) => (v == null ? "–" : `${Math.round(v)} W`),
};

export default {
  template: tpl(`
  <div class="pf-group-chart">
    <q-btn-toggle v-model="metric" :options="options" no-caps unelevated dense rounded size="sm"
                  toggle-color="primary" color="white" text-color="grey-8" class="pf-metric-toggle" />
    <div ref="chart" class="pf-group-chart-canvas"></div>
  </div>`),

  props: {
    // [{id, start, name, color, time, speed, hr, power}] - one entry per tour
    points: { type: Array, default: () => [] },
    timeLabel: { type: String, default: tr("Zeit") },
    focus: { type: Number, default: null },
    pace: { type: Boolean, default: false }, // tempo as min/km (runners) instead of km/h
    compare: { type: Boolean, default: true }, // same route: mark the best value
  },

  emits: ["select"],

  data() {
    return { metric: "time" };
  },

  computed: {
    options() {
      const has = (k) => this.points.some((p) => p[k] != null);
      return [
        { label: this.timeLabel, value: "time" },
        { label: tr("Tempo"), value: "speed" },
        ...(has("hr") ? [{ label: tr("Puls"), value: "hr" }] : []),
        ...(has("power") ? [{ label: tr("Leistung"), value: "power" }] : []),
      ];
    },
  },

  watch: {
    points() { this.render(); },
    metric() { this.render(); },
    focus() { this.render(); },
    pace() { this.render(); },
  },

  async mounted() {
    const echarts = await loadEcharts();
    this.chart = echarts.init(this.$refs.chart, null, { renderer: "canvas" });
    this.chart.on("click", (e) => e.data && this.$emit("select", { id: e.data.id }));
    this.resizeObserver = new ResizeObserver(() => this.chart?.resize());
    this.resizeObserver.observe(this.$refs.chart);
    this.offTheme = onThemeChange(() => this.render());
    this.render();
  },

  unmounted() {
    this.offTheme?.();
    this.resizeObserver?.disconnect();
    this.chart?.dispose();
  },

  methods: {
    render() {
      if (!this.chart) return;
      const th = palette();
      const key = this.metric;
      const pace = key === "speed" && this.pace;
      const fmt = FORMAT[pace ? "pace" : key];
      const val = (p) => (pace ? (p.speed > 1 ? 3600 / p.speed : null) : p[key]);
      const pts = this.points.filter((p) => p.start != null && val(p) != null)
        .sort((a, b) => a.start - b.start);
      // best value: fastest time, highest tempo / lowest pace (heart rate, power: no "best")
      const values = pts.map(val);
      const lowest = key === "time" || pace;
      const best = !this.compare ? null : lowest ? Math.min(...values) : key === "speed" ? Math.max(...values) : null;
      const span = pts.length ? (pts[pts.length - 1].start - pts[0].start) * 1000 : 0;
      const data = pts.map((p) => ({
        id: p.id, name: p.name, value: [p.start * 1000, val(p)],
        symbolSize: p.id === this.focus ? 13 : val(p) === best ? 11 : 8,
        itemStyle: { color: p.color, borderColor: p.id === this.focus ? th.strong : th.surface,
                     borderWidth: p.id === this.focus ? 2.5 : 1 },
      }));
      this.chart.setOption({
        animation: false,
        grid: { left: 64, right: 16, top: 12, bottom: 28 },
        tooltip: {
          trigger: "item", backgroundColor: th.surface, borderColor: th.border, textStyle: { color: th.ink },
          formatter: (e) => `${DATE.format(new Date(e.value[0]))}<br>${e.data.name.replace(/[<>&]/g, "")}<br><b>${fmt(e.value[1])}</b>`,
        },
        xAxis: {
          type: "time",
          axisLabel: {
            color: th.muted, hideOverlap: true,
            // always with the year: "Mai 2024", or the day when the tours span a few weeks only
            formatter: (v) => (span < 75 * 86400e3 ? DAY_MONTH : MONTH_YEAR).format(new Date(v)),
          },
        },
        yAxis: {
          type: "value", scale: true, inverse: pace, // faster up, also as pace
          axisLabel: { color: th.muted, formatter: (v) => fmt(v) },
          splitLine: { lineStyle: { color: th.grid } },
        },
        series: [{
          type: "line", data, showSymbol: true, symbol: "circle", connectNulls: true,
          lineStyle: { color: th.muted2, width: 1.5 },
          markLine: best == null ? undefined : {
            silent: true, symbol: "none", label: { formatter: tr("Bestwert"), color: th.accent, position: "insideStartTop" },
            lineStyle: { color: th.accent, type: "dashed" }, data: [{ yAxis: best }],
          },
        }],
      }, true);
    },
  },
};
