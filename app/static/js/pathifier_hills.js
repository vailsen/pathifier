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
export const SAMPLE = 400; // shapes handed out for drawing
export const SPREAD = 0.6; // share of the string's full reach that shapes really use (stringRegion)
export const DIR_COST = 0.6; // a shape's centre 180° off the wished direction, in the search's error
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
// Direction points in the order a shape passes them: around the start (round trip) or along
// the line start -> destination (the same order as fitLength)
export function orderVia(start, end, via) {
  if (!via.length) return [];
  const o = start;
  if (end) {
    const B = toXY(o, end), bl = Math.hypot(B[0], B[1]) || 1;
    const along = (p) => { const q = toXY(o, p); return (q[0] * B[0] + q[1] * B[1]) / bl; };
    return [...via].sort((a, b) => along(a) - along(b));
  }
  const ang = (p) => { const q = toXY(o, p); return Math.atan2(q[1], q[0]); };
  return [...via].sort((a, b) => ang(a) - ang(b));
}

// The shortest tour through start, direction points and destination (straight lines times the
// detour of real ways): the length slider does not go below it
export function minLength(start, end, via = [], detour = DETOUR) {
  const pts = [start, ...orderVia(start, end, via), end || start];
  return pathLength(pts) * detour;
}

// The area a "string" of the given length can reach while passing start, the direction points
// and the destination: per leg A -> B an ellipse with foci A, B (the leg may bend out by the
// slack the string has left); the outline of their union is drawn. Real shapes stay within
// `spread` of the full reach (measured: no loop of 3-8 corners got further than ~0.57).
export function stringRegion(start, end, length, detour = DETOUR, n = 72, spread = SPREAD, via = []) {
  const L = length / detour;
  const pts = [start, ...orderVia(start, end, via), end || start];
  const legs = [];
  for (let i = 1; i < pts.length; i++) legs.push([pts[i - 1], pts[i]]);
  const slack = Math.max(0, L - pathLength(pts));
  // with direction points the spare length often goes into one leg (the rest run straight
  // between the points): the whole of it, not only `spread` (else nearly every shape is out)
  const share = via.length ? 1 : spread;
  const ellipses = legs.map(([A, B]) => {
    const v = toXY(A, B), f = Math.hypot(v[0], v[1]) / 2;
    const a = f + (share * slack) / 2;
    return { A, B, f, a, b: Math.sqrt(Math.max(0, a * a - f * f)), ang: Math.atan2(v[1], v[0]), c: [v[0] / 2, v[1] / 2] };
  }).filter((el) => el.a > 1); // a leg without slack (and no length) reaches nothing
  const insideOf = (el, p) => dist(el.A, p) + dist(p, el.B) <= 2 * el.a + 1;
  const inside = (p) => ellipses.some((el) => insideOf(el, p));
  // outline: each ellipse's points not inside another one, as arcs
  const arcs = [];
  for (const [k, el] of ellipses.entries()) {
    let arc = [];
    for (let j = 0; j <= n; j++) {
      const t = (2 * Math.PI * j) / n;
      const x = el.a * Math.cos(t), y = el.b * Math.sin(t);
      const p = fromXY(el.A, [el.c[0] + x * Math.cos(el.ang) - y * Math.sin(el.ang), el.c[1] + x * Math.sin(el.ang) + y * Math.cos(el.ang)]);
      const covered = ellipses.some((o, m) => m !== k && dist(o.A, p) + dist(p, o.B) < 2 * o.a - 1);
      if (covered) { if (arc.length > 1) arcs.push(arc); arc = []; } else arc.push(p);
    }
    if (arc.length > 1) arcs.push(arc);
  }
  const all = arcs.flat();
  if (!all.length) all.push(start);
  const xs = all.map((p) => p[0]), ys = all.map((p) => p[1]);
  return { ring: arcs[0] || [start], arcs, bbox: [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)], straight: L, inside };
}

// small seeded generator (reproducible searches, tests)
export function rng(seed = 1) {
  let s = seed >>> 0 || 1;
  return () => { s ^= s << 13; s >>>= 0; s ^= s >>> 17; s ^= s << 5; s >>>= 0; return s / 4294967296; };
}

// A shape through `free` points so the whole polyline has the straight length L. The fixed
// points (direction points, places to stop) never move; with start and destination they make
// the base line start -> fixed (in order around the start / along the line) -> destination.
// Each free point sits on one leg of it and bends out from its foot there: scaled by s, s = 0
// is the base line itself (round trip without fixed points: about the start, as a loop).
// Returns null if impossible.
function fitLength(start, end, free, fixed, L) {
  const e = end || start;
  const o = start;
  const B = toXY(o, e), bl = Math.hypot(B[0], B[1]);
  const key = end
    ? (p) => { const q = toXY(o, p); return bl ? (q[0] * B[0] + q[1] * B[1]) / bl : 0; }
    : (p) => { const q = toXY(o, p); return Math.atan2(q[1], q[0]); };
  const fx = [...fixed].sort((a, b) => key(a) - key(b));
  const corners = [start, ...fx, e];
  const placed = free.map((p) => {
    const k = key(p);
    let leg = 0;
    while (leg < fx.length && key(fx[leg]) < k) leg++;
    const A = toXY(o, corners[leg]), C = toXY(o, corners[leg + 1]), q = toXY(o, p);
    const d = [C[0] - A[0], C[1] - A[1]], l2 = d[0] * d[0] + d[1] * d[1];
    const t = l2 > 1e-6 ? Math.max(0, Math.min(1, ((q[0] - A[0]) * d[0] + (q[1] - A[1]) * d[1]) / l2)) : 0;
    const foot = [A[0] + d[0] * t, A[1] + d[1] * t];
    // on a loop's degenerate leg (start -> start) the order follows the angle, else along the leg
    return { leg, t: l2 > 1e-6 ? t : k, foot, q };
  });
  placed.sort((a, b) => a.leg - b.leg || a.t - b.t);
  const build = (s) => {
    const out = [start];
    let i = 0;
    for (let leg = 0; leg <= fx.length; leg++) {
      for (; i < placed.length && placed[i].leg === leg; i++) {
        const { foot, q } = placed[i];
        out.push(fromXY(o, [foot[0] + (q[0] - foot[0]) * s, foot[1] + (q[1] - foot[1]) * s]));
      }
      if (leg < fx.length) out.push(fx[leg]);
    }
    out.push(e);
    return out;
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
  const { start, end = null, length, ascent = 0, via = [], detour = DETOUR, tries = 3000, keep = 24, seed = 1,
    corners = [3, 8], polish = 30, stops = [], wantStops = 0, direction = null } = opts;
  const rand = rng(seed);
  const region = stringRegion(start, end, length, detour, 72, SPREAD, via);
  const L = region.straight;
  const step = grid ? Math.max(20, Math.min(120, grid.cellSize(start[1]) * 1.5)) : 100;
  const reach = end ? L / 2 : L / 2.4;
  // how far shapes can bend out: with direction points only the spare length is free
  const spare = L - pathLength([start, ...orderVia(start, end, via), end || start]);
  const room = via.length ? Math.max(300, Math.min(reach, spare / 2)) : reach;
  // places to stop that the string reaches (not right at the start)
  const firstM = Math.max(START_MIN_M, START_SHARE * length);
  const reachable = wantStops > 0 ? stops.filter((p) => region.inside(p)
    && dist(start, p) >= Math.min(firstM, L / 4)) : [];
  // a wished direction (round trips): the shape's centre lies that way from the start
  const dirXY = direction == null || end ? null : [Math.sin(direction * RAD), Math.cos(direction * RAD)];
  const dirErr = (pts) => {
    if (!dirXY) return 0;
    let x = 0, y = 0;
    for (const p of pts) { const q = toXY(start, p); x += q[0]; y += q[1]; }
    const n = Math.hypot(x, y);
    if (n < 1e-6) return DIR_COST;
    const cos = (x * dirXY[0] + y * dirXY[1]) / n;
    return (DIR_COST * Math.acos(Math.max(-1, Math.min(1, cos)))) / Math.PI;
  };
  const fixedOf = (pins) => [...via, ...pins];
  const evaluate = (pts, pins) => {
    const up = grid ? lineClimb(grid, pts, step).up : 0;
    let err = ascent > 0 ? Math.abs(up - ascent) / Math.max(ascent, 50) : 0;
    // sharp corners turn into out-and-back stubs on real ways: shapes without them first
    err += SPIKE_COST * spikes(pts, !end) + dirErr(pts);
    let n = 0;
    if (wantStops > 0) {
      n = countStops(pts, stops, wantStops);
      err += STOP_COST * Math.max(0, wantStops - n);
    }
    return { pts, pins, up, err, stops: n };
  };
  const pickStops = (k, not = []) => {
    const out = [];
    const pool = reachable.filter((p) => !not.includes(p));
    while (out.length < k && pool.length) out.push(pool.splice(Math.floor(rand() * pool.length), 1)[0]);
    return out;
  };
  const randomShape = () => {
    let pins = [];
    if (reachable.length) {
      const k = rand() < 0.6 ? wantStops : Math.floor(rand() * (wantStops + 1));
      pins = pickStops(Math.min(k, 5));
    }
    const k = Math.max(1, corners[0] + Math.floor(rand() * (corners[1] - corners[0] + 1)) - via.length - pins.length);
    const free = [];
    if (!end) {
      const rot = rand() * 2 * Math.PI;
      // direction points far out: the corners gather around them and the start
      const mid = via.length ? via.reduce((m, v) => { const q = toXY(start, v); return [m[0] + q[0] / (via.length + 1), m[1] + q[1] / (via.length + 1)]; }, [0, 0]) : [0, 0];
      // with a direction the cloud of corners moves that way (the loop lies on that side)
      const off = dirXY ? reach * (0.4 + rand() * 0.3) : 0;
      for (let i = 0; i < k; i++) {
        const t = rot + ((i + 0.3 + rand() * 0.4) * 2 * Math.PI) / (k + 1);
        const r = reach * (0.35 + rand() * 0.65) * (dirXY ? 0.7 : 1);
        free.push(fromXY(start, [mid[0] + r * Math.cos(t) + (dirXY ? dirXY[0] * off : 0), mid[1] + r * Math.sin(t) + (dirXY ? dirXY[1] * off : 0)]));
      }
    } else {
      const B = toXY(start, end);
      for (let i = 0; i < k; i++) {
        const t = (i + 0.5 + (rand() - 0.5) * 0.6) / k;
        const side = (rand() < 0.5 ? -1 : 1) * reach * (0.2 + rand() * 0.8);
        const n = [-B[1], B[0]], nl = Math.hypot(n[0], n[1]) || 1;
        free.push(fromXY(start, [B[0] * t + (n[0] / nl) * side, B[1] * t + (n[1] / nl) * side]));
      }
    }
    const pts = fitLength(start, end, free, fixedOf(pins), L);
    return pts && pts.every(region.inside) ? evaluate(pts, pins) : null;
  };
  const freeOf = (sh) => {
    const fixed = fixedOf(sh.pins);
    return sh.pts.slice(1, -1).filter((p) => !fixed.some((v) => v[0] === p[0] && v[1] === p[1]));
  };
  const reshape = (free, pins) => {
    const pts = fitLength(start, end, free, fixedOf(pins), L);
    return pts && pts.every(region.inside) ? evaluate(pts, pins) : null;
  };
  const jitter = (sh, amount) => reshape(freeOf(sh).map((p) => {
    const q = toXY(start, p);
    return fromXY(start, [q[0] + (rand() - 0.5) * amount, q[1] + (rand() - 0.5) * amount]);
  }), sh.pins);

  const all = [];
  let lo = Infinity, hi = -Infinity;
  const seen = (sh) => { lo = Math.min(lo, sh.up); hi = Math.max(hi, sh.up); return sh; };
  for (let i = 0; i < tries; i++) {
    const sh = randomShape();
    if (sh) all.push(seen(sh));
  }
  // refine the best: small moves of the free points, kept when they come closer to the wish
  all.sort((a, b) => a.err - b.err);
  const top = all.slice(0, Math.max(keep * 8, 120));
  for (let round = 0; round < 3; round++) {
    const amount = room * (0.25 - round * 0.07);
    for (let i = 0; i < top.length; i++) {
      const sh = jitter(top[i], amount);
      if (sh && seen(sh).err < top[i].err) { sh.from = top[i].from || top[i].pts; top[i] = sh; }
    }
  }
  top.sort((a, b) => a.err - b.err);
  // polish: one corner at a time, a few directions, keep the best move - lets a shape wrap
  // around a hill (random moves of all corners at once rarely do); places to stop: add one
  // or swap one for another
  for (let i = 0; i < Math.min(polish, top.length); i++) {
    const origin = top[i].from || top[i].pts; // for drawing: the rough shape it started as
    for (let pass = 0; pass < 3; pass++) {
      const stepM = room * (0.14 - pass * 0.04);
      const nFree = freeOf(top[i]).length;
      for (let j = 0; j < nFree; j++) {
        let best = top[i];
        for (let d = 0; d < 6; d++) {
          const a = (d * Math.PI) / 3 + rand() * 0.5;
          const free = freeOf(top[i]);
          const q = toXY(start, free[j]);
          free[j] = fromXY(start, [q[0] + stepM * Math.cos(a), q[1] + stepM * Math.sin(a)]);
          const sh = reshape(free, top[i].pins);
          if (sh && seen(sh).err < best.err) best = sh;
        }
        top[i] = best;
      }
      if (reachable.length && top[i].stops < wantStops) {
        let best = top[i];
        for (let t = 0; t < 6; t++) {
          const pins = top[i].pins.slice();
          if (pins.length < wantStops && (t % 2 === 0 || !pins.length)) pins.push(...pickStops(1, pins));
          else if (pins.length) pins.splice(Math.floor(rand() * pins.length), 1, ...pickStops(1, pins));
          const free = freeOf(top[i]);
          if (free.length > 1 && pins.length > top[i].pins.length) free.splice(Math.floor(rand() * free.length), 1);
          const sh = reshape(free, pins);
          if (sh && seen(sh).err < best.err) best = sh;
        }
        top[i] = best;
      }
    }
    if (top[i].pts !== origin) top[i].from = origin;
  }
  top.sort((a, b) => a.err - b.err);
  // diverse: a shape counts only if its points are not all close to an already kept one
  const kept = [];
  const near = (a, b) => {
    let sum = 0;
    for (const p of a.pts) sum += Math.min(...b.pts.map((q) => dist(p, q)));
    return sum / a.pts.length < room * 0.1;
  };
  for (const sh of top) {
    if (kept.length >= keep) break;
    if (!kept.some((k) => near(sh, k))) kept.push(sh);
  }
  // a sample of everything tried, for drawing (worst first, so the good ones end on top)
  const sample = [];
  const every = Math.max(1, Math.floor(all.length / SAMPLE));
  for (let i = all.length - 1; i >= 0; i -= every) sample.push(all[i]);
  const pins = [];
  for (const sh of kept) for (const p of sh.pins) if (!pins.includes(p)) pins.push(p);
  return {
    region, tried: all.length, range: all.length ? [Math.round(lo), Math.round(hi)] : [0, 0],
    shapes: sample, best: kept,
    seeds: kept.map((sh) => sh.pts.slice(1, -1)),
    pins, // the places to stop the seeds were built around: the server never moves or cuts them
  };
}

// ---------------------------------------------------------------- places to stop (Einkehr)
// The same rule as app/routing/stops.py (shared vectors: tests/fixtures/stops_rule.json): a place
// counts within NEAR_M of the route, not right after the start, and as a break only GAP after the
// previous one (three inns in one village are one break). Close to the end is fine.
export const NEAR_M = 150;
export const START_MIN_M = 2000;
export const START_SHARE = 0.1;
export const GAP_MIN_M = 1500;
export const STOP_COST = 0.35; // a missing stop, in the search's error

const absXY = (p, k) => [p[0] * RAD * R * k, p[1] * RAD * R];

// [[metres along, index into stops]] of the places within `near` of the route, in order
export function stopsAlong(coords, stops, near = NEAR_M) {
  if (coords.length < 2 || !stops.length) return [];
  const k = Math.cos(coords[0][1] * RAD);
  const p = coords.map((c) => absXY(c, k));
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const [x, y] of p) { x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y); }
  const cum = [0];
  for (let i = 1; i < p.length; i++) cum.push(cum[i - 1] + Math.hypot(p[i][0] - p[i - 1][0], p[i][1] - p[i - 1][1]));
  const out = [];
  stops.forEach((s, idx) => {
    const q = absXY(s, k);
    if (q[0] < x0 - near || q[0] > x1 + near || q[1] < y0 - near || q[1] > y1 + near) return;
    let best = Infinity, at = 0;
    for (let i = 1; i < p.length; i++) {
      const ax = p[i - 1][0], ay = p[i - 1][1], dx = p[i][0] - ax, dy = p[i][1] - ay;
      const l2 = dx * dx + dy * dy;
      const t = l2 > 1e-9 ? Math.max(0, Math.min(1, ((q[0] - ax) * dx + (q[1] - ay) * dy) / l2)) : 0;
      const d = Math.hypot(ax + dx * t - q[0], ay + dy * t - q[1]);
      if (d < best) { best = d; at = cum[i - 1] + t * Math.sqrt(l2); }
    }
    if (best <= near) out.push([at, idx]);
  });
  return out.sort((a, b) => a[0] - b[0]);
}

// the stops counted as breaks: [[metres along, index]]
export function breaksAlong(coords, stops, want) {
  if (want <= 0 || coords.length < 2) return [];
  const k = Math.cos(coords[0][1] * RAD);
  let total = 0;
  for (let i = 1; i < coords.length; i++) {
    const a = absXY(coords[i - 1], k), b = absXY(coords[i], k);
    total += Math.hypot(b[0] - a[0], b[1] - a[1]);
  }
  const first = Math.max(START_MIN_M, START_SHARE * total), gap = Math.max(GAP_MIN_M, (0.5 * total) / (want + 1));
  const out = [];
  let last = -Infinity;
  for (const [d, i] of stopsAlong(coords, stops)) {
    if (d >= first && d - last >= gap) { out.push([d, i]); last = d; }
  }
  return out;
}

export function countStops(coords, stops, want) { return breaksAlong(coords, stops, want).length; }

// n points evenly along a polyline (for morphing one shape into another when drawing)
export function resample(pts, n) {
  const cum = [0];
  for (let i = 1; i < pts.length; i++) cum.push(cum[i - 1] + dist(pts[i - 1], pts[i]));
  const total = cum[cum.length - 1];
  if (!(total > 0)) return Array.from({ length: n }, () => pts[0]);
  const out = [];
  let j = 1;
  for (let k = 0; k < n; k++) {
    const d = (total * k) / (n - 1);
    while (j < pts.length - 1 && cum[j] < d) j++;
    const a = pts[j - 1], b = pts[j], t = (d - cum[j - 1]) / ((cum[j] - cum[j - 1]) || 1);
    out.push([a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t]);
  }
  return out;
}
