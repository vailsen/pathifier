// Replaying a track over time: the simulation in the detail dialog (3D, follow camera) and the
// race of several tours in the group dialog (2D). Pure functions, tested in tests/js/sim_test.mjs.

import { DEC, tr } from "/static/js/pathifier_i18n.js";

const STOP_GAP_S = 30; // a longer pause in the recording ...
const STOP_PLAY_S = 2; // ... is replayed this short (the replay would stand still otherwise)
const ASCENT_STEP_M = 3; // hysteresis against GPS/barometer noise when summing the ascent

// streams from /api/items/<id>: {lat, lon, dist, time, ele, hr, speed}
// -> {n, lon, lat, dist, ele, hr, asc, tReal, tPlay, duration, timed}
// tReal: seconds since the start as recorded (planned routes: at ``fallbackKmh``);
// tPlay: the replay clock - long pauses shortened, so the dot keeps moving
export function timeline(s, fallbackKmh = 15) {
  const n = s.lat.length;
  const dist = Float64Array.from(s.dist, (d) => d ?? 0);
  const known = s.time.filter((t) => t != null).length;
  const timed = known >= Math.max(2, n * 0.5);
  const tReal = new Float64Array(n);
  if (timed) {
    // gaps (points without a time) interpolated by distance between their neighbours
    let last = -1;
    for (let i = 0; i < n; i++) {
      if (s.time[i] == null) continue;
      tReal[i] = s.time[i];
      if (last >= 0 && i - last > 1) {
        const dd = dist[i] - dist[last], dt = s.time[i] - s.time[last];
        for (let j = last + 1; j < i; j++) {
          tReal[j] = s.time[last] + (dd > 0 ? ((dist[j] - dist[last]) / dd) * dt : 0);
        }
      } else if (last < 0) {
        for (let j = 0; j < i; j++) tReal[j] = s.time[i];
      }
      last = i;
    }
    for (let j = last + 1; j < n; j++) tReal[j] = tReal[last];
    for (let i = 1; i < n; i++) if (tReal[i] < tReal[i - 1]) tReal[i] = tReal[i - 1]; // monotonic
  } else {
    const ms = (fallbackKmh * 1000) / 3600;
    for (let i = 0; i < n; i++) tReal[i] = dist[i] / ms;
  }
  const tPlay = new Float64Array(n);
  for (let i = 1; i < n; i++) {
    const dt = tReal[i] - tReal[i - 1];
    tPlay[i] = tPlay[i - 1] + (dt > STOP_GAP_S ? STOP_PLAY_S : dt);
  }
  const ele = s.ele ?? [];
  const asc = new Float64Array(n);
  let base = null, up = 0;
  for (let i = 0; i < n; i++) {
    const e = ele[i];
    if (e != null) {
      if (base == null) base = e;
      else if (e - base >= ASCENT_STEP_M) { up += e - base; base = e; }
      else if (base - e >= ASCENT_STEP_M) base = e;
    }
    asc[i] = up;
  }
  return {
    n, lon: s.lon, lat: s.lat, dist, ele, hr: s.hr ?? [], asc, tReal, tPlay,
    duration: n ? tPlay[n - 1] : 0, timed,
  };
}

// largest i with arr[i] <= value (arr ascending)
export function indexAt(arr, value) {
  let lo = 0, hi = arr.length - 1;
  if (hi < 0 || value <= arr[0]) return 0;
  if (value >= arr[hi]) return hi;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (arr[mid] <= value) lo = mid;
    else hi = mid - 1;
  }
  return lo;
}

// the state at replay time ``t``: position (interpolated) and the values there
export function stateAt(tl, t) {
  const i = indexAt(tl.tPlay, t);
  const j = Math.min(i + 1, tl.n - 1);
  const span = tl.tPlay[j] - tl.tPlay[i];
  const f = span > 0 ? Math.min(1, Math.max(0, (t - tl.tPlay[i]) / span)) : 0;
  const mix = (a, b) => (a == null ? b : b == null ? a : a + (b - a) * f);
  return {
    i, f,
    lon: mix(tl.lon[i], tl.lon[j]), lat: mix(tl.lat[i], tl.lat[j]),
    dist: mix(tl.dist[i], tl.dist[j]), tReal: mix(tl.tReal[i], tl.tReal[j]),
    ele: mix(tl.ele[i], tl.ele[j]), hr: tl.hr[i] ?? tl.hr[j] ?? null, asc: tl.asc[i],
    done: t >= tl.duration,
  };
}

// compass bearing (degrees) from a to b ([lon, lat])
export function bearing(a, b) {
  const rad = Math.PI / 180;
  const y = Math.sin((b[0] - a[0]) * rad) * Math.cos(b[1] * rad);
  const x = Math.cos(a[1] * rad) * Math.sin(b[1] * rad) -
    Math.sin(a[1] * rad) * Math.cos(b[1] * rad) * Math.cos((b[0] - a[0]) * rad);
  return (Math.atan2(y, x) / rad + 360) % 360;
}

// turn ``from`` towards ``to`` by ``k`` (0..1) the short way round
export function turnTowards(from, to, k) {
  const d = ((to - from + 540) % 360) - 180;
  return (from + d * k + 360) % 360;
}

export function fmtClock(s) {
  if (s == null || !isFinite(s)) return "–";
  s = Math.max(0, Math.round(s));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}`
    : `${m}:${String(sec).padStart(2, "0")}`;
}

export const SPEEDS = [10, 30, 60, 120, 300];

// index of the stream point closest to [lat, lon] (from ``from`` on), and its distance in m
export function nearestPoint(s, lat, lon, from = 0) {
  const k = Math.cos((lat * Math.PI) / 180);
  let best = -1, bestD = Infinity;
  for (let i = from; i < s.lat.length; i++) {
    const dy = s.lat[i] - lat, dx = (s.lon[i] - lon) * k;
    const d = dx * dx + dy * dy;
    if (d < bestD) { bestD = d; best = i; }
  }
  return { i: best, m: Math.sqrt(bestD) * 111320 };
}

// the stretch A -> B ([lat, lon]) of a tour's streams, distance and time from A on;
// null if the tour does not pass both within ``within`` metres
export function sliceStreams(s, a, b, within = 150) {
  const pa = nearestPoint(s, a[0], a[1]);
  if (pa.i < 0 || pa.m > within) return null;
  const pb = nearestPoint(s, b[0], b[1], pa.i + 1);
  if (pb.i < 0 || pb.m > within) return null;
  const cut = (arr) => (arr ? arr.slice(pa.i, pb.i + 1) : arr);
  const d0 = s.dist[pa.i] ?? 0, t0 = s.time[pa.i];
  return {
    ...s, lat: cut(s.lat), lon: cut(s.lon), ele: cut(s.ele), hr: cut(s.hr), speed: cut(s.speed),
    dist: cut(s.dist).map((d) => (d == null ? null : d - d0)),
    time: cut(s.time).map((t) => (t == null || t0 == null ? null : t - t0)),
  };
}

// the part of a line ([lon, lat] coords) from the point closest to A to the point closest to
// B *after* it - the direction the tour rode it; null if B does not follow A
export function directedSlice(coords, a, b) {
  if (!coords || coords.length < 2) return null;
  const k = Math.cos((a[0] * Math.PI) / 180) * 111320;
  const P = ([lon, lat]) => [lon * k, lat * 111320];
  const nearest = ([lat, lon], from) => {
    const [px, py] = P([lon, lat]);
    let best = null;
    for (let i = from; i < coords.length - 1; i++) {
      const [ax, ay] = P(coords[i]), [bx, by] = P(coords[i + 1]);
      const dx = bx - ax, dy = by - ay, len2 = dx * dx + dy * dy;
      const t = len2 ? Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / len2)) : 0;
      const d = Math.hypot(ax + t * dx - px, ay + t * dy - py);
      if (!best || d < best.d) best = { d, i, t };
    }
    return best;
  };
  const at = ({ i, t }) => [coords[i][0] + t * (coords[i + 1][0] - coords[i][0]),
                            coords[i][1] + t * (coords[i + 1][1] - coords[i][1])];
  const pa = nearest(a, 0);
  if (!pa) return null;
  const pb = nearest(b, pa.i);
  if (!pb || (pb.i === pa.i && pb.t <= pa.t)) return null;
  return [at(pa), ...coords.slice(pa.i + 1, pb.i + 1), at(pb)];
}

// colour scale low -> high (blue, green, amber, red: the validated palette, no violet)
export const SCALE = ["#2A78D6", "#1BAF7A", "#EDA100", "#E34948"];

function hexRgb(h) {
  const n = parseInt(h.slice(1), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

// colour of v between lo and hi on SCALE
export function scaleColor(v, lo, hi) {
  if (v == null || !isFinite(v)) return "#8A847A";
  const x = hi > lo ? Math.min(1, Math.max(0, (v - lo) / (hi - lo))) : 0.5;
  const pos = x * (SCALE.length - 1), k = Math.min(SCALE.length - 2, Math.floor(pos)), f = pos - k;
  const a = hexRgb(SCALE[k]), b = hexRgb(SCALE[k + 1]);
  const c = a.map((ai, i) => Math.round(ai + (b[i] - ai) * f));
  return `rgb(${c[0]}, ${c[1]}, ${c[2]})`;
}

// robust range (5th..95th percentile): single GPS/HR spikes do not flatten the scale
export function valueRange(values) {
  const v = values.filter((x) => x != null && isFinite(x)).sort((a, b) => a - b);
  if (!v.length) return null;
  const q = (p) => v[Math.min(v.length - 1, Math.max(0, Math.round(p * (v.length - 1))))];
  return { lo: q(0.05), hi: q(0.95), min: v[0], max: v[v.length - 1] };
}

// MapLibre line-gradient over line-progress for a metric (at most ``n`` stops)
export function metricGradient(tl, values, n = 160) {
  const r = valueRange(values);
  const total = tl.dist[tl.n - 1] || 1;
  if (!r || tl.n < 2) return null;
  const expr = ["interpolate", ["linear"], ["line-progress"]];
  let last = -1;
  for (let s = 0; s <= n; s++) {
    const i = Math.round((s / n) * (tl.n - 1));
    const f = tl.dist[i] / total;
    if (f <= last) continue;
    // a short window average: the colour follows the trend, not every sample
    let sum = 0, cnt = 0;
    for (let j = Math.max(0, i - 3); j <= Math.min(tl.n - 1, i + 3); j++) {
      if (values[j] != null) { sum += values[j]; cnt++; }
    }
    expr.push(f, scaleColor(cnt ? sum / cnt : null, r.lo, r.hi));
    last = f;
  }
  return expr.length > 5 ? { expr, range: r } : null;
}

// SVG path (width x height) of a metric over the distance, and the filled area under it
export function profilePaths(tl, values, w, h, n = 240) {
  const r = valueRange(values);
  const total = tl.dist[tl.n - 1] || 1;
  if (!r) return null;
  const lo = r.min, hi = r.max > r.min ? r.max : r.min + 1;
  const pts = [];
  for (let s = 0; s <= n; s++) {
    const i = Math.round((s / n) * (tl.n - 1));
    const v = values[i];
    if (v == null) continue;
    pts.push([(tl.dist[i] / total) * w, h - 2 - ((v - lo) / (hi - lo)) * (h - 4)]);
  }
  if (pts.length < 2) return null;
  const line = "M" + pts.map((p) => `${p[0].toFixed(1)},${p[1].toFixed(1)}`).join("L");
  return { line, area: `${line}L${pts[pts.length - 1][0].toFixed(1)},${h}L${pts[0][0].toFixed(1)},${h}Z`,
           pts, range: r };
}

// momentary incline in percent at distance d: elevation change over about ±half metres
export function gradeAt(tl, d, half = 50) {
  const i = indexAt(tl.dist, d - half);
  let j = indexAt(tl.dist, d + half);
  if (tl.dist[j] < d + half && j < tl.n - 1) j++; // the first point at or beyond d + half
  const run = tl.dist[j] - tl.dist[i];
  if (run < 20 || tl.ele[i] == null || tl.ele[j] == null) return null;
  return ((tl.ele[j] - tl.ele[i]) / run) * 100;
}

// Incline classes for elevation profiles (percent, from below; colours from the validated
// palettes, no violet): steep downhill blue, downhill grey, flat green, then amber to dark red.
export const GRADES = [
  { min: -Infinity, color: "#2A78D6", label: "< −6 %" },
  { min: -6, color: "#8A847A", label: tr("−6 bis −2 %") },
  { min: -2, color: "#1BAF7A", label: tr("−2 bis 3 %") },
  { min: 3, color: "#EDA100", label: "3–6 %" },
  { min: 6, color: "#EB6834", label: "6–10 %" },
  { min: 10, color: "#E34948", label: "10–15 %" },
  { min: 15, color: "#B3261E", label: "≥ 15 %" },
];

export function gradeClass(g) {
  let k = 0;
  for (let i = 0; i < GRADES.length; i++) if (g >= GRADES[i].min) k = i;
  return k;
}

// An elevation profile with the incline: the stretch's distance (m from its start), elevation
// and position resampled every ``step`` metres (at most ~400 samples), the grade over about
// ±``half`` metres around each sample. -> [{d, ele, grade, lat, lon}] (empty without elevations)
export function gradeProfile(s, { half = 50, maxSamples = 400 } = {}) {
  const pts = [];
  for (let i = 0; i < s.lat.length; i++) {
    if (s.dist[i] != null && s.ele?.[i] != null) pts.push([s.dist[i], s.ele[i], s.lat[i], s.lon[i]]);
  }
  if (pts.length < 2) return [];
  const d0 = pts[0][0], total = pts[pts.length - 1][0] - d0;
  if (total <= 0) return [];
  const step = Math.max(10, total / maxSamples);
  const at = (d) => { // linear between the recorded points: [ele, lat, lon]
    let lo = 0, hi = pts.length - 1;
    while (hi - lo > 1) {
      const mid = (lo + hi) >> 1;
      if (pts[mid][0] - d0 <= d) lo = mid; else hi = mid;
    }
    const a = pts[lo], b = pts[hi];
    const f = b[0] > a[0] ? Math.min(1, Math.max(0, (d + d0 - a[0]) / (b[0] - a[0]))) : 0;
    return [a[1] + f * (b[1] - a[1]), a[2] + f * (b[2] - a[2]), a[3] + f * (b[3] - a[3])];
  };
  const sample = (d, grade) => {
    const [ele, lat, lon] = at(d);
    return { d, ele, grade, lat, lon };
  };
  const out = [];
  for (let d = 0; d <= total + 1e-6; d += step) {
    const a = Math.max(0, d - half), b = Math.min(total, d + half);
    out.push(sample(d, b - a >= 20 ? ((at(b)[0] - at(a)[0]) / (b - a)) * 100 : 0));
  }
  if (out[out.length - 1].d < total) out.push(sample(total, out[out.length - 1].grade));
  return out;
}

// the sample of a profile nearest to a position ([lat, lon]) -> index
export function nearestSample(prof, lat, lon) {
  const k = Math.cos((lat * Math.PI) / 180);
  let best = -1, bestD = Infinity;
  for (let i = 0; i < prof.length; i++) {
    const dy = prof[i].lat - lat, dx = (prof[i].lon - lon) * k;
    const d = dx * dx + dy * dy;
    if (d < bestD) { bestD = d; best = i; }
  }
  return best;
}

// The streak along a selected tour (overview map): a line-gradient over line-progress -
// transparent, a fading tail, the bright head at ``p`` (0..1, clamped)
export function flowGradient(p, tail = 0.2) {
  p = Math.min(1, Math.max(0, p || 0));
  const clear = "rgba(255,255,255,0)", head = "rgba(255,255,255,1)";
  const pts = [[0, clear]];
  const a = p - tail, b = Math.min(p, 0.999);
  if (a > 0.001) pts.push([a, clear]);
  if (b > (pts[pts.length - 1][0] + 0.0005)) pts.push([b, head]);
  const c = b + 0.004;
  if (c < 1) pts.push([c, clear]);
  pts.push([1, c < 1 ? clear : head]);
  return ["interpolate", ["linear"], ["line-progress"], ...pts.flat()];
}

// minutes per km as 5:23 (/km)
export function fmtPace(min, unit = true) {
  if (min == null) return "–";
  const s = Math.round(min * 60);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}${unit ? " /km" : ""}`;
}

// the values at one replay state: the simulation overlay, its video and the VR panel.
// ``ranges``: {ele, speed, hr} -> {lo, hi} to tint values of the coloured metric
export function simRows(tl, streams, st, { pace = false, ranges = null } = {}) {
  const kmh = streams.speed?.[st.i];
  const speed = kmh == null || !tl.timed ? ""
    : pace ? (kmh >= 2 ? fmtPace(60 / kmh) : "–") : `${kmh.toFixed(1).replace(".", DEC)} km/h`;
  const tint = (key, v) => {
    const r = ranges?.[key];
    return r && v != null ? scaleColor(v, r.lo, r.hi) : null;
  };
  const rows = [
    { key: "time", icon: "schedule", label: tr("Zeit"), value: fmtClock(st.tReal) + (tl.timed ? "" : tr(" (geschätzt)")) },
    { key: "dist", icon: "straighten", label: tr("Distanz"), value: `${(st.dist / 1000).toFixed(2).replace(".", DEC)} km` },
  ];
  if (st.ele != null) rows.push({ key: "ele", icon: "landscape", label: tr("Höhe"),
    value: `${Math.round(st.ele)} m`, color: tint("ele", st.ele) });
  if (tl.asc[tl.n - 1] > 0) rows.push({ key: "asc", icon: "trending_up", label: tr("Aufstieg"),
    value: tr`${Math.round(st.asc)} hm` });
  const grade = gradeAt(tl, st.dist);
  if (grade != null) rows.push({ key: "grade", icon: "north_east", label: tr("Steigung"),
    value: `${grade > 0 ? "+" : ""}${grade.toFixed(1).replace(".", DEC)} %`,
    color: scaleColor(grade, -12, 12) });  // downhill blue .. steep red
  if (speed) rows.push({ key: "speed", icon: "speed", label: tr("Tempo"), value: speed, color: tint("speed", kmh) });
  if (st.hr != null) rows.push({ key: "hr", icon: "favorite", label: tr("Puls"),
    value: `${Math.round(st.hr)} bpm`, color: tint("hr", st.hr) });
  return rows;
}

// the playback speed that replays ``seconds`` of (shortened) tour in about a minute
export function speedFor(seconds) {
  const want = seconds / 60;
  return SPEEDS.reduce((a, b) => (Math.abs(b - want) < Math.abs(a - want) ? b : a));
}
