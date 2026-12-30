// Elevation profile of a segment (A -> B) on one tour that rides it, the area below the curve
// coloured by the incline (steep = red). The streams come over HTTP (/api/items/<id>, cached
// by the browser); Python only passes the tour's id and A/B. Hovering is shared with the group
// map of the same dialog (``channel``) by window events, no server round trip:
// pf-seg-hover (profile -> map) and pf-seg-map-hover (map -> profile), {channel, lat, lon}.
import { GRADES, gradeClass, gradeProfile, nearestSample, sliceStreams } from "/static/js/pathifier_sim.js";
import { onThemeChange, palette } from "/static/js/pathifier_theme.js";
import { LOCALE, tr, tpl } from "/static/js/pathifier_i18n.js";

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

const NUM = new Intl.NumberFormat(LOCALE, { maximumFractionDigits: 1 });

export default {
  template: tpl(`
  <div class="pf-seg-profile">
    <div class="pf-seg-profile-head">
      <span class="pf-filter-label">Höhenprofil</span>
      <span v-if="info" class="pf-muted">{{ info }}</span>
    </div>
    <div v-if="note" class="pf-muted text-sm q-py-sm">{{ note }}</div>
    <div v-show="!note" ref="chart" class="pf-seg-profile-canvas"></div>
    <div v-if="classes.length && !note" class="pf-seg-profile-legend">
      <span v-for="c in classes" :key="c.label"><i :style="{ background: c.color }"></i>{{ c.label }}</span>
    </div>
  </div>`),

  props: {
    itemId: { type: Number, default: null },
    a: { type: Array, default: null }, // [lat, lon]
    b: { type: Array, default: null },
    channel: { type: String, default: "" },
  },

  data() {
    return { info: "", note: "", classes: [] };
  },

  watch: {
    itemId() { this.load(); },
    a() { this.load(); },
    b() { this.load(); },
  },

  async mounted() {
    const echarts = await loadEcharts();
    this.chart = echarts.init(this.$refs.chart, null, { renderer: "canvas" });
    this.resizeObserver = new ResizeObserver(() => this.chart?.resize());
    this.resizeObserver.observe(this.$refs.chart);
    this.offTheme = onThemeChange(() => this.render());
    // the profile's pointer -> the position on the map
    this.chart.on("updateAxisPointer", (e) => {
      const km = e.axesInfo?.[0]?.value;
      if (km == null || !this.profile) return;
      const i = this.indexAt(km);
      if (i === this.lastSent) return;
      this.lastSent = i;
      const p = this.profile[i];
      this.send({ lat: p.lat, lon: p.lon });
    });
    this.chart.getZr().on("globalout", () => {
      this.lastSent = null;
      this.send(null);
    });
    // a position on the map -> the profile's pointer
    this.onMapHover = (e) => {
      if (e.detail?.channel !== this.channel || !this.profile || !this.chart) return;
      if (e.detail.lat == null) {
        this.chart.dispatchAction({ type: "hideTip" });
        this.chart.dispatchAction({ type: "updateAxisPointer", currTrigger: "leave" });
        return;
      }
      const i = nearestSample(this.profile, e.detail.lat, e.detail.lon);
      const series = this.seriesOf?.[gradeClass(this.profile[i].grade)];
      if (i < 0 || series == null) return;
      this.lastSent = i; // no echo back to the map
      this.chart.dispatchAction({ type: "showTip", seriesIndex: series, dataIndex: i });
    };
    window.addEventListener("pf-seg-map-hover", this.onMapHover);
    this.load();
  },

  unmounted() {
    window.removeEventListener("pf-seg-map-hover", this.onMapHover);
    this.send(null);
    this.offTheme?.();
    this.resizeObserver?.disconnect();
    this.chart?.dispose();
  },

  methods: {
    send(pos) {
      window.dispatchEvent(new CustomEvent("pf-seg-hover", { detail: { channel: this.channel, ...(pos || { lat: null }) } }));
    },

    // the sample at km along the stretch (samples are evenly spaced)
    indexAt(km) {
      const prof = this.profile, d = km * 1000;
      let lo = 0, hi = prof.length - 1;
      while (hi - lo > 1) {
        const mid = (lo + hi) >> 1;
        if (prof[mid].d <= d) lo = mid; else hi = mid;
      }
      return d - prof[lo].d < prof[hi].d - d ? lo : hi;
    },

    async load() {
      const token = (this.token = (this.token || 0) + 1);
      this.profile = null;
      if (!this.itemId || !this.a || !this.b) {
        this.note = "";
        this.render();
        return;
      }
      let streams = null;
      try {
        const res = await fetch(`/api/items/${this.itemId}`, { credentials: "same-origin" });
        if (res.ok) streams = await res.json();
      } catch (e) {
        /* shown as a note below */
      }
      if (token !== this.token) return; // another tour or segment meanwhile
      const part = streams?.kind === "track" ? sliceStreams(streams, this.a, this.b) : null;
      const prof = part ? gradeProfile(part) : [];
      this.note = prof.length < 2 ? tr("Für diesen Abschnitt gibt es keine Höhendaten.") : "";
      this.profile = prof.length < 2 ? null : prof;
      this.render();
    },

    render() {
      if (!this.chart) return;
      const prof = this.profile;
      if (!prof) {
        this.chart.clear();
        this.info = "";
        this.classes = [];
        return;
      }
      const th = palette();
      let up = 0, max = 0;
      for (let i = 1; i < prof.length; i++) up += Math.max(0, prof[i].ele - prof[i - 1].ele);
      for (const p of prof) max = Math.max(max, p.grade);
      const km = prof[prof.length - 1].d / 1000;
      const net = prof[prof.length - 1].ele - prof[0].ele;
      const avg = km > 0 ? (net / (km * 1000)) * 100 : 0;
      this.info = tr`${NUM.format(km)} km · ↑ ${Math.round(up)} hm · Ø ${NUM.format(avg)} % · max ${NUM.format(max)} %`;
      const cls = prof.map((p) => gradeClass(p.grade));
      const used = new Set(cls);
      this.classes = GRADES.filter((_, k) => used.has(k));
      // grade class -> index of its series (only the classes that occur are series)
      this.seriesOf = {};
      GRADES.forEach((_, k) => { if (used.has(k)) this.seriesOf[k] = Object.keys(this.seriesOf).length; });
      const eles = prof.map((p) => p.ele);
      const lo = Math.min(...eles), hi = Math.max(...eles);
      const pad = Math.max(5, (hi - lo) * 0.1);
      this.chart.setOption({
        animation: false,
        grid: { left: 48, right: 12, top: 8, bottom: 24 },
        tooltip: {
          trigger: "axis", backgroundColor: th.surface, borderColor: th.border, textStyle: { color: th.ink },
          formatter: (ps) => {
            const v = ps.find((p) => p.value?.[1] != null)?.value;
            return v ? `${NUM.format(v[0])} km<br>${Math.round(v[1])} m · <b>${NUM.format(v[2])} %</b>` : "";
          },
        },
        xAxis: {
          type: "value", min: 0, max: km, axisLabel: { color: th.muted, formatter: (v) => `${NUM.format(v)} km` },
          splitLine: { show: false },
        },
        yAxis: {
          type: "value", min: Math.floor(lo - pad), max: Math.ceil(hi + pad),
          axisLabel: { color: th.muted, formatter: (v) => `${Math.round(v)} m` },
          splitLine: { lineStyle: { color: th.grid } },
        },
        // one series per incline class, gaps elsewhere: each stretch in its colour (a point
        // belongs to its own class and closes the stretch before it, so they join up)
        series: GRADES.map((g, k) => ({
          type: "line", showSymbol: false, connectNulls: false, z: 2,
          lineStyle: { width: 2, color: g.color }, itemStyle: { color: g.color },
          areaStyle: { color: g.color, opacity: 0.5 },
          data: prof.map((p, i) => {
            const own = cls[i] === k || (i > 0 && cls[i - 1] === k);
            return [p.d / 1000, own ? p.ele : null, Math.round(p.grade * 10) / 10];
          }),
        })).filter((_, k) => used.has(k)),
      }, true);
    },
  },
};
