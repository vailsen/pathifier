// Replaying a track over time: the simulation in the detail dialog (3D, follow camera) and the
// race of several tours in the group dialog (2D). Pure functions, tested in tests/js/sim_test.mjs.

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
