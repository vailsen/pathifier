// Geometry for the VR view: which terrain tiles to load, elevation from DEM tiles, and local
// coordinates in metres. Pure functions, tested in tests/js/vr_test.mjs.

export const TILE = 256;
const EARTH = 40075016.686; // circumference at the equator (m) - Web Mercator

// global pixel coordinates at zoom z (Web Mercator, 256 px tiles)
export function lonLatToPx(lon, lat, z) {
  const n = TILE * 2 ** z;
  const s = Math.sin((Math.max(-85.05, Math.min(85.05, lat)) * Math.PI) / 180);
  return [((lon + 180) / 360) * n, (0.5 - Math.log((1 + s) / (1 - s)) / (4 * Math.PI)) * n];
}

export function pxToLonLat(x, y, z) {
  const n = TILE * 2 ** z;
  const lon = (x / n) * 360 - 180;
  const lat = (Math.atan(Math.sinh(Math.PI * (1 - (2 * y) / n))) * 180) / Math.PI;
  return [lon, lat];
}

// bounding box of tracks ({lat: [], lon: []}, nulls allowed); null if there is no point
export function trackBounds(tracks) {
  let w = Infinity, s = Infinity, e = -Infinity, n = -Infinity;
  for (const t of tracks) {
    for (let i = 0; i < t.lat.length; i++) {
      const lat = t.lat[i], lon = t.lon[i];
      if (lat == null || lon == null) continue;
      if (lon < w) w = lon;
      if (lon > e) e = lon;
      if (lat < s) s = lat;
      if (lat > n) n = lat;
    }
  }
  return w === Infinity ? null : { west: w, south: s, east: e, north: n };
}

// the tile grid that covers the box (plus a margin) with at most ``maxTiles`` DEM tiles, as
// detailed as possible: {z, x0, y0, nx, ny}
export function pickGrid(b, maxZoom = 13, maxTiles = 36, minZoom = 2) {
  const latC = (b.south + b.north) / 2;
  const mPerDeg = 111320;
  // margin: 10 % on each side, at least ~400 m (a short loop still gets some landscape)
  const padLat = Math.max((b.north - b.south) * 0.1, 400 / mPerDeg);
  const padLon = Math.max((b.east - b.west) * 0.1, 400 / (mPerDeg * Math.cos((latC * Math.PI) / 180)));
  const box = { west: b.west - padLon, east: b.east + padLon, south: b.south - padLat, north: b.north + padLat };
  for (let z = maxZoom; z >= minZoom; z--) {
    const [x0p, y0p] = lonLatToPx(box.west, box.north, z);
    const [x1p, y1p] = lonLatToPx(box.east, box.south, z);
    const x0 = Math.floor(x0p / TILE), x1 = Math.floor(x1p / TILE);
    const y0 = Math.floor(y0p / TILE), y1 = Math.floor(y1p / TILE);
    const nx = x1 - x0 + 1, ny = y1 - y0 + 1;
    if (nx * ny <= maxTiles || z === minZoom) return { z, x0, y0, nx, ny };
  }
  return null;
}

// a sharper image than the terrain: up to 2 zoom levels more, within the texture size limit
export function imageZoom(grid, maxZoom = 19, maxPx = 4096) {
  let dz = 0;
  while (dz < 2 && grid.z + dz + 1 <= maxZoom
         && Math.max(grid.nx, grid.ny) * TILE * 2 ** (dz + 1) <= maxPx) dz++;
  return grid.z + dz;
}

// elevation in metres from the RGB(A) pixels of a DEM tile
export function decodeHeights(rgba, encoding = "terrarium") {
  const out = new Float32Array(rgba.length / 4);
  for (let i = 0, p = 0; p < out.length; i += 4, p++) {
    const r = rgba[i], g = rgba[i + 1], b = rgba[i + 2];
    out[p] = encoding === "mapbox" ? -10000 + (r * 65536 + g * 256 + b) * 0.1
      : r * 256 + g + b / 256 - 32768;
  }
  return out;
}

// the stitched elevation of the whole grid (missing tiles: 0 m), sampled bilinearly
export class HeightField {
  constructor(grid) {
    this.grid = grid;
    this.w = grid.nx * TILE;
    this.h = grid.ny * TILE;
    this.data = new Float32Array(this.w * this.h);
    this.ox = grid.x0 * TILE; // global pixel of the field's corner
    this.oy = grid.y0 * TILE;
  }

  // one decoded DEM tile (256 x 256) at grid column i, row j
  put(i, j, heights) {
    for (let y = 0; y < TILE; y++) {
      this.data.set(heights.subarray(y * TILE, (y + 1) * TILE), (j * TILE + y) * this.w + i * TILE);
    }
  }

  // elevation at global pixel coordinates (zoom grid.z)
  at(px, py) {
    const x = Math.min(this.w - 1, Math.max(0, px - this.ox - 0.5));
    const y = Math.min(this.h - 1, Math.max(0, py - this.oy - 0.5));
    const x0 = Math.floor(x), y0 = Math.floor(y);
    const x1 = Math.min(this.w - 1, x0 + 1), y1 = Math.min(this.h - 1, y0 + 1);
    const fx = x - x0, fy = y - y0, d = this.data, w = this.w;
    const top = d[y0 * w + x0] * (1 - fx) + d[y0 * w + x1] * fx;
    const bottom = d[y1 * w + x0] * (1 - fx) + d[y1 * w + x1] * fx;
    return top * (1 - fy) + bottom * fy;
  }

  range() {
    let lo = Infinity, hi = -Infinity;
    for (const v of this.data) {
      if (v < lo) lo = v;
      if (v > hi) hi = v;
    }
    return [lo, hi];
  }
}

// local metres around the grid's centre: x east, z south (three.js: -z is "forward" = north)
export function localFrame(grid) {
  const cx = (grid.x0 + grid.nx / 2) * TILE, cy = (grid.y0 + grid.ny / 2) * TILE;
  const [, latC] = pxToLonLat(cx, cy, grid.z);
  const mpp = (EARTH * Math.cos((latC * Math.PI) / 180)) / (TILE * 2 ** grid.z); // m per pixel
  return {
    mpp,
    width: grid.nx * TILE * mpp,
    depth: grid.ny * TILE * mpp,
    toLocal(px, py) {
      return [(px - cx) * mpp, (py - cy) * mpp];
    },
    toPx(x, z) {
      return [x / mpp + cx, z / mpp + cy];
    },
  };
}

// at most ``max`` indices of the points that have a position (first and last kept)
export function thinIndices(lat, lon, max) {
  const ok = [];
  for (let i = 0; i < lat.length; i++) if (lat[i] != null && lon[i] != null) ok.push(i);
  if (ok.length <= max) return ok;
  const out = [];
  const step = (ok.length - 1) / (max - 1);
  for (let k = 0; k < max; k++) out.push(ok[Math.round(k * step)]);
  return out;
}

// the vertical exaggeration steps (the table model looks flat at 1x)
export const EXAGGERATIONS = [1, 1.5, 2, 3];
