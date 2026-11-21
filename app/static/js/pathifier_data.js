// Shared by the overview map and the dashboard: the overview data (IndexedDB copy + delta
// requests), the filter predicate and formatting helpers. One source of truth for "which
// items does this filter select", so map and statistics always agree.

const CACHE_VERSION = 8; // 7: items carry "wx" (weather), 8: "gear" (Garmin equipment)

export const MONTHS = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"];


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
const DATE_FORMAT = new Intl.DateTimeFormat("de-DE", { day: "2-digit", month: "2-digit", year: "numeric" });

export function formatDate(ts) {
  if (ts == null) return "ohne Datum";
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

const OTHER_TYPE = { key: "other", name: "Sonstiges", color: "#6B7280", icon: "route", ord: 99 };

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
      this.types = cached.types;
      this.gear = cached.gear || [];
      this.symbols = cached.symbols;
      for (const row of cached.items) this.items.set(row.id, row);
      this.rev = cached.rev;
      this.scope = cached.scope;
    }
    const before = this.rev;
    if (data) this.apply(data);
    if (data && this.cacheKey && (data.items.length || data.deleted.length || !cached || data.rev !== before)) {
      cachePut(this.cacheKey, {
        v: CACHE_VERSION, rev: this.rev, scope: this.scope, types: this.types, symbols: this.symbols, gear: this.gear,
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
    this.types = data.types;
    this.gear = data.gear || []; // the viewer's Garmin equipment (item.gear = [uuid, ...])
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
  { key: "clear", label: "Sonnig", icon: "wb_sunny" },
  { key: "cloudy", label: "Bewölkt", icon: "cloud" },
  { key: "fog", label: "Nebel", icon: "blur_on" },
  { key: "rain", label: "Regen", icon: "umbrella" },
  { key: "snow", label: "Schnee", icon: "ac_unit" },
  { key: "storm", label: "Gewitter", icon: "thunderstorm" },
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

// The filter as the map serializes it (also stored in smart folders):
// {text, types: [keys] | null, from, to (epoch s, month bounds) | null,
//  distMin, distMax (km), durMin, durMax (h), ascMin, ascMax (m), spdMin, spdMax (km/h) | null,
//  pois: bool,
//  rec: "recorded" | "planned" | "none" | null (both),
//  wx: [weather categories] | null, tempMin, tempMax (°C, mean during the tour) | null}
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
