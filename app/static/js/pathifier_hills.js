// Height-map search for the round-trip generator (docs/ROUTING.md §7): the climbing of a tour
// is decided by the hills it crosses, so before any routing the browser tries thousands of
// shapes on the elevation model the map already loads (the 3D/relief tiles) and hands the
// server only the most promising ones as via points. Pure functions - no DOM, no map; the
// tiles are decoded elsewhere (pathifier_planner.js) and come in as a HeightGrid.
//
// The "string": a string of the wished length (shortened by the detour roads make) tied to
// start and destination (both the start for a round trip) and pulled taut with a finger.
// Every point the finger reaches lies in the region d(S, P) + d(P, E) <= length - an ellipse
// (a circle around the start for a round trip). A shape is a polygon S -> v1 .. vk -> E whose
// length is exactly the string's; its climbing along the height map should match the wish.

const R = 6371008.8;
const RAD = Math.PI / 180;
export const HYSTERESIS_M = 5; // as app/ingest/stats.py ASCENT_HYSTERESIS_M
export const DETOUR = 1.3; // roads vs. the straight shape (the server calibrates its own)
export const SPIKE_DEG = 35; // a corner sharper than this: on real ways mostly in and back out
export const SPIKE_COST = 0.3; // ... and what such a corner costs a shape

// corners sharper than SPIKE_DEG (for a round trip the start counts as a corner too)
export function spikes(pts, loop) {
  const angle = (a, b, c) => {
    const u = toXY(b, a), v = toXY(b, c);
    const nu = Math.hypot(u[0], u[1]), nv = Math.hypot(v[0], v[1]);
    if (!nu || !nv) return 180;
    return Math.acos(Math.max(-1, Math.min(1, (u[0] * v[0] + u[1] * v[1]) / (nu * nv)))) / RAD;
  };
  let n = 0;
  for (let i = 1; i < pts.length - 1; i++) if (angle(pts[i - 1], pts[i], pts[i + 1]) < SPIKE_DEG) n++;
  if (loop && pts.length > 3 && angle(pts[pts.length - 2], pts[0], pts[1]) < SPIKE_DEG) n++;
  return n;
}

export function dist(a, b) {
  const dLat = (b[1] - a[1]) * RAD, dLon = (b[0] - a[0]) * RAD;
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(a[1] * RAD) * Math.cos(b[1] * RAD) * Math.sin(dLon / 2) ** 2;
  return 2 * R * Math.asin(Math.min(1, Math.sqrt(h)));
}

export function pathLength(pts) {
  let s = 0;
  for (let i = 1; i < pts.length; i++) s += dist(pts[i - 1], pts[i]);
  return s;
}

// local metric frame around an origin: metres east / north
function toXY(o, p) {
  return [(p[0] - o[0]) * RAD * R * Math.cos(o[1] * RAD), (p[1] - o[1]) * RAD * R];
}
function fromXY(o, xy) {
  return [o[0] + xy[0] / (RAD * R * Math.cos(o[1] * RAD)), o[1] + xy[1] / (RAD * R)];
}

// ---------------------------------------------------------------- tiles -> grid

export function decodeTerrarium(r, g, b) { return r * 256 + g + b / 256 - 32768; }
export function decodeMapbox(r, g, b) { return -10000 + (r * 65536 + g * 256 + b) * 0.1; }

export function lonToX(lon, z) { return ((lon + 180) / 360) * 2 ** z; }
export function latToY(lat, z) {
  const s = Math.sin(lat * RAD);
  return (0.5 - Math.log((1 + s) / (1 - s)) / (4 * Math.PI)) * 2 ** z;
}

// the zoom whose tiles cover the bbox with at most maxTiles tiles (and at most maxzoom)
export function pickZoom(bbox, maxzoom = 15, maxTiles = 16) {
  for (let z = Math.min(maxzoom, 14); z >= 1; z--) {
    const nx = Math.floor(lonToX(bbox[2], z)) - Math.floor(lonToX(bbox[0], z)) + 1;
    const ny = Math.floor(latToY(bbox[1], z)) - Math.floor(latToY(bbox[3], z)) + 1;
    if (nx * ny <= maxTiles) return z;
  }
  return 1;
}

export function tilesFor(bbox, z) {
  const x0 = Math.floor(lonToX(bbox[0], z)), x1 = Math.floor(lonToX(bbox[2], z));
  const y0 = Math.floor(latToY(bbox[3], z)), y1 = Math.floor(latToY(bbox[1], z));
  const out = [];
  for (let y = y0; y <= y1; y++) for (let x = x0; x <= x1; x++) out.push({ z, x, y });
  return { x0, y0, nx: x1 - x0 + 1, ny: y1 - y0 + 1, tiles: out };
}

// Elevations in Web-Mercator pixel space: `data[(row * w) + col]`, NaN where a tile is missing.
export class HeightGrid {
  constructor(z, x0, y0, tileSize, nx, ny) {
    Object.assign(this, { z, x0, y0, tileSize, w: nx * tileSize, h: ny * tileSize });
    this.data = new Float32Array(this.w * this.h).fill(NaN);
  }

  // one decoded tile: RGBA bytes of tileSize x tileSize
  putTile(tx, ty, rgba, decode = decodeTerrarium) {
    const s = this.tileSize, ox = (tx - this.x0) * s, oy = (ty - this.y0) * s;
    for (let r = 0; r < s; r++) {
      for (let c = 0; c < s; c++) {
        const i = (r * s + c) * 4;
        this.data[(oy + r) * this.w + ox + c] = decode(rgba[i], rgba[i + 1], rgba[i + 2]);
      }
    }
  }

  // from a function (tests, synthetic terrain): ele(lon, lat) at every pixel centre
  fill(ele) {
    const n = 2 ** this.z;
    for (let r = 0; r < this.h; r++) {
      const py = this.y0 + (r + 0.5) / this.tileSize;
      const lat = Math.atan(Math.sinh(Math.PI * (1 - (2 * py) / n))) / RAD;
      for (let c = 0; c < this.w; c++) {
        const lon = ((this.x0 + (c + 0.5) / this.tileSize) / n) * 360 - 180;
        this.data[r * this.w + c] = ele(lon, lat);
      }
    }
    return this;
  }

  at(lon, lat) {
    const fx = (lonToX(lon, this.z) - this.x0) * this.tileSize - 0.5;
    const fy = (latToY(lat, this.z) - this.y0) * this.tileSize - 0.5;
    const c = Math.max(0, Math.min(this.w - 2, Math.floor(fx))), r = Math.max(0, Math.min(this.h - 2, Math.floor(fy)));
    const tx = Math.max(0, Math.min(1, fx - c)), ty = Math.max(0, Math.min(1, fy - r));
    const d = this.data, i = r * this.w + c;
    const top = d[i] * (1 - tx) + d[i + 1] * tx, bottom = d[i + this.w] * (1 - tx) + d[i + this.w + 1] * tx;
    return top * (1 - ty) + bottom * ty;
  }

  // metres per pixel at a latitude
  cellSize(lat) { return (2 * Math.PI * R * Math.cos(lat * RAD)) / (2 ** this.z * this.tileSize); }

  range() {
    let lo = Infinity, hi = -Infinity;
    for (const v of this.data) if (v === v) { if (v < lo) lo = v; if (v > hi) hi = v; }
    return [lo, hi];
  }
}

// ---------------------------------------------------------------- climbing along a line

// Up / down along a polyline sampled every `step` metres, with the same hysteresis as the
// server's ascent_descent (small wiggles are noise, not climbing).
export function lineClimb(grid, pts, step = 40) {
  let up = 0, down = 0, ref = null;
  const add = (e) => {
    if (e !== e) return;
    if (ref === null) { ref = e; return; }
    const d = e - ref;
    if (d >= HYSTERESIS_M) { up += d; ref = e; } else if (d <= -HYSTERESIS_M) { down -= d; ref = e; }
  };
  for (let i = 1; i < pts.length; i++) {
    const a = pts[i - 1], b = pts[i];
    const n = Math.max(1, Math.ceil(dist(a, b) / step));
    for (let k = i === 1 ? 0 : 1; k <= n; k++) {
      const t = k / n;
      add(grid.at(a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t));
    }
  }
  return { up, down };
}

// ---------------------------------------------------------------- the string

// the region the taut string reaches (a ring for drawing), straight length = length / detour
export function stringRegion(start, end, length, detour = DETOUR, n = 72) {
  const L = length / detour;
  const e = end || start;
  const o = start;
  const B = toXY(o, e);
  const c = [B[0] / 2, B[1] / 2], f = Math.hypot(B[0], B[1]) / 2;
  const a = L / 2, b = Math.sqrt(Math.max(0, a * a - f * f));
  const ang = Math.atan2(B[1], B[0]);
  const ring = [];
  for (let k = 0; k <= n; k++) {
    const t = (2 * Math.PI * k) / n;
    const x = a * Math.cos(t), y = b * Math.sin(t);
    ring.push(fromXY(o, [c[0] + x * Math.cos(ang) - y * Math.sin(ang), c[1] + x * Math.sin(ang) + y * Math.cos(ang)]));
  }
  const xs = ring.map((p) => p[0]), ys = ring.map((p) => p[1]);
  return { ring, bbox: [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)], straight: L };
}

// small seeded generator (reproducible searches, tests)
export function rng(seed = 1) {
  let s = seed >>> 0 || 1;
  return () => { s ^= s << 13; s >>>= 0; s ^= s >>> 17; s ^= s << 5; s >>>= 0; return s / 4294967296; };
}

// A shape through `free` points scaled about their anchor so the whole polyline has the straight
// length L. Round trip: free points scale about the start. A -> B: their offsets from the line
// S-E scale. Fixed points (the user's direction points) never move. Returns null if impossible.
function fitLength(start, end, free, fixed, L) {
  const e = end || start;
  const o = start, B = toXY(o, e), bl = Math.hypot(B[0], B[1]) || 1;
  const u = [B[0] / bl, B[1] / bl];
  const along = (p) => { const q = toXY(o, p); return q[0] * u[0] + q[1] * u[1]; };
  const build = (s) => {
    const pts = free.map((p) => {
      const q = toXY(o, p);
      if (!end) return fromXY(o, [q[0] * s, q[1] * s]);
      const t = q[0] * u[0] + q[1] * u[1];
      const base = [u[0] * t, u[1] * t];
      return fromXY(o, [base[0] + (q[0] - base[0]) * s, base[1] + (q[1] - base[1]) * s]);
    });
    const all = [...pts.map((p) => ({ p, free: true })), ...fixed.map((p) => ({ p, free: false }))];
    // in order around the start (round trip) or along the line (A -> B)
    const key = end ? (x) => along(x.p) : (x) => { const q = toXY(o, x.p); return Math.atan2(q[1], q[0]); };
    all.sort((a, b) => key(a) - key(b));
    return [start, ...all.map((x) => x.p), e];
  };
  let lo = 0, hi = 1;
  while (pathLength(build(hi)) < L && hi < 64) hi *= 2;
  if (pathLength(build(hi)) < L || pathLength(build(lo)) > L * 1.02) return null;
  for (let k = 0; k < 28; k++) {
    const mid = (lo + hi) / 2;
    if (pathLength(build(mid)) < L) lo = mid; else hi = mid;
  }
  return build((lo + hi) / 2);
}

// Search shapes whose climbing on the height map is the wish. opts: {start, end, length,
// ascent, via: [[lon, lat]], detour, tries, keep, seed}. Returns {region, tried, shapes:
// [{pts, up, err}] (a sample for drawing, best last), seeds: [[via points]] (diverse, best
// first, the start / destination left out), range: [min, max] of the climbing seen}.
export function searchShapes(grid, opts) {
  const { start, end = null, length, ascent, via = [], detour = DETOUR, tries = 3000, keep = 24, seed = 1,
    corners = [3, 8], polish = 30 } = opts;
  const rand = rng(seed);
  const region = stringRegion(start, end, length, detour);
  const L = region.straight;
  const step = Math.max(20, Math.min(120, grid.cellSize(start[1]) * 1.5));
  const reach = end ? L / 2 : L / 2.4;
  const evaluate = (pts) => {
    const { up } = lineClimb(grid, pts, step);
    // sharp corners turn into out-and-back stubs on real ways: shapes without them first
    return { pts, up, err: Math.abs(up - ascent) / Math.max(ascent, 50) + SPIKE_COST * spikes(pts, !end) };
  };
  const randomShape = () => {
    const k = Math.max(1, corners[0] + Math.floor(rand() * (corners[1] - corners[0] + 1)) - via.length); // free points
    const free = [];
    if (!end) {
      const rot = rand() * 2 * Math.PI;
      for (let i = 0; i < Math.max(1, k); i++) {
        const t = rot + ((i + 0.3 + rand() * 0.4) * 2 * Math.PI) / (Math.max(1, k) + 1);
        const r = reach * (0.35 + rand() * 0.65);
        free.push(fromXY(start, [r * Math.cos(t), r * Math.sin(t)]));
      }
    } else {
      const B = toXY(start, end);
      for (let i = 0; i < Math.max(1, k); i++) {
        const t = (i + 0.5 + (rand() - 0.5) * 0.6) / Math.max(1, k);
        const side = (rand() < 0.5 ? -1 : 1) * reach * (0.2 + rand() * 0.8);
        const n = [-B[1], B[0]], nl = Math.hypot(n[0], n[1]) || 1;
        free.push(fromXY(start, [B[0] * t + (n[0] / nl) * side, B[1] * t + (n[1] / nl) * side]));
      }
    }
    return fitLength(start, end, free, via, L);
  };
  const isFixed = (p) => via.some((v) => v[0] === p[0] && v[1] === p[1]);
  const jitter = (pts, amount) => {
    const free = pts.slice(1, -1).filter((p) => !isFixed(p)).map((p) => {
      const q = toXY(start, p);
      return fromXY(start, [q[0] + (rand() - 0.5) * amount, q[1] + (rand() - 0.5) * amount]);
    });
    return fitLength(start, end, free, via, L);
  };

  const all = [];
  let lo = Infinity, hi = -Infinity;
  for (let i = 0; i < tries; i++) {
    const pts = randomShape();
    if (!pts) continue;
    const s = evaluate(pts);
    lo = Math.min(lo, s.up); hi = Math.max(hi, s.up);
    all.push(s);
  }
  // refine the best: small moves of the free points, kept when they come closer to the wish
  all.sort((a, b) => a.err - b.err);
  const top = all.slice(0, Math.max(keep * 8, 120));
  for (let round = 0; round < 3; round++) {
    const amount = reach * (0.25 - round * 0.07);
    for (let i = 0; i < top.length; i++) {
      const pts = jitter(top[i].pts, amount);
      if (!pts) continue;
      const s = evaluate(pts);
      lo = Math.min(lo, s.up); hi = Math.max(hi, s.up);
      if (s.err < top[i].err) top[i] = s;
    }
  }
  top.sort((a, b) => a.err - b.err);
  // polish: one corner at a time, a few directions, keep the best move - lets a shape wrap
  // around a hill (random moves of all corners at once rarely do)
  const moveCorner = (pts, j, dx, dy) => {
    const free = pts.slice(1, -1).filter((p) => !isFixed(p));
    const q = toXY(start, free[j]);
    free[j] = fromXY(start, [q[0] + dx, q[1] + dy]);
    return fitLength(start, end, free, via, L);
  };
  for (let i = 0; i < Math.min(polish, top.length); i++) {
    for (let pass = 0; pass < 3; pass++) {
      const stepM = reach * (0.14 - pass * 0.04);
      const nFree = top[i].pts.length - 2 - via.length;
      for (let j = 0; j < nFree; j++) {
        let best = top[i];
        for (let d = 0; d < 6; d++) {
          const a = (d * Math.PI) / 3 + rand() * 0.5;
          const pts = moveCorner(top[i].pts, j, stepM * Math.cos(a), stepM * Math.sin(a));
          if (!pts) continue;
          const s = evaluate(pts);
          lo = Math.min(lo, s.up); hi = Math.max(hi, s.up);
          if (s.err < best.err) best = s;
        }
        top[i] = best;
      }
    }
  }
  top.sort((a, b) => a.err - b.err);
  // diverse: a shape counts only if its points are not all close to an already kept one
  const kept = [];
  const near = (a, b) => {
    let sum = 0;
    for (const p of a.pts) sum += Math.min(...b.pts.map((q) => dist(p, q)));
    return sum / a.pts.length < reach * 0.1;
  };
  for (const s of top) {
    if (kept.length >= keep) break;
    if (!kept.some((k) => near(s, k))) kept.push(s);
  }
  // a sample of everything tried, for drawing (worst first, so the good ones end on top)
  const sample = [];
  const every = Math.max(1, Math.floor(all.length / 80));
  for (let i = all.length - 1; i >= 0; i -= every) sample.push(all[i]);
  return {
    region, tried: all.length, range: [Math.round(lo), Math.round(hi)],
    shapes: sample, best: kept,
    seeds: kept.map((s) => s.pts.slice(1, -1)),
  };
}
