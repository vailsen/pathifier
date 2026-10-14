// Run by tests/test_stats.py: explorer tiles (grid traversal, max square, max cluster).
import assert from "node:assert/strict";
import {
  tileKey, tileX, tileY, tileXY, tileBounds, lineTiles, maxSquare, maxCluster,
} from "../../app/static/js/pathifier_explore.js";

// Munich, Marienplatz: tile 8718/5685 at z14
const [fx, fy] = tileXY(11.5755, 48.1374);
assert.equal(Math.floor(fx), 8718);
assert.equal(Math.floor(fy), 5685);
const [w, s, e, n] = tileBounds(8718, 5685);
assert.ok(w < 11.5755 && e > 11.5755 && s < 48.1374 && n > 48.1374);
assert.equal(tileX(tileKey(8718, 5685)), 8718);
assert.equal(tileY(tileKey(8718, 5685)), 5685);

// a straight line across 5 tiles with only two vertices: all 5 tiles, not just the ends
const [lw] = tileBounds(8718, 5685), [, , le] = tileBounds(8722, 5685);
const mid = (s + n) / 2;
const row = lineTiles([[lw + 0.001, mid], [le - 0.001, mid]]);
assert.deepEqual([...row].map(tileX).sort(), [8718, 8719, 8720, 8721, 8722]);
// a diagonal visits a connected chain (no gaps: each step changes x or y by one)
const diag = [...lineTiles([[lw + 0.001, n - 0.001], [le - 0.001, s - 0.05]])];
assert.ok(diag.length >= 5);

// grid helpers for squares and clusters
const grid = (cells) => new Set(cells.map(([x, y]) => tileKey(x, y)));
const block = (x0, y0, size) => {
  const out = [];
  for (let x = x0; x < x0 + size; x++) for (let y = y0; y < y0 + size; y++) out.push([x, y]);
  return out;
};
assert.equal(maxSquare(new Set()), null);
assert.deepEqual(maxSquare(grid([[5, 5]])), { size: 1, x: 5, y: 5 });
// a 3x3 block plus a 4x4 block elsewhere and some stray tiles
const tiles = grid([...block(10, 10, 3), ...block(30, 40, 4), [50, 50], [51, 50]]);
assert.deepEqual(maxSquare(tiles), { size: 4, x: 30, y: 40 });
// cluster: the inner tiles of the blocks (3x3 -> 1, 4x4 -> 4 connected)
const cluster = maxCluster(tiles);
assert.equal(cluster.size, 4);
assert.ok(cluster.has(tileKey(31, 41)) && cluster.has(tileKey(32, 42)));
assert.equal(maxCluster(grid([[1, 1], [2, 1]])).size, 0);
console.log("ok");
