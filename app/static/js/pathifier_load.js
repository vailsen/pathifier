// Training load from Garmin's activity summaries (/api/garmin/activities): pure helpers for the
// dashboard's load widget (tests: tests/js/load_test.mjs).

// heart rate zones 1-5, an ordinal scale (checked for colour blindness, like the type palette)
import { tr } from "/static/js/pathifier_i18n.js";

export const ZONE_COLORS = ["#D9D4CA", "#9DC3EC", "#2A78D6", "#F2A33A", "#B3261E"];

// what a session trained, after Garmin's "load focus" (its training effect label) plus strength
export const EFFECTS = [
  { key: "easy", label: tr("Locker"), hint: tr("Erholung, Grundlage"), color: "#7FB3E6" },
  { key: "aerobic", label: tr("Intensiv aerob"), hint: tr("Tempo, Schwelle, VO2max"), color: "#1F5F99" },
  { key: "anaerobic", label: tr("Anaerob"), hint: tr("Anaerobe Kapazität, Sprint"), color: "#EB6834" },
  { key: "strength", label: tr("Kraft"), hint: tr("Krafttraining"), color: "#5C3A21" },
  { key: "none", label: tr("Ohne Angabe"), hint: tr("kein Trainingseffekt von Garmin"), color: "#C9C3B8" },
];
const LABEL_EFFECT = {
  RECOVERY: "easy", BASE: "easy", AEROBIC_BASE: "easy",
  TEMPO: "aerobic", LACTATE_THRESHOLD: "aerobic", THRESHOLD: "aerobic", VO2MAX: "aerobic",
  ANAEROBIC_CAPACITY: "anaerobic", ANAEROBIC: "anaerobic", SPEED: "anaerobic", SPRINT: "anaerobic",
  ANAEROBIC_SPEED: "anaerobic",
};

export function effectOf(a) {
  if (a.type === "strength") return "strength";
  const e = LABEL_EFFECT[String(a.label || "").toUpperCase()];
  if (e) return e;
  // no label (older watches): from the training effect values themselves
  if (a.tean != null && a.tean >= 2) return "anaerobic";
  if (a.tea != null && a.tea >= 3) return "aerobic";
  if (a.tea != null && a.tea > 0) return "easy";
  return "none";
}

// Edwards' TRIMP: minutes in zone x zone number - the fallback when Garmin has no load value
export function edwards(zones) {
  if (!zones || !zones.length) return null;
  const v = zones.reduce((sum, s, i) => sum + ((s || 0) / 60) * (i + 1), 0);
  return v > 0 ? v : null;
}

// heart rate profile for estimates: the max from the highest observed maxima (~98th percentile,
// one implausible spike must not set it), the resting pulse from Garmin or a typical 60
export function hrProfile(rows, rest = null) {
  const maxes = rows.map((a) => a.hrmax).filter((v) => v > 100 && v < 230).sort((a, b) => b - a);
  if (!maxes.length) return null;
  return { max: maxes[Math.floor(maxes.length * 0.02)], rest: rest ?? 60 };
}

// Banister's TRIMP from average heart rate and duration - the estimate when Garmin's summary has
// neither a load nor zone times (activities synced before, older watches)
export function banister(a, profile) {
  const dur = a.moving ?? a.dur;
  if (!profile || !a.hr || !dur || profile.max <= profile.rest) return null;
  const r = Math.min(1, (a.hr - profile.rest) / (profile.max - profile.rest));
  if (!(r > 0)) return null;
  return (dur / 60) * r * 0.64 * Math.exp(1.92 * r);
}

// Garmin's load, else Edwards' TRIMP from the zones, else Banister's TRIMP from the average pulse
export function loadOf(a, profile = null) {
  return a.load ?? edwards(a.zones) ?? banister(a, profile);
}

// where a load value comes from (for the note under the chart)
export function loadSource(a, profile = null) {
  if (a.load != null) return "garmin";
  if (edwards(a.zones) != null) return "zones";
  return banister(a, profile) != null ? "pulse" : null;
}

const DAY_MS = 86400000;

// local midnight of a timestamp (s) -> ms; weeks start on Monday
export function dayStart(ts) {
  const d = new Date(ts * 1000);
  return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
}

export function weekStart(ts) {
  const d = new Date(dayStart(ts));
  d.setDate(d.getDate() - ((d.getDay() + 6) % 7));
  return d.getTime();
}

export function monthStart(ts) {
  const d = new Date(ts * 1000);
  return new Date(d.getFullYear(), d.getMonth(), 1).getTime();
}

export const GRAINS = ["week", "month", "quarter", "year"];

// the start (ms, local time) of the week / month / quarter / year a timestamp (s) falls in
export function bucketStart(ts, grain) {
  if (grain === "week") return weekStart(ts);
  const d = new Date(ts * 1000);
  if (grain === "year") return new Date(d.getFullYear(), 0, 1).getTime();
  const m = grain === "quarter" ? d.getMonth() - (d.getMonth() % 3) : d.getMonth();
  return new Date(d.getFullYear(), m, 1).getTime();
}

function nextBucket(ms, grain) {
  const d = new Date(ms);
  if (grain === "week") d.setDate(d.getDate() + 7);
  else if (grain === "year") d.setFullYear(d.getFullYear() + 1);
  else d.setMonth(d.getMonth() + (grain === "quarter" ? 3 : 1));
  return d.getTime();
}

// gap-free bucket starts (ms) from the bucket of `from` to the one of `to` (both in s)
export function buckets(from, to, grain) {
  const out = [];
  const end = bucketStart(to, grain);
  for (let k = bucketStart(from, grain); k <= end; k = nextBucket(k, grain)) out.push(k);
  return out;
}

// the finest grain whose bars still fit: at most `slots` buckets from `from` to `to` (s), so a
// period of years shows months or quarters instead of hundreds of hair-thin weekly bars
export function autoGrain(from, to, slots, finest = "week") {
  const grains = GRAINS.slice(GRAINS.indexOf(finest));
  return grains.find((g) => buckets(from, to, g).length <= slots) ?? "year";
}

// load per local day (ms -> sum)
export function dailyLoads(rows, profile = null) {
  const days = new Map();
  for (const a of rows) {
    const v = loadOf(a, profile);
    if (a.start == null || v == null) continue;
    const k = dayStart(a.start);
    days.set(k, (days.get(k) || 0) + v);
  }
  return days;
}

function sumDays(days, endDay, n) {
  let s = 0;
  for (let i = 0; i < n; i++) {
    const d = new Date(endDay);
    d.setDate(d.getDate() - i);
    s += days.get(d.getTime()) || 0;
  }
  return s;
}

// acute (7 days) vs chronic (28 days, as a weekly average) load up to the day `at` (ms)
export function acuteChronic(days, at) {
  const end = dayStart(at / 1000);
  const acute = sumDays(days, end, 7);
  const chronic = sumDays(days, end, 28) / 4;
  return { acute, chronic, ratio: chronic > 0 ? acute / chronic : null };
}

// how the ratio reads (the usual bands of the acute:chronic workload ratio)
export function ratioStatus(ratio) {
  if (ratio == null) return { key: "none", text: tr("noch zu wenig Verlauf") };
  if (ratio < 0.8) return { key: "low", text: tr("weniger als gewohnt") };
  if (ratio <= 1.3) return { key: "ok", text: tr("im Gleichgewicht") };
  if (ratio <= 1.5) return { key: "high", text: tr("steigt schnell") };
  return { key: "risk", text: tr("zu schnell – Verletzungsrisiko") };
}

// weekday (Mon = 0) x hour of day: how often (and how long) training starts there
export function punchCard(rows) {
  const cells = Array.from({ length: 7 }, () => Array.from({ length: 24 }, () => ({ n: 0, h: 0 })));
  for (const it of rows) {
    if (it.start == null) continue;
    const d = new Date(it.start * 1000);
    const c = cells[(d.getDay() + 6) % 7][d.getHours()];
    c.n++;
    c.h += (it.moving ?? it.dur ?? 0) / 3600;
  }
  return cells;
}

export { DAY_MS };

// ---------------------------------------------------------------- polarisation

// time in easy (zones 1-2), moderate (3) and hard (4-5) intensity, in seconds
export function polarisation(rows) {
  const out = { easy: 0, mid: 0, hard: 0 };
  for (const a of rows) {
    const z = a.zones;
    if (!z) continue;
    out.easy += (z[0] || 0) + (z[1] || 0);
    out.mid += z[2] || 0;
    out.hard += (z[3] || 0) + (z[4] || 0);
  }
  return out;
}

// how the distribution reads: polarised (~80/20 with little in between), threshold-heavy, ...
export function polarClass(p) {
  const total = p.easy + p.mid + p.hard;
  if (!total) return null;
  const easy = p.easy / total, mid = p.mid / total, hard = p.hard / total;
  if (easy >= 0.75 && hard >= mid) return { key: "polarised", text: tr("polarisiert – viel locker, wenig dazwischen") };
  if (easy >= 0.7) return { key: "pyramidal", text: tr("pyramidal – viel locker, nach oben weniger") };
  if (mid >= 0.25) return { key: "threshold", text: tr("schwellenlastig – viel im mittleren Bereich") };
  return { key: "hard", text: tr("intensiv – wenig lockere Zeit") };
}

// ---------------------------------------------------------------- consistency

// weeks with training, streaks of such weeks and the longest pause between training days
// (entries: anything with a start in s; from/to: the period in s)
export function consistency(entries, from, to) {
  const days = [...new Set(entries.filter((e) => e.start != null && e.start >= from && e.start < to)
    .map((e) => dayStart(e.start)))].sort((a, b) => a - b);
  const weeks = buckets(from, Math.max(from, to - 1), "week");
  const active = new Set(days.map((d) => weekStart(d / 1000)));
  let run = 0, longest = 0;
  for (const w of weeks) {
    run = active.has(w) ? run + 1 : 0;
    longest = Math.max(longest, run);
  }
  // the current streak counts back from the last full or current week with training
  let current = 0;
  for (let i = weeks.length - 1; i >= 0; i--) {
    if (active.has(weeks[i])) current++;
    else if (i === weeks.length - 1) continue; // this week may simply not have started yet
    else break;
  }
  let gap = { days: 0, from: null, to: null };
  for (let i = 1; i < days.length; i++) {
    const n = Math.round((days[i] - days[i - 1]) / DAY_MS) - 1;
    if (n > gap.days) gap = { days: n, from: days[i - 1], to: days[i] };
  }
  return {
    activeWeeks: weeks.filter((w) => active.has(w)).length, weeks: weeks.length,
    currentStreak: current, longestStreak: longest, gap,
    daysPerWeek: weeks.length ? days.length / weeks.length : 0, activeDays: days.length,
  };
}

// ---------------------------------------------------------------- trend

// least squares line through [x, y]: slope per unit of x, and the value at x
export function trend(points) {
  const n = points.length;
  if (n < 2) return null;
  const mx = points.reduce((s, p) => s + p[0], 0) / n, my = points.reduce((s, p) => s + p[1], 0) / n;
  let sxx = 0, sxy = 0;
  for (const [x, y] of points) {
    sxx += (x - mx) ** 2;
    sxy += (x - mx) * (y - my);
  }
  if (!sxx) return null;
  const slope = sxy / sxx;
  return { slope, at: (x) => my + slope * (x - mx) };
}

// ---------------------------------------------------------------- recovery

const BASELINE_DAYS = 14;

function median(values) {
  const v = values.filter((x) => x != null).sort((a, b) => a - b);
  if (v.length < 4) return null; // too little for a baseline
  const m = Math.floor(v.length / 2);
  return v.length % 2 ? v[m] : (v[m - 1] + v[m]) / 2;
}

// days: Map day index -> {load, effect} of the training on that day (indices of the health
// series, one per day); series: {hrv, rhr, sleep} arrays by day index; [from, to]: indices.
// For each day: how the next morning compared to the 14 days before (HRV in %, resting pulse
// in bpm, sleep score in points) - grouped by how hard the day was and by its effect.
export function recovery(days, series, from, to) {
  const loads = [...days.values()].map((d) => d.load).filter((v) => v > 0).sort((a, b) => a - b);
  const q = (p) => loads[Math.min(loads.length - 1, Math.floor(p * loads.length))];
  const cuts = loads.length >= 9 ? [q(1 / 3), q(2 / 3)] : [50, 120];
  const level = (load) => (!load ? "rest" : load < cuts[0] ? "light" : load < cuts[1] ? "medium" : "hard");
  const groups = {};
  const add = (key, d) => {
    const g = (groups[key] ??= { n: 0, hrv: [], rhr: [], sleep: [] });
    g.n++;
    if (d.hrv != null) g.hrv.push(d.hrv);
    if (d.rhr != null) g.rhr.push(d.rhr);
    if (d.sleep != null) g.sleep.push(d.sleep);
  };
  const bounce = [];
  for (let i = Math.max(from, BASELINE_DAYS); i < to; i++) {
    const next = i + 1;
    const delta = {};
    for (const [m, pct] of [["hrv", true], ["rhr", false], ["sleep", false]]) {
      const s = series[m];
      if (!s || s[next] == null) continue;
      const base = median(s.slice(i - BASELINE_DAYS + 1, i + 1));
      if (base == null) continue;
      delta[m] = pct ? (100 * (s[next] - base)) / base : s[next] - base;
    }
    if (!Object.keys(delta).length) continue;
    const day = days.get(i);
    const lvl = level(day?.load);
    add(lvl, delta);
    if (day?.load && day.effect) add(`fx:${day.effect}`, delta);
    // after a hard day: how many mornings until HRV is back near its baseline
    if (lvl === "hard" && series.hrv) {
      const base = median(series.hrv.slice(i - BASELINE_DAYS + 1, i + 1));
      if (base != null) {
        for (let k = 1; k <= 5 && i + k < series.hrv.length; k++) {
          const v = series.hrv[i + k];
          if (v != null && v >= base * 0.97) { bounce.push(k); break; }
        }
      }
    }
  }
  const avg = (v) => (v.length ? v.reduce((a, b) => a + b, 0) / v.length : null);
  const out = {};
  for (const [k, g] of Object.entries(groups)) out[k] = { n: g.n, hrv: avg(g.hrv), rhr: avg(g.rhr), sleep: avg(g.sleep) };
  return { groups: out, cuts, bounce: bounce.length ? avg(bounce) : null, bounceN: bounce.length };
}
