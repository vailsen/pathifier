// Route planner: pure logic without DOM or map (tests: tests/js/plan_test.mjs).
// Waypoints [{lon, lat, name?, straight?}], legs between consecutive points (plus back to the
// start for a round trip), the compact leg format from the server (app/routing/codec.py),
// undo/redo, where a click on the line inserts a point, profile/statistics along the route.

import { DEC, tr } from "/static/js/pathifier_i18n.js";

export const COORD_Q = 1e5;
export const ELE_Q = 10;
const R = 6371008.8;

// surface / way classes, same numbers as app/routing/codec.py
export const SURFACES = [
  { key: "unknown", label: tr("unbekannt"), color: "#C9C4B8" },
  { key: "paved", label: "Asphalt", color: "#6B7280" },
  { key: "compact", label: tr("fest"), color: "#2A78D6" },
  { key: "gravel", label: tr("Schotter"), color: "#EDA100" },
  { key: "natural", label: tr("Pfad"), color: "#008300" },
];
export const WAYS = [tr("sonstige"), tr("Straße"), tr("Nebenstraße"), tr("Radweg"), tr("Feldweg"), tr("Pfad")];
export const F_CYCLE_ROUTE = 1;
export const F_HIKING_ROUTE = 2;

export function undelta(values) {
  const out = new Array(values.length);
  let acc = 0;
  for (let i = 0; i < values.length; i++) out[i] = acc += values[i];
  return out;
}

export function encodeCoords(coords) {
  const d = (vals) => vals.map((v, i) => v - (i ? vals[i - 1] : 0));
  const lon = d(coords.map((c) => Math.round(c[0] * COORD_Q)));
  const lat = d(coords.map((c) => Math.round(c[1] * COORD_Q)));
  const hasEle = coords.every((c) => c.length > 2 && c[2] != null);
  return { lon, lat, ele: hasEle ? d(coords.map((c) => Math.round(c[2] * ELE_Q))) : null };
}

export function decodeCoords(enc) {
  const lon = undelta(enc.lon), lat = undelta(enc.lat);
  const ele = enc.ele ? undelta(enc.ele) : null;
  return lon.map((v, i) => [v / COORD_Q, lat[i] / COORD_Q, ele ? ele[i] / ELE_Q : null]);
}

// a server leg -> {ok, coords, dist, ascent, descent, time, sections, straight, far, error, message}
export function decodeLeg(leg) {
  if (!leg || !leg.ok) return { ok: false, error: leg?.error || "unavailable", message: leg?.message || "", index: leg?.index ?? null };
  return {
    ok: true, coords: decodeCoords(leg), dist: leg.dist_m, ascent: leg.ascent_m, descent: leg.descent_m,
    time: leg.time_s, sections: leg.sections || [], straight: !!leg.straight, far: leg.far || [],
    known: leg.known_m ?? null, newTiles: leg.new_tiles || [],
  };
}

export function haversine(a, b) {
  const toRad = Math.PI / 180;
  const dLat = (b[1] - a[1]) * toRad, dLon = (b[0] - a[0]) * toRad;
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(a[1] * toRad) * Math.cos(b[1] * toRad) * Math.sin(dLon / 2) ** 2;
  return 2 * R * Math.asin(Math.min(1, Math.sqrt(h)));
}

// ------------------------------------------------------------------ waypoints and legs

// pairs [a, b, straight] for the current waypoints (a round trip closes back to the start)
export function legPairs(wps, loop) {
  const pts = loop && wps.length >= 2 ? [...wps, wps[0]] : wps;
  const out = [];
  for (let i = 0; i + 1 < pts.length; i++) {
    out.push([[pts[i].lon, pts[i].lat], [pts[i + 1].lon, pts[i + 1].lat], !!pts[i].straight]);
  }
  return out;
}

// cache key of a leg in the browser (profile + options + both ends + beeline)
export function legKey(profileKey, pair) {
  const r = (v) => v.toFixed(6);
  return `${profileKey}|${r(pair[0][0])},${r(pair[0][1])}|${r(pair[1][0])},${r(pair[1][1])}|${pair[2] ? 1 : 0}`;
}

// a click on an empty route: 1st = start, 2nd = destination, later ones append a new destination
export function addPoint(wps, lngLat) {
  return [...wps, { lon: lngLat[0], lat: lngLat[1] }];
}

export function insertPoint(wps, index, lngLat) {
  const out = wps.slice();
  out.splice(index, 0, { lon: lngLat[0], lat: lngLat[1] });
  return out;
}

export function movePoint(wps, index, lngLat) {
  return wps.map((w, i) => (i === index ? { ...w, lon: lngLat[0], lat: lngLat[1] } : w));
}

export function removePoint(wps, index) {
  return wps.filter((_, i) => i !== index);
}

export function setPoint(wps, index, changes) {
  return wps.map((w, i) => (i === index ? { ...w, ...changes } : w));
}

// reverse the direction; a "straight" flag belongs to the leg *from* a point, so it moves along
export function reversePoints(wps, loop) {
  const n = wps.length;
  if (n < 2) return wps.slice();
  if (!loop) {
    return wps.map((w, i) => {
      const src = wps[n - 1 - i];
      const legFrom = n - 2 - i; // the reversed leg i was leg n-2-i before
      return { ...src, straight: legFrom >= 0 ? !!wps[legFrom].straight : false };
    });
  }
  // round trip: keep the start, walk the other way
  const order = [0, ...Array.from({ length: n - 1 }, (_, k) => n - 1 - k)];
  return order.map((src, i) => {
    const next = order[(i + 1) % n];
    // old leg between src and next went next -> src, it was "from next"
    return { ...wps[src], straight: !!wps[next].straight };
  });
}

// move the start to the destination: "Als Start", "Als Ziel"
export function makeStart(wps, index) {
  const out = wps.slice();
  const [w] = out.splice(index, 1);
  return [w, ...out];
}

export function makeEnd(wps, index) {
  const out = wps.slice();
  const [w] = out.splice(index, 1);
  return [...out, w];
}

// ------------------------------------------------------------------ hit testing

// local metres around a latitude (good enough within a few kilometres)
function projector(lat0) {
  const k = Math.cos((lat0 * Math.PI) / 180) * 111320;
  return (p) => [p[0] * k, p[1] * 111320];
}

// closest point on the route: {leg, i (segment index), t, dist (m), pt}
export function nearestOnLegs(legCoords, lngLat) {
  const P = projector(lngLat[1]);
  const [px, py] = P(lngLat);
  let best = null;
  legCoords.forEach((coords, leg) => {
    if (!coords) return;
    for (let i = 0; i + 1 < coords.length; i++) {
      const [ax, ay] = P(coords[i]), [bx, by] = P(coords[i + 1]);
      const dx = bx - ax, dy = by - ay, len2 = dx * dx + dy * dy;
      const t = len2 ? Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / len2)) : 0;
      const d = Math.hypot(px - (ax + t * dx), py - (ay + t * dy));
      if (!best || d < best.dist) {
        best = { leg, i, t, dist: d,
                 pt: [coords[i][0] + t * (coords[i + 1][0] - coords[i][0]), coords[i][1] + t * (coords[i + 1][1] - coords[i][1])] };
      }
    }
  });
  return best;
}

// where a point clicked on the line goes in the waypoint list: after the start of its leg
export function insertIndex(legCoords, lngLat) {
  const hit = nearestOnLegs(legCoords, lngLat);
  return hit ? hit.leg + 1 : null;
}

// ------------------------------------------------------------------ undo / redo

export class UndoStack {
  constructor(limit = 100) {
    this.limit = limit;
    this.past = [];
    this.future = [];
  }
  push(state) {
    this.past.push(JSON.stringify(state));
    if (this.past.length > this.limit) this.past.shift();
    this.future = [];
  }
  canUndo() { return this.past.length > 0; }
  canRedo() { return this.future.length > 0; }
  undo(current) {
    if (!this.past.length) return null;
    this.future.push(JSON.stringify(current));
    return JSON.parse(this.past.pop());
  }
  redo(current) {
    if (!this.future.length) return null;
    this.past.push(JSON.stringify(current));
    return JSON.parse(this.future.pop());
  }
}

// ------------------------------------------------------------------ profile and statistics

// legs (decoded) -> {dist[], ele[], lon[], lat[], sections: [{from, to, surface, way, flags}],
// marks: [distance of each waypoint], total, ascent, descent, time, surfaces: {key: metres},
// cycle (metres on cycle routes), maxEle, minEle, straight (metres as beeline)}
export function routeProfile(legs) {
  const dist = [], ele = [], lon = [], lat = [], sections = [], marks = [0];
  let total = 0, ascent = 0, descent = 0, time = 0, straight = 0, known = 0, knownOk = true;
  const newTiles = new Set();
  for (const leg of legs) {
    if (!leg || !leg.ok) { marks.push(total); continue; }
    const base = dist.length;
    const offset = total;
    const c = leg.coords;
    const local = [0];
    for (let i = 1; i < c.length; i++) local.push(local[i - 1] + haversine(c[i - 1], c[i]));
    const scale = local[local.length - 1] > 0 && leg.dist ? leg.dist / local[local.length - 1] : 1;
    for (let i = base ? 1 : 0; i < c.length; i++) {
      dist.push(offset + local[i] * scale);
      ele.push(c[i][2]);
      lon.push(c[i][0]);
      lat.push(c[i][1]);
    }
    const secs = leg.sections.length ? leg.sections : [[0, 0, 0, 0]];
    secs.forEach((s, k) => {
      const end = k + 1 < secs.length ? secs[k + 1][0] : c.length - 1;
      sections.push({ from: offset + local[Math.min(s[0], c.length - 1)] * scale, to: offset + local[end] * scale,
                      surface: s[1], way: s[2], flags: s[3] || 0 });
    });
    total += leg.dist ?? local[local.length - 1];
    ascent += leg.ascent || 0;
    descent += leg.descent || 0;
    time += leg.time || 0;
    if (leg.straight) straight += leg.dist || 0;
    if (leg.known == null) knownOk = false; else known += leg.known;
    for (const t of leg.newTiles || []) newTiles.add(t);
    marks.push(total);
  }
  const surfaces = Object.fromEntries(SURFACES.map((s) => [s.key, 0]));
  let cycle = 0;
  for (const s of sections) {
    surfaces[SURFACES[s.surface]?.key || "unknown"] += s.to - s.from;
    if (s.flags & F_CYCLE_ROUTE) cycle += s.to - s.from;
  }
  const withEle = ele.filter((v) => v != null);
  return {
    dist, ele, lon, lat, sections, marks, total, ascent, descent, time, surfaces, cycle, straight,
    known: knownOk ? known : null, newTiles,
    maxEle: withEle.length ? Math.max(...withEle) : null, minEle: withEle.length ? Math.min(...withEle) : null,
  };
}

// steepest gradient over at least `window` metres (in %)
export function maxGrade(profile, window = 100) {
  const { dist, ele } = profile;
  let best = 0;
  let j = 0;
  for (let i = 0; i < dist.length; i++) {
    if (ele[i] == null) continue;
    while (j < i && dist[i] - dist[j] > window) j++;
    for (let k = Math.max(0, j - 1); k < i; k++) {
      if (ele[k] == null || dist[i] - dist[k] < window * 0.8) continue;
      const g = Math.abs((ele[i] - ele[k]) / (dist[i] - dist[k])) * 100;
      if (g > best) best = g;
      break;
    }
  }
  return best;
}

// duration with a pace model {v, k_up, k_down} (app/routing/pace.py)
export function paceSeconds(p, dist, ascent, descent) {
  return (dist + p.k_up * ascent + p.k_down * descent) / p.v;
}

export function fmtKm(m) {
  if (m == null) return "–";
  return m < 1000 ? `${Math.round(m)} m` : `${(m / 1000).toFixed(m < 10000 ? 2 : 1).replace(".", DEC)} km`;
}

export function fmtDuration(s) {
  if (!s && s !== 0) return "–";
  const t = Math.round(s / 60), h = Math.floor(t / 60), m = t % 60; // 3 h 59.8 min = 4 h 00
  return h ? `${h}:${String(m).padStart(2, "0")} h` : `${m} min`;
}

// ---------------------------------------------------------------- suggestion sliders
// Length and climbing are sliders whose scale follows the value: let go in its upper quarter
// and the scale grows one step (before it is maxed out), let go in its lowest quarter and it
// shrinks (fine steps for short tours, room for long ones) - no number inputs.
export const LENGTH_SCALES = [10, 20, 50, 100, 200, 300]; // km at the right end
export const ASCENT_SCALES = [1000, 2000, 4000]; // hm at the right end (25 hm steps at first)

export const SCALE_GROW = 0.75; // let go above this share of the scale: it grows

// the scale for a value: unchanged while it sits between a quarter and three quarters of it
export function scaleFor(value, scales, current = null) {
  const v = Math.max(0, value || 0);
  const fit = scales.find((m) => v < SCALE_GROW * m) ?? scales[scales.length - 1];
  if (current == null || !scales.includes(current)) return fit;
  const i = scales.indexOf(current);
  if (v >= SCALE_GROW * current && i < scales.length - 1) return scales[i + 1]; // upper quarter: grow
  if (v <= 0.25 * current && fit < current) return fit; // far down: shrink
  return current;
}

export function lengthStep(max) {
  return max <= 10 ? 0.5 : max <= 50 ? 1 : max <= 100 ? 2 : 5;
}

export function ascentStep(max) {
  return max / 40;
}

// ------------------------------------------------------------------ time along the route
// Where the user is when: the whole duration (distance / average speed) spread over the route
// by how hard each piece is - climbs and rough surfaces take longer, gentle descents less. The
// shares always add up to the whole, so the chosen average speed holds.
export const FOOT_TYPES = new Set(["hiking", "walking", "running", "trail_running"]);
// surface factors in SURFACES order: unknown, paved, compact, gravel, natural
export const SURFACE_COST = {
  foot: [1.02, 1.0, 1.0, 1.03, 1.08],
  bike: [1.1, 1.0, 1.1, 1.25, 1.45],
  mtb: [1.05, 1.0, 1.0, 1.1, 1.2],
};

// how important places to stop are ("Einkehr"): none, one, some, many. Many = about four on a
// 30 km hike or an 80 km ride, some = half of that; the count the search aims for
export const STOP_LEVELS = [
  { label: tr("keine"), value: 0 }, { label: tr("eine"), value: 1 }, { label: tr("mittel"), value: 2 }, { label: tr("groß"), value: 3 },
];
const KM_PER_STOP = { foot: 30 / 4, bike: 80 / 4, mtb: 50 / 4 };
export const MAX_WANT_STOPS = 8;
export function stopsWanted(level, km, sport) {
  if (!(level > 0)) return 0;
  if (level === 1) return 1;
  const per = (KM_PER_STOP[sport] || KM_PER_STOP.foot) * (level === 2 ? 2 : 1);
  return Math.max(level === 2 ? 1 : 2, Math.min(MAX_WANT_STOPS, Math.round(km / per)));
}

export function sportOf(type) {
  if (FOOT_TYPES.has(type)) return "foot";
  return type === "mtb" ? "mtb" : "bike";
}

// how much longer a stretch with this grade (%) takes than a flat one
export function gradeCost(grade, sport) {
  const g = grade / 100;
  if (sport === "foot") return Math.exp(3.5 * (Math.abs(g + 0.05) - 0.05)); // Tobler's hiking function
  if (g >= 0) return 1 + 22 * g; // 5 %: about twice the time, 10 %: three times
  return Math.max(0.6, 1 + 6 * g); // downhill faster, but braking from about -7 %
}

// prof: [{d, grade}] (pathifier_sim.gradeProfile), sections: [{from, to, surface}] ->
// cumulative share of the whole duration at each prof point (0 ... 1)
export function timeShares(prof, sections, sport) {
  if (!prof.length) return [];
  const surf = SURFACE_COST[sport] || SURFACE_COST.bike;
  let k = 0;
  const surfaceAt = (d) => {
    while (k < sections.length - 1 && d > sections[k].to) k++;
    const s = sections[k];
    return s && d >= s.from - 1 ? surf[s.surface] ?? surf[0] : surf[0];
  };
  const cum = [0];
  for (let i = 1; i < prof.length; i++) {
    const len = prof[i].d - prof[i - 1].d;
    const mid = (prof[i].d + prof[i - 1].d) / 2;
    const grade = (prof[i].grade + prof[i - 1].grade) / 2;
    cum.push(cum[i - 1] + len * gradeCost(grade, sport) * surfaceAt(mid));
  }
  const total = cum[cum.length - 1] || 1;
  return cum.map((c) => c / total);
}

// pace (s/km) <-> m/s for the speed slider on foot
export const paceToSpeed = (secPerKm) => 1000 / secPerKm;
export const speedToPace = (ms) => 1000 / ms;
export function fmtPace(secPerKm) {
  const s = Math.round(secPerKm);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")} min/km`;
}

// the point `d` metres along a line of [lon, lat] (the end if beyond)
export function pointAlong(coords, d) {
  if (!coords.length) return null;
  let acc = 0;
  for (let i = 1; i < coords.length; i++) {
    const seg = haversine(coords[i - 1], coords[i]);
    if (acc + seg >= d && seg > 0) {
      const t = (d - acc) / seg;
      return [coords[i - 1][0] + (coords[i][0] - coords[i - 1][0]) * t, coords[i - 1][1] + (coords[i][1] - coords[i - 1][1]) * t];
    }
    acc += seg;
  }
  return coords[coords.length - 1].slice(0, 2);
}
