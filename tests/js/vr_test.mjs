// Run by tests/test_vr.py: terrain tiles, elevation and local coordinates of the VR view.
import assert from "node:assert/strict";
import {
  TILE, lonLatToPx, pxToLonLat, trackBounds, pickGrid, imageZoom, decodeHeights, HeightField,
  localFrame, thinIndices,
} from "../../app/static/js/pathifier_vrgeo.js";

const near = (a, b, eps = 1e-6) => assert.ok(Math.abs(a - b) < eps, `${a} != ${b}`);

// Web Mercator round trip; (0, 0) is the centre of the world
const [x, y] = lonLatToPx(11.5, 48.1, 12);
const [lon, lat] = pxToLonLat(x, y, 12);
near(lon, 11.5); near(lat, 48.1);
assert.deepEqual(lonLatToPx(0, 0, 0), [128, 128]);

// bounds skip points without a position
const tracks = [{ lat: [48.1, null, 48.2], lon: [11.5, 11.6, 11.7] }, { lat: [], lon: [] }];
assert.deepEqual(trackBounds(tracks), { west: 11.5, south: 48.1, east: 11.7, north: 48.2 });
assert.equal(trackBounds([{ lat: [null], lon: [null] }]), null);

// the most detailed zoom with at most 36 tiles; a tiny loop still gets a margin
const g = pickGrid({ west: 11.5, south: 48.1, east: 11.7, north: 48.2 }, 13, 36);
assert.ok(g.nx * g.ny <= 36);
const g2 = pickGrid({ west: 11.5, south: 48.1, east: 11.7, north: 48.2 }, 13, 4);
assert.ok(g2.z < g.z && g2.nx * g2.ny <= 4);
const tiny = pickGrid({ west: 11.5, south: 48.1, east: 11.5001, north: 48.1001 }, 13, 36);
assert.equal(tiny.z, 13);
// the grid covers the box
const [bx0, by0] = lonLatToPx(11.5, 48.2, g.z);
const [bx1, by1] = lonLatToPx(11.7, 48.1, g.z);
assert.ok(g.x0 * TILE <= bx0 && (g.x0 + g.nx) * TILE >= bx1 && g.y0 * TILE <= by0 && (g.y0 + g.ny) * TILE >= by1);

// imagery: up to two levels sharper, never beyond the texture limit or the source's max zoom
assert.equal(imageZoom({ z: 12, nx: 2, ny: 2 }, 19, 4096), 14);
assert.equal(imageZoom({ z: 12, nx: 6, ny: 6 }, 19, 4096), 13); // 6*256*2 = 3072
assert.equal(imageZoom({ z: 12, nx: 6, ny: 6 }, 12, 4096), 12);

// terrarium and mapbox encodings
const px = new Uint8ClampedArray([128, 0, 0, 255, 128, 100, 128, 255]);
assert.deepEqual([...decodeHeights(px)], [0, 100.5]);
near(decodeHeights(new Uint8ClampedArray([1, 134, 160, 255]), "mapbox")[0], 0);

// stitched field: bilinear between tiles, clamped at the edges
const grid = { z: 10, x0: 5, y0: 7, nx: 2, ny: 1 };
const hf = new HeightField(grid);
hf.put(0, 0, new Float32Array(TILE * TILE).fill(100));
hf.put(1, 0, new Float32Array(TILE * TILE).fill(200));
near(hf.at(5 * TILE + 10, 7 * TILE + 10), 100);
near(hf.at(6 * TILE + 10, 7 * TILE + 10), 200);
near(hf.at(6 * TILE, 7 * TILE + 10), 150); // the seam: half way
near(hf.at(0, 0), 100); // outside: clamped
assert.deepEqual(hf.range(), [100, 200]);

// local metres: the centre is 0, east is +x, south is +z; ~38 m per pixel at zoom 12, 48°N
const f = localFrame({ z: 12, x0: 2178, y0: 1420, nx: 2, ny: 2 });
const c = f.toLocal(2179 * TILE, 1421 * TILE);
near(c[0], 0); near(c[1], 0);
assert.ok(f.toLocal(2180 * TILE, 1421 * TILE)[0] > 0 && f.toLocal(2179 * TILE, 1422 * TILE)[1] > 0);
assert.ok(f.mpp > 20 && f.mpp < 30, String(f.mpp)); // 38.2 * cos(48°) ≈ 25.6
near(f.width, 2 * TILE * f.mpp);
const back = f.toPx(...f.toLocal(2179.3 * TILE, 1420.6 * TILE));
near(back[0], 2179.3 * TILE); near(back[1], 1420.6 * TILE);

// thinning keeps the ends and skips points without a position
assert.deepEqual(thinIndices([1, null, 3, 4, 5], [1, 1, 1, 1, 1], 10), [0, 2, 3, 4]);
const many = Array.from({ length: 1001 }, (_, i) => i);
const kept = thinIndices(many, many, 11);
assert.equal(kept.length, 11);
assert.equal(kept[0], 0);
assert.equal(kept[10], 1000);

console.log("ok");
