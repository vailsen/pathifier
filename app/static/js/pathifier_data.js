// Shared by the overview map and the dashboard: the overview data (IndexedDB copy + delta
// requests), the filter predicate and formatting helpers. One source of truth for "which
// items does this filter select", so map and statistics always agree.

import { LOCALE, tr, SHORT_MONTH } from "/static/js/pathifier_i18n.js";

const CACHE_VERSION = 8; // 7: items carry "wx" (weather), 8: "gear" (Garmin equipment)

export const MONTHS = ["Jan", "Feb", tr("Mär"), "Apr", tr("Mai"), "Jun", "Jul", "Aug", "Sep", tr("Okt"), "Nov", tr("Dez")];


export function decodePolyline(str, precision = 5) {
  const factor = 10 ** precision;
  const coords = [];
  let lat = 0, lon = 0, i = 0;
  while (i < str.length) {
    for (const which of [0, 1]) {
      let result = 0, shift = 0, b;
      do {
        b = str.charCodeAt(i++) - 63;
        result |= (b & 0x1f) << shift;
        shift += 5;
      } while (b >= 0x20);
      const delta = result & 1 ? ~(result >> 1) : result >> 1;
      if (which === 0) lat += delta;
      else lon += delta;
    }
    coords.push([lon / factor, lat / factor]);
  }
  return coords;
}

export function openDb() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open("pathifier", 1);
    req.onupgradeneeded = () => req.result.createObjectStore("overview");
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

export async function cacheGet(key) {
  try {
    const db = await openDb();
    return await new Promise((resolve, reject) => {
      const req = db.transaction("overview").objectStore("overview").get(key);
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
  } catch (e) {
    return undefined; // private mode, blocked storage: just load from the server
  }
}

export async function cachePut(key, value) {
  try {
    const db = await openDb();
    db.transaction("overview", "readwrite").objectStore("overview").put(value, key);
  } catch (e) {
    /* cache is a convenience only */
  }
}

export function monthIndex(ts) {
  const d = new Date(ts * 1000);
  return d.getUTCFullYear() * 12 + d.getUTCMonth();
}

export function monthLabel(idx) {
  return `${MONTHS[idx % 12]} ${Math.floor(idx / 12)}`;
}

export function formatDuration(s) {
  if (s == null) return "–";
  const t = Math.round(s / 60), h = Math.floor(t / 60), m = t % 60; // 3 h 59.8 min = 4 h 00
  return h ? `${h} h ${String(m).padStart(2, "0")} min` : `${m} min`;
}

// one formatter instance: toLocaleDateString() builds a new one per call (~0.15 ms each)
const DATE_FORMAT = new Intl.DateTimeFormat(LOCALE, { day: "2-digit", month: SHORT_MONTH, year: "numeric" });

export function formatDate(ts) {
  if (ts == null) return tr("ohne Datum");
  return DATE_FORMAT.format(new Date(ts * 1000));
}

// a slider's top a little above the largest value: 42 -> 45, 115 -> 150, 1850 -> 2000
export function niceTop(v) {
  if (!(v > 0)) return 1;
  const step = 10 ** Math.floor(Math.log10(v)) / 2;
  return Math.ceil(v / step - 1e-9) * step;
}

// A click on a filter chip (types, weather). All on: only the clicked one stays (people pick
// what they look for, not what to leave out); then each click adds or removes one; the last
// one switched off brings all back (an empty filter would show nothing).
export function pickChip(active, all, key) {
  if (active.length === all.length && all.includes(key)) return [key];
  const next = active.includes(key) ? active.filter((k) => k !== key) : [...active, key];
  return next.length ? next : [...all];
}

// average speed of a recorded tour in km/h (over the moving time, else the whole time);
// planned routes have no tempo
export function tempoOf(it) {
  const t = it.moving || it.dur;
  if (it.plan || !it.dist || !(t > 0)) return null;
  return (it.dist / t) * 3.6;
}

export function niceMax(v) {
  if (v <= 0) return 1;
  const p = 10 ** Math.floor(Math.log10(v));
  return Math.ceil(v / p) * p;
}

// A tour's own shade of its type colour: neighbouring tours of one type stay apart while the
// type stays recognisable (only lighter/darker, the hue never changes).
const SHADES = [0, -0.18, 0.16, -0.32, 0.3];
export function tourShade(hex, id, spread = 1) {
  const m = /^#?([0-9a-f]{6})$/i.exec(hex || "");
  if (!m) return hex;
  let h = id | 0; // integer hash: consecutive ids (one import) still get mixed shades
  h = Math.imul(h ^ (h >>> 16), 0x45d9f3b);
  h = Math.imul(h ^ (h >>> 16), 0x45d9f3b);
  h ^= h >>> 16;
  let k = SHADES[(h >>> 0) % SHADES.length] * spread;
  const n = parseInt(m[1], 16);
  const luma = (0.2126 * ((n >> 16) & 255) + 0.7152 * ((n >> 8) & 255) + 0.0722 * (n & 255)) / 255;
  if (luma > 0.5) k = -Math.abs(k); // light colours (yellow, pink) only get darker: contrast on the map
  const ch = [(n >> 16) & 255, (n >> 8) & 255, n & 255].map((c) =>
    Math.round(k < 0 ? c * (1 + k) : c + (255 - c) * k));
  return "#" + ch.map((c) => Math.max(0, Math.min(255, c)).toString(16).padStart(2, "0")).join("");
}

const OTHER_TYPE = { key: "other", name: tr("Sonstiges"), color: "#6B7280", icon: "route", ord: 99 };

// activity types with their names in the interface language
const namedTypes = (types) => types.map((t) => ({ ...t, name: tr(t.name) }));
const labelledGear = (gear) => (gear || []).map((g) => ({ ...g, label: tr(g.label) }));

export function typeInfo(types, key) {
  return types.find((t) => t.key === key) || OTHER_TYPE;
}

// Items of /api/overview for one user. ``load()`` merges the IndexedDB copy (first call only)
// and the server delta; the cache is rewritten whenever the server sent something new.
export class OverviewStore {
  constructor(dataUrl, cacheKey) {
    this.dataUrl = dataUrl;
    this.cacheKey = cacheKey;
    this.items = new Map(); // id -> {id, kind, type, start, dist, dur, moving, asc, name, ...}
    this.types = [];
    this.rawTypes = []; // as the server sent them (cached: the language may change)
    this.gear = [];
    this.symbols = {};
    this.rev = 0;
    this.scope = "";
  }

  // -> {cached, data}: the IndexedDB copy (first call only) and the server delta/full set
  async fetch() {
    let cached;
    if (this.items.size === 0 && this.cacheKey) {
      cached = await cacheGet(this.cacheKey);
      if (!cached || cached.v !== CACHE_VERSION) cached = undefined;
    }
    const since = cached ? cached.rev : this.rev;
    const scope = cached ? cached.scope : this.scope;
    try {
      const res = await fetch(`${this.dataUrl}?since=${since || 0}&scope=${scope || ""}`, { credentials: "same-origin" });
      if (res.status === 401) {
        window.location.href = "/login";
        return { cached };
      }
      return { cached, data: res.ok ? await res.json() : null };
    } catch (e) {
      console.error("Loading overview failed", e);
      return { cached };
    }
  }

  // -> {cached: bool, data: bool}
  async load(pending = null) {
    const { cached, data } = await (pending ?? this.fetch());
    if (cached) {
      this.rawTypes = cached.types;
      this.types = namedTypes(cached.types);
      this.rawGear = cached.gear;
      this.gear = labelledGear(cached.gear);
      this.symbols = cached.symbols;
      for (const row of cached.items) this.items.set(row.id, row);
      this.rev = cached.rev;
      this.scope = cached.scope;
    }
    const before = this.rev;
    if (data) this.apply(data);
    if (data && this.cacheKey && (data.items.length || data.deleted.length || !cached || data.rev !== before)) {
      cachePut(this.cacheKey, {
        v: CACHE_VERSION, rev: this.rev, scope: this.scope, types: this.rawTypes, symbols: this.symbols, gear: this.rawGear,
        items: [...this.items.values()],
      });
    }
    return { cached: !!cached, data: !!data };
  }

  apply(data) {
    if (data.full) this.items.clear();
    const f = data.fields;
    for (const row of data.items) {
      const item = {};
      for (let i = 0; i < f.length; i++) item[f[i]] = row[i];
      this.items.set(item.id, item);
    }
    for (const id of data.deleted || []) this.items.delete(id);
    this.rawTypes = data.types;
    this.types = namedTypes(data.types);
    this.rawGear = data.gear;
    this.gear = labelledGear(data.gear); // the viewer's Garmin equipment (item.gear = [uuid, ...])
    this.symbols = data.symbols || {};
    this.rev = data.rev;
    this.scope = data.scope;
  }

  // what both views count: not hidden, not the GPX copy of a Garmin activity
  *visible() {
    for (const it of this.items.values()) if (!it.hidden && !it.dup) yield it;
  }
}

// weather during a tour (item.wx = [category, °C mean, °C min, °C max, mm, cm snow, km/h wind,
// km/h gusts] or null): categories in order of severity, with label and icon
export const WEATHER = [
  { key: "clear", label: tr("Sonnig"), icon: "wb_sunny" },
  { key: "cloudy", label: tr("Bewölkt"), icon: "cloud" },
  { key: "fog", label: tr("Nebel"), icon: "blur_on" },
  { key: "rain", label: tr("Regen"), icon: "umbrella" },
  { key: "snow", label: tr("Schnee"), icon: "ac_unit" },
  { key: "storm", label: tr("Gewitter"), icon: "thunderstorm" },
];

export function weatherInfo(key) {
  return WEATHER.find((w) => w.key === key) || null;
}

// "18 °C · Regen 4 mm" - short, for lists and popups
export function weatherText(wx) {
  if (!wx) return "";
  const [cat, temp, , , rain, snow] = wx;
  const parts = [];
  if (temp != null) parts.push(`${Math.round(temp)} °C`);
  const info = weatherInfo(cat);
  if (info) {
    let label = info.label;
    if (cat === "rain" && rain) label += ` ${Math.round(rain)} mm`;
    if (cat === "snow" && snow) label += ` ${Math.round(snow)} cm`;
    parts.push(label);
  }
  return parts.join(" · ");
}

// ------------------------------------------------------------ time of day, day and night
//
// "Uhrzeit": clock time in the browser's zone (as the map and lists show it), in minutes
// since midnight - [start, end], end = start + duration (past 1440 when the tour runs over
// midnight). The clock window is circular like the sun's (22:00-02:00).
// Both filters take the tours that cover their whole window: begun at or before its start
// and ended at or after its end (a window of no width: the tours under way at that moment).
// "Tag & Nacht": where the sun is, as a position on a fixed axis of one solar day: solar
// midnight 0 -> start of civil dawn (sun at -6°) -> sunrise -> solar noon 0.5 -> sunset ->
// end of civil dusk -> solar midnight 1. Between these moments the position runs linearly
// in time, so the axis means the same everywhere: 21:00 in June at 48° N is dusk, in
// December deep night, and 05:00 is light in June but dark in Bergen in winter. Days the
// sun never rises (or never sets / never gets 6° below the horizon) collapse the missing
// phases: their moments move to noon (sun always below) or to midnight (always above).
// (night gets the most room: drawn shorter it looked shorter than the day)
export const SUN_AXIS = [0, 0.22, 0.32, 0.5, 0.68, 0.78, 1];
// colours along the axis (the strip of the filter and of the detail view): the twilights lean
// to the dark side, so the night reads as long as it is
export const SUN_GRADIENT = [[0, "night"], [0.21, "night"], [0.29, "twilight"], [0.335, "day"], [0.665, "day"],
                             [0.71, "twilight"], [0.79, "night"], [1, "night"]];
// the strip the filter draws, in axis order (labels for the slider ends)
export const SUN_PHASES = [
  { key: "night", label: tr("Nacht"), icon: "dark_mode", from: 0, to: 0.22 },
  { key: "dawn", label: tr("Morgendämmerung"), icon: "wb_twilight", from: 0.22, to: 0.32 },
  { key: "am", label: tr("Vormittag"), icon: "light_mode", from: 0.32, to: 0.5 },
  { key: "pm", label: tr("Nachmittag"), icon: "light_mode", from: 0.5, to: 0.68 },
  { key: "dusk", label: tr("Abenddämmerung"), icon: "wb_twilight", from: 0.68, to: 0.78 },
  { key: "night", label: tr("Nacht"), icon: "dark_mode", from: 0.78, to: 1 },
];
const SUN_MOMENTS = { 0: tr("Mitternacht"), 0.22: tr("Morgengrauen"), 0.32: tr("Sonnenaufgang"), 0.5: tr("Mittag"),
                      0.68: tr("Sonnenuntergang"), 0.78: tr("Dunkelheit") };
const RAD = Math.PI / 180;
const DAY_S = 86400;

// one solar day: day = whole days since 1970 of the local mean solar date ->
// {noon (unix s), rise, civil (hour angles in s: sunrise / civil dawn this long before noon)}
export function sunDay(day, lat, lon) {
  const year = new Date(day * DAY_S * 1000).getUTCFullYear();
  const doy = day - Date.UTC(year, 0, 1) / 1000 / DAY_S;
  const g = (2 * Math.PI / 365) * doy; // fractional year (NOAA), accurate to a minute or two
  const eot = 229.18 * (0.000075 + 0.001868 * Math.cos(g) - 0.032077 * Math.sin(g)
    - 0.014615 * Math.cos(2 * g) - 0.040849 * Math.sin(2 * g)); // minutes
  const decl = 0.006918 - 0.399912 * Math.cos(g) + 0.070257 * Math.sin(g) - 0.006758 * Math.cos(2 * g)
    + 0.000907 * Math.sin(2 * g) - 0.002697 * Math.cos(3 * g) + 0.00148 * Math.sin(3 * g);
  const phi = lat * RAD;
  const angle = (h0) => {
    const c = (Math.sin(h0 * RAD) - Math.sin(phi) * Math.sin(decl)) / (Math.cos(phi) * Math.cos(decl));
    // never that low: no such moment (0 = at noon); never that high: all day (12 h = midnight)
    return Number.isNaN(c) ? 0 : (Math.acos(Math.min(1, Math.max(-1, c))) / (2 * Math.PI)) * DAY_S;
  };
  return { noon: day * DAY_S + (720 - 4 * lon - eot) * 60, rise: angle(-0.833), civil: angle(-6) };
}

// position on the sun axis at unix time t, unwrapped: whole solar days + [0, 1)
export function sunPhase(t, lat, lon) {
  let day = Math.floor((t + lon * 240) / DAY_S);
  let d = sunDay(day, lat, lon);
  if (t < d.noon - DAY_S / 2) d = sunDay(--day, lat, lon);
  else if (t >= d.noon + DAY_S / 2) d = sunDay(++day, lat, lon);
  const x = t - d.noon, half = DAY_S / 2;
  const xs = [-half, -d.civil, -d.rise, 0, d.rise, d.civil, half];
  for (let i = 0; i < 6; i++) {
    if (x < xs[i + 1]) return day + SUN_AXIS[i] + ((SUN_AXIS[i + 1] - SUN_AXIS[i]) * (x - xs[i])) / (xs[i + 1] - xs[i]);
  }
  return day + 1;
}

// the first point of an encoded polyline (no need to decode a whole track for it)
export function polylineStart(str, precision = 5) {
  if (!str) return null;
  const factor = 10 ** precision, out = [];
  let index = 0;
  for (let k = 0; k < 2; k++) {
    let shift = 0, result = 0, byte;
    do {
      if (index >= str.length) return null;
      byte = str.charCodeAt(index++) - 63;
      result |= (byte & 0x1f) << shift;
      shift += 5;
    } while (byte >= 0x20);
    out.push((result & 1 ? ~(result >> 1) : result >> 1) / factor);
  }
  return [out[1], out[0]]; // [lon, lat]
}

const spans = new WeakMap(); // item -> {clock, sun}: computed once per item object

// -> {clock: [start, end] minutes | null, sun: [position 0..1, length on the axis] | null}
// Tours without a time (planned, undated) have neither, tours without a place no sun.
export function timeSpans(it) {
  let s = spans.get(it);
  if (s) return s;
  s = { clock: null, sun: null };
  if (it.start != null && !it.plan) {
    const dur = it.dur > 0 ? it.dur : 0;
    const d = new Date(it.start * 1000);
    const m = d.getHours() * 60 + d.getMinutes() + d.getSeconds() / 60;
    s.clock = [m, m + dur / 60];
    const at = it.lon != null && it.lat != null ? [it.lon, it.lat] : polylineStart(it.geom);
    if (at) {
      const a = sunPhase(it.start, at[1], at[0]), b = sunPhase(it.start + dur, at[1], at[0]);
      s.sun = [a - Math.floor(a), Math.max(0, b - a)];
    }
  }
  spans.set(it, s);
  return s;
}

// How a tour [start, start + length] has to sit in a window [from, to] on a circular axis of
// `period` (on some day):
//   touch  - under way at some time in the window (the default: a wider window finds more)
//   inside - started and finished within the window
//   cover  - started at or before the window's start, still under way at its end
// A window of width 0 is one moment: "touch" and "cover" both mean under way then.
export const TIME_MODES = ["touch", "inside", "cover"];

function inWindow(start, length, from, to, period, mode) {
  const w = to - from, eps = 1e-6 * period;
  if (w >= period) return true;
  const wrap = (v) => {
    const x = ((v % period) + period) % period;
    return x > period - eps ? 0 : x; // the same moment, give or take rounding
  };
  const d = wrap(from - start); // from the tour's start to the window's
  const e = wrap(start - from); // from the window's start to the tour's
  if (mode === "cover") return d + w <= length + eps;
  if (mode === "inside") return e + length <= w + eps;
  return d <= length + eps || e <= w + eps;
}

// a window on the circular sun axis: from in [0, 1), to in [from, from + 1]
export function sunWindowMatch(sun, from, to, mode = "touch") {
  return inWindow(sun[0], sun[1], from, to, 1, mode);
}

// the same on the clock (minutes): to may pass midnight (1440)
export function clockWindowMatch(clock, from, to, mode = "touch") {
  return inWindow(clock[0], clock[1] - clock[0], from, to, 1440, mode);
}

// the colour at a point of the sun axis: between two SUN_GRADIENT tones -> {a, b, f (0..1 of b)}
export function sunTone(p) {
  const x = ((p % 1) + 1) % 1;
  for (let i = 0; i < SUN_GRADIENT.length - 1; i++) {
    const [s0, a] = SUN_GRADIENT[i], [s1, b] = SUN_GRADIENT[i + 1];
    if (x <= s1) return { a, b, f: s1 > s0 ? (x - s0) / (s1 - s0) : 0 };
  }
  return { a: "night", b: "night", f: 0 };
}

// The sky over a stretch of time at one place, for a strip from t0 to t1 (unix s):
// {stops: [{x (0..1 of the strip), a, b, f}] - colour stops to draw as a gradient,
//  events: [{t, x, key: dawn | sunrise | sunset | dusk, label}] - what happens in between,
//  runs: [{from, to (0..1), tone: night | twilight | day}] - stretches of one sky, for symbols}
export function sunStrip(t0, t1, lat, lon) {
  const span = Math.max(1, t1 - t0);
  const p0 = sunPhase(t0, lat, lon), p1 = sunPhase(t1, lat, lon);
  const timeOf = (target) => { // the phase only grows: bisect
    let lo = t0, hi = t1;
    for (let k = 0; k < 40; k++) {
      const mid = (lo + hi) / 2;
      if (sunPhase(mid, lat, lon) < target) lo = mid; else hi = mid;
    }
    return (lo + hi) / 2;
  };
  const stops = [{ x: 0, ...sunTone(p0) }];
  for (let day = Math.floor(p0); day <= Math.floor(p1); day++) {
    for (const [at, tone] of SUN_GRADIENT) {
      const target = day + at;
      if (target <= p0 || target >= p1) continue;
      stops.push({ x: (timeOf(target) - t0) / span, a: tone, b: tone, f: 0 });
    }
  }
  stops.push({ x: 1, ...sunTone(p1) });
  const events = [];
  const MOMENTS = [["dawn", -1, "civil", tr("Morgengrauen")], ["sunrise", -1, "rise", tr("Sonnenaufgang")],
                   ["sunset", 1, "rise", tr("Sonnenuntergang")], ["dusk", 1, "civil", tr("Dunkelheit")]];
  const first = Math.floor((t0 + lon * 240) / DAY_S) - 1, last = Math.floor((t1 + lon * 240) / DAY_S) + 1;
  for (let day = first; day <= last; day++) {
    const d = sunDay(day, lat, lon);
    for (const [key, sign, angle, label] of MOMENTS) {
      if (d[angle] <= 0 || d[angle] >= DAY_S / 2) continue; // polar day / night: no such moment
      const t = d.noon + sign * d[angle];
      if (t >= t0 && t <= t1) events.push({ t, x: (t - t0) / span, key, label });
    }
  }
  events.sort((a, b) => a.t - b.t);
  const runs = [], N = 120;
  for (let i = 0; i < N; i++) {
    const tone = sunTone(sunPhase(t0 + ((i + 0.5) / N) * span, lat, lon));
    const key = tone.f < 0.5 ? tone.a : tone.b;
    if (runs.length && runs.at(-1).tone === key) runs.at(-1).to = (i + 1) / N;
    else runs.push({ from: i / N, to: (i + 1) / N, tone: key });
  }
  return { stops, events, runs };
}

// symbols on a sky strip: one per stretch of one sky (another every ~30 %), none on slivers
export const SKY_ICONS = { night: "dark_mode", twilight: "wb_twilight", day: "light_mode" };
export function skySymbols(runs, minWidth = 0.07) {
  const out = [];
  for (const r of runs) {
    const w = r.to - r.from;
    if (w < minWidth) continue;
    const n = Math.max(1, Math.floor(w / 0.3));
    for (let k = 0; k < n; k++) out.push({ x: r.from + (w * (k + 0.5)) / n, tone: r.tone, icon: SKY_ICONS[r.tone] });
  }
  return out;
}

// "Sonnenuntergang", "Vormittag" - a point on the sun axis (any number, taken mod 1)
export function sunLabel(p) {
  const x = Math.round((((p % 1) + 1) % 1) * 100) / 100;
  if (SUN_MOMENTS[x] != null) return SUN_MOMENTS[x];
  return SUN_PHASES.find((ph) => x >= ph.from && x < ph.to)?.label ?? tr("Mitternacht");
}

// minutes -> "06:30" (1440 -> "24:00", past midnight from the next day: 1500 -> "01:00")
export function clockText(m) {
  if (m > 1440) m -= 1440;
  const h = Math.floor(m / 60), mm = Math.round(m % 60);
  return `${String(h).padStart(2, "0")}:${String(mm).padStart(2, "0")}`;
}

// The filter as the map serializes it (also stored in smart folders):
// {text, types: [keys] | null, from, to (epoch s, month bounds) | null,
//  distMin, distMax (km), durMin, durMax (h), ascMin, ascMax (m), spdMin, spdMax (km/h) | null,
//  pois: bool,
//  rec: "recorded" | "planned" | "none" | null (both),
//  wx: [weather categories] | null, tempMin, tempMax (°C, mean during the tour) | null,
//  gear: [uuid] | null, clockFrom, clockTo (minutes, from in [0, 1440), to in [from, from + 1440];
//  one of them null = 0 / 1440) | null, sunFrom, sunTo (window on the sun axis, from in [0, 1),
//  to in [from, from + 1]) | null, timeMode: how a tour sits in those windows (TIME_MODES,
//  default "touch")}
export function matchesFilter(it, f, typeKey) {
  const name = (it.name || "").toLowerCase();
  if (f.text && !name.includes(f.text.toLowerCase())) return false;
  if (it.kind === "poi") return f.pois !== false;
  // Garmin activities without a track (statistics only, never on the map) have no geometry
  if (!it.geom && it.kind !== "activity") return false;
  if (f.types && !f.types.includes(typeKey)) return false;
  if (f.rec != null && (f.rec === "none" || (f.rec === "planned") !== !!it.plan)) return false;
  if (f.from != null && (it.start == null || it.start < f.from || it.start >= f.to)) return false;
  const km = (it.dist ?? 0) / 1000, h = (it.dur ?? -3600) / 3600;
  if (f.distMin != null && km < f.distMin) return false;
  if (f.distMax != null && km > f.distMax) return false;
  if ((f.durMin != null || f.durMax != null) && h < 0) return false;
  if (f.durMin != null && h < f.durMin) return false;
  if (f.durMax != null && h > f.durMax) return false;
  const asc = it.asc ?? -1; // no elevation data: out as soon as the ascent is filtered
  if ((f.ascMin != null || f.ascMax != null) && asc < 0) return false;
  if (f.ascMin != null && asc < f.ascMin) return false;
  if (f.ascMax != null && asc > f.ascMax) return false;
  if (f.spdMin != null || f.spdMax != null) { // no tempo (planned, no times): out once it filters
    const kmh = tempoOf(it);
    if (kmh == null || (f.spdMin != null && kmh < f.spdMin) || (f.spdMax != null && kmh > f.spdMax)) return false;
  }
  // weather: tours without weather (planned, too old, not fetched yet) drop out once it filters
  if (f.wx && !(it.wx && f.wx.includes(it.wx[0]))) return false;
  // equipment: tours without any (no Garmin, not the viewer's) drop out once it filters
  if (f.gear && !(it.gear && it.gear.some((g) => f.gear.includes(g)))) return false;
  const temp = it.wx?.[1];
  if ((f.tempMin != null || f.tempMax != null) && temp == null) return false;
  if (f.tempMin != null && temp < f.tempMin) return false;
  if (f.tempMax != null && temp > f.tempMax) return false;
  // time of day / day and night, as f.timeMode says (see inWindow); without times (planned,
  // undated) or - for the sun - without a place, a tour drops out once they filter
  if (f.clockFrom != null || f.clockTo != null) {
    const c = timeSpans(it).clock;
    if (!c || !clockWindowMatch(c, f.clockFrom ?? 0, f.clockTo ?? 1440, f.timeMode)) return false;
  }
  if (f.sunFrom != null) {
    const sun = timeSpans(it).sun;
    if (!sun || !sunWindowMatch(sun, f.sunFrom, f.sunTo, f.timeMode)) return false;
  }
  return true;
}

// the map's last filter, so the dashboard can start where the map left off (per browser)
export function saveLastFilter(cacheKey, filter) {
  try {
    localStorage.setItem(`pf-filter-${cacheKey}`, JSON.stringify(filter));
  } catch (e) {
    /* convenience only */
  }
}

export function loadLastFilter(cacheKey) {
  try {
    return JSON.parse(localStorage.getItem(`pf-filter-${cacheKey}`) || "null");
  } catch (e) {
    return null;
  }
}
