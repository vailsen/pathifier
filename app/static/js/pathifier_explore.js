// Explorer tiles: which zoom-14 map tiles (~1.6 km in central Europe) the tours touched, the
// largest square of visited tiles and the largest cluster (visited tiles whose four neighbours
// are visited, too - the usual "max cluster"). Pure functions, tested in tests/js/explore_test.mjs.

export const EXPLORE_ZOOM = 14;
const N = 2 ** EXPLORE_ZOOM;

export const tileKey = (x, y) => x * N + y;
export const tileX = (k) => Math.floor(k / N);
export const tileY = (k) => k % N;

// fractional tile coordinates (Web Mercator) of a point
export function tileXY(lon, lat) {
  const s = Math.sin((Math.max(-85.05, Math.min(85.05, lat)) * Math.PI) / 180);
  return [((lon + 180) / 360) * N, (0.5 - Math.log((1 + s) / (1 - s)) / (4 * Math.PI)) * N];
}

// [west, south, east, north] of a tile
export function tileBounds(x, y) {
  const lon = (tx) => (tx / N) * 360 - 180;
  const lat = (ty) => (Math.atan(Math.sinh(Math.PI * (1 - (2 * ty) / N))) * 180) / Math.PI;
  return [lon(x), lat(y + 1), lon(x + 1), lat(y)];
}

// every tile a line ([[lon, lat], ...]) passes through - also between distant vertices of a
// simplified track (grid traversal, not just the vertices)
export function lineTiles(coords, out = new Set()) {
  let prev = null;
  for (const [lon, lat] of coords) {
    const p = tileXY(lon, lat);
    if (!prev) {
      out.add(tileKey(Math.floor(p[0]), Math.floor(p[1])));
    } else {
      traverse(prev, p, out);
    }
    prev = p;
  }
  return out;
}

function traverse([x0, y0], [x1, y1], out) {
  let cx = Math.floor(x0), cy = Math.floor(y0);
  const ex = Math.floor(x1), ey = Math.floor(y1);
  const dx = x1 - x0, dy = y1 - y0;
  const sx = Math.sign(dx), sy = Math.sign(dy);
  const tdx = dx ? Math.abs(1 / dx) : Infinity, tdy = dy ? Math.abs(1 / dy) : Infinity;
  let tx = dx ? (sx > 0 ? cx + 1 - x0 : x0 - cx) * tdx : Infinity;
  let ty = dy ? (sy > 0 ? cy + 1 - y0 : y0 - cy) * tdy : Infinity;
  out.add(tileKey(cx, cy));
  for (let guard = Math.abs(ex - cx) + Math.abs(ey - cy); guard > 0 && (cx !== ex || cy !== ey); guard--) {
    if (tx < ty) { cx += sx; tx += tdx; } else { cy += sy; ty += tdy; }
    out.add(tileKey(cx, cy));
  }
}

// the largest square of visited tiles: {size, x, y} (top-left tile) or null
export function maxSquare(tiles) {
  const keys = [...tiles].sort((a, b) => tileY(a) - tileY(b) || tileX(a) - tileX(b));
  const dp = new Map();
  let best = null;
  for (const k of keys) {
    const x = tileX(k), y = tileY(k);
    const s = 1 + Math.min(dp.get(tileKey(x - 1, y)) || 0, dp.get(tileKey(x, y - 1)) || 0,
                           dp.get(tileKey(x - 1, y - 1)) || 0);
    dp.set(k, s);
    if (!best || s > best.size) best = { size: s, x: x - s + 1, y: y - s + 1 };
  }
  return best;
}

// the largest cluster: visited tiles with all four neighbours visited, connected edge to edge
export function maxCluster(tiles) {
  const inner = new Set();
  for (const k of tiles) {
    const x = tileX(k), y = tileY(k);
    if (tiles.has(tileKey(x - 1, y)) && tiles.has(tileKey(x + 1, y)) &&
        tiles.has(tileKey(x, y - 1)) && tiles.has(tileKey(x, y + 1))) inner.add(k);
  }
  let best = new Set();
  const seen = new Set();
  for (const start of inner) {
    if (seen.has(start)) continue;
    const comp = new Set([start]);
    const stack = [start];
    seen.add(start);
    while (stack.length) {
      const k = stack.pop();
      const x = tileX(k), y = tileY(k);
      for (const n of [tileKey(x - 1, y), tileKey(x + 1, y), tileKey(x, y - 1), tileKey(x, y + 1)]) {
        if (inner.has(n) && !seen.has(n)) {
          seen.add(n);
          comp.add(n);
          stack.push(n);
        }
      }
    }
    if (comp.size > best.size) best = comp;
  }
  return best;
}

// the next goal: of the four squares one size larger that contain the largest square, the one
// with the fewest unvisited tiles - {size, x, y, missing: [tile keys]} or null
export function nextSquare(tiles, square) {
  if (!square) return null;
  const size = square.size + 1;
  let best = null;
  for (const [x, y] of [[square.x - 1, square.y - 1], [square.x, square.y - 1], [square.x - 1, square.y], [square.x, square.y]]) {
    const missing = [];
    for (let i = x; i < x + size; i++) {
      for (let j = y; j < y + size; j++) if (!tiles.has(tileKey(i, j))) missing.push(tileKey(i, j));
    }
    if (!best || missing.length < best.missing.length) best = { size, x, y, missing };
  }
  return best;
}

// grid lines of the tiles in a view ([west, south, east, north]) as [[lon, lat], [lon, lat]]
// pairs; null when there would be more than `max` lines (zoomed out too far to be useful)
export function gridLines([w, s, e, n], max = 400) {
  const [x0, y0] = tileXY(w, n), [x1, y1] = tileXY(e, s);
  const xa = Math.floor(x0), xb = Math.ceil(x1), ya = Math.floor(y0), yb = Math.ceil(y1);
  if (xb - xa + yb - ya + 2 > max) return null;
  const [west] = tileBounds(xa, ya), [, , , north] = tileBounds(xa, ya);
  const [, south, east] = tileBounds(xb - 1, yb - 1);
  const lines = [];
  for (let x = xa; x <= xb; x++) {
    const lon = tileBounds(x, ya)[0];
    lines.push([[lon, south], [lon, north]]);
  }
  for (let y = ya; y <= yb; y++) {
    const lat = tileBounds(xa, y)[3];
    lines.push([[west, lat], [east, lat]]);
  }
  return lines;
}
