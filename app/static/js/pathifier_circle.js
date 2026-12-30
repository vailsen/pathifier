// "Umkreis": which tours pass through a circle on the map, and what they add up to. Pure
// functions (tests: tests/js/circle_test.mjs); pathifier_map.js draws the circle, moves it
// and filters the map with the result - all in the browser.

import { DEC } from "/static/js/pathifier_i18n.js";

export const MIN_DIAMETER = 20; // m: one street crossing, e.g. the commute
export const MAX_DIAMETER = 50000;
export const DEFAULT_DIAMETER = 1000;
const EARTH = 6371008.8; // m
const DEG = Math.PI / 180;

// the slider runs logarithmically (0..1000): fine steps around a street, big ones for a region
export const SLIDER_MAX = 1000;
const SPAN = Math.log(MAX_DIAMETER / MIN_DIAMETER);

export function sliderToDiameter(v) {
  const d = MIN_DIAMETER * Math.exp((Math.min(SLIDER_MAX, Math.max(0, v)) / SLIDER_MAX) * SPAN);
  return roundDiameter(d);
}

export function diameterToSlider(d) {
  const c = Math.min(MAX_DIAMETER, Math.max(MIN_DIAMETER, d));
  return Math.round((Math.log(c / MIN_DIAMETER) / SPAN) * SLIDER_MAX);
}

// tidy numbers: 10 m steps below 1 km, 50 m below 5 km, then 100 m / 500 m
export function roundDiameter(d) {
  const step = d < 200 ? 5 : d < 1000 ? 10 : d < 5000 ? 50 : d < 20000 ? 100 : 500;
  return Math.min(MAX_DIAMETER, Math.max(MIN_DIAMETER, Math.round(d / step) * step));
}

export function formatDiameter(d) {
  if (d < 1000) return `${Math.round(d)} m`;
  const km = d / 1000;
  return `${(km < 10 ? km.toFixed(1) : String(Math.round(km))).replace(".", DEC)} km`;
}

// metres east/north of the centre (equirectangular: exact enough within a few dozen km)
export function localProjection([lon0, lat0]) {
  const kx = EARTH * DEG * Math.cos(lat0 * DEG), ky = EARTH * DEG;
  return (lon, lat) => [(lon - lon0) * kx, (lat - lat0) * ky];
}

export function distanceM(a, b) {
  const [x, y] = localProjection(a)(b[0], b[1]);
  return Math.hypot(x, y);
}

// the circle as a polygon ring for the map
export function circlePolygon([lon, lat], radiusM, steps = 96) {
  const kx = EARTH * DEG * Math.cos(lat * DEG), ky = EARTH * DEG;
  const ring = [];
  for (let i = 0; i <= steps; i++) {
    const a = (2 * Math.PI * i) / steps;
    ring.push([lon + (radiusM * Math.cos(a)) / kx, lat + (radiusM * Math.sin(a)) / ky]);
  }
  return ring;
}

// the circle's bounding box [minLon, minLat, maxLon, maxLat]
export function circleBounds([lon, lat], radiusM) {
  const dx = radiusM / (EARTH * DEG * Math.cos(lat * DEG)), dy = radiusM / (EARTH * DEG);
  return [lon - dx, lat - dy, lon + dx, lat + dy];
}

function boxesTouch(a, b) {
  return a[0] <= b[2] && a[2] >= b[0] && a[1] <= b[3] && a[3] >= b[1];
}

// does the line (simplified overview geometry: [[lon, lat], ...]) pass through the circle?
// Segments count, not only vertices - a long straight piece crosses a small circle without a
// point inside it
export function lineHitsCircle(coords, center, radiusM) {
  if (!coords?.length) return false;
  const p = localProjection(center), r2 = radiusM * radiusM;
  let [ax, ay] = p(coords[0][0], coords[0][1]);
  if (ax * ax + ay * ay <= r2) return true;
  for (let i = 1; i < coords.length; i++) {
    const [bx, by] = p(coords[i][0], coords[i][1]);
    const dx = bx - ax, dy = by - ay, len2 = dx * dx + dy * dy;
    const t = len2 ? Math.max(0, Math.min(1, -(ax * dx + ay * dy) / len2)) : 0;
    const cx = ax + t * dx, cy = ay + t * dy;
    if (cx * cx + cy * cy <= r2) return true;
    ax = bx;
    ay = by;
  }
  return false;
}

// ids of the tours through the circle: lines = Map id -> coords, boxes = Map id -> bbox
export function toursInCircle(lines, boxes, center, radiusM) {
  const near = circleBounds(center, radiusM);
  const out = new Set();
  for (const [id, coords] of lines) {
    const box = boxes.get(id);
    if (box && !boxesTouch(box, near)) continue;
    if (lineHitsCircle(coords, center, radiusM)) out.add(id);
  }
  return out;
}

// local calendar day (the tours happened in the viewer's time zone, near enough)
function dayKey(ts) {
  const d = new Date(ts * 1000);
  return `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
}

// what the tours in the circle add up to: [{key, count}] per type (most first), days with a
// tour there, first and last start (s)
export function circleStats(items, typeKey) {
  const types = new Map(), days = new Set();
  let first = null, last = null;
  for (const it of items) {
    const k = typeKey(it);
    types.set(k, (types.get(k) || 0) + 1);
    if (it.start == null) continue;
    days.add(dayKey(it.start));
    if (first == null || it.start < first) first = it.start;
    if (last == null || it.start > last) last = it.start;
  }
  const byType = [...types.entries()].map(([key, count]) => ({ key, count }))
    .sort((a, b) => b.count - a.count);
  return { count: items.length, types: byType, days: days.size, first, last };
}

// metres per pixel at zoom 0 on the equator (MapLibre: 512 px tiles)
const WORLD_M_PER_PX = (2 * Math.PI * 6378137) / 512;

// the zoom at which the circle fills about `share` of the map's shorter side
export function zoomForCircle(lat, diameterM, sidePx, share = 0.45) {
  const metresPerPx = diameterM / (sidePx * share);
  return Math.log2((WORLD_M_PER_PX * Math.cos(lat * DEG)) / metresPerPx);
}
