// Run by tests/test_routing_generator.py: height-map search (pathifier_hills.js).
import assert from "node:assert/strict";
import {
  HeightGrid, decodeTerrarium, dist, lineClimb, pathLength, pickZoom, searchShapes, spikes, stringRegion, tilesFor,
} from "../../app/static/js/pathifier_hills.js";

assert.equal(decodeTerrarium(128, 0, 0), 0);
assert.equal(decodeTerrarium(129, 44, 0), 300);

const START = [11.4, 47.26];
// flat 200 m with two hills (one big north-east, one small south-west)
const hills = [[11.43, 47.28, 150], [11.37, 47.245, 60]];
const ele = (lon, lat) => 200 + hills.reduce((e, [x, y, h]) => e + h * Math.exp(-(((lon - x) * 0.68) ** 2 + (lat - y) ** 2) / 0.006 ** 2), 0);
const region = stringRegion(START, null, 20000);
const z = pickZoom(region.bbox, 15, 16);
const t = tilesFor(region.bbox, z);
assert.ok(t.tiles.length <= 16);
const grid = new HeightGrid(z, t.x0, t.y0, 256, t.nx, t.ny).fill(ele);
assert.ok(Math.abs(grid.at(11.43, 47.28) - 350) < 3); // the top of the big hill
assert.ok(Math.abs(grid.at(...START) - 200) < 3);

// climbing along a line: up and over the big hill and back down = its height
const over = lineClimb(grid, [[11.40, 47.28], [11.46, 47.28]], 30);
assert.ok(Math.abs(over.up - 150) < 8 && Math.abs(over.down - 150) < 8);

// the string: a round trip reaches length / detour / 2 around the start
assert.ok(Math.abs(dist(START, region.ring[0]) - (0.6 * 20000) / 1.3 / 2) < 50);

// spikes: an out-and-back corner counts, a square does not
assert.equal(spikes([START, [11.45, 47.26], [11.4005, 47.2601], START], true), 2);
assert.equal(spikes([START, [11.42, 47.26], [11.42, 47.274], [11.4, 47.274], START], true), 0);

// the search: shapes as long as the string, climbing near the wish, diverse
for (const want of [80, 250]) {
  const res = searchShapes(grid, { start: START, length: 20000, ascent: want, seed: 3, tries: 1500 });
  assert.ok(res.seeds.length >= 5, `seeds for ${want}`);
  for (const s of res.best) {
    assert.ok(Math.abs(pathLength(s.pts) - 20000 / 1.3) < 100, "the string's length");
    assert.deepEqual(s.pts[0], START);
    assert.deepEqual(s.pts.at(-1), START);
  }
  const best = res.best[0].up;
  assert.ok(Math.abs(best - want) < want * 0.2, `wish ${want}, best ${best}`);
  assert.ok(res.range[0] <= res.range[1]);
}
// A -> B and a fixed direction point stay in every shape
const end = [11.46, 47.28];
const res = searchShapes(grid, { start: START, end, length: 15000, ascent: 150, via: [[11.42, 47.25]], seed: 2, tries: 800 });
for (const s of res.best) {
  assert.deepEqual(s.pts.at(-1), end);
  assert.ok(s.pts.some((p) => p[0] === 11.42 && p[1] === 47.25));
}
console.log("hills ok");

// places to stop: the same rule as app/routing/stops.py (shared vectors)
{
  const { stopsAlong: along, countStops: count } = await import("../../app/static/js/pathifier_hills.js");
  const { readFileSync } = await import("node:fs");
  const v = JSON.parse(readFileSync(new URL("../fixtures/stops_rule.json", import.meta.url)));
  assert.deepEqual(along(v.route, v.stops).map(([d, i]) => [v.names[i], Math.round(d)]), v.along);
  for (const [want, n] of Object.entries(v.counts)) assert.equal(count(v.route, v.stops, Number(want)), n, `want ${want}`);
}
// the search builds shapes around places to stop - also without a height map
{
  const { searchShapes: search, countStops: count } = await import("../../app/static/js/pathifier_hills.js");
  const inns = [[11.43, 47.27], [11.36, 47.24], [11.41, 47.30], [11.45, 47.235], [11.38, 47.285], [11.39, 47.255]];
  for (const want of [1, 3]) {
    const res = search(null, { start: [11.4, 47.26], length: 20000, stops: inns, wantStops: want, seed: 5, tries: 800 });
    assert.ok(res.best.length >= 3);
    assert.equal(res.best[0].stops >= want, true, `best shape has ${res.best[0].stops} of ${want} stops`);
    assert.equal(count(res.best[0].pts, inns, want), res.best[0].stops);
    for (const p of res.best[0].pins) assert.ok(res.best[0].pts.includes(p), "pins are corners");
    assert.ok(res.pins.length >= 1);
  }
}
console.log("stops ok");

// a wished direction: the shapes lie that way; all shapes stay inside the reach
{
  const { searchShapes: search, stringRegion: sr } = await import("../../app/static/js/pathifier_hills.js");
  const start = [11.4, 47.26];
  for (const [dir, check] of [[180, (c) => c[1] < start[1]], [0, (c) => c[1] > start[1]], [90, (c) => c[0] > start[0]]]) {
    const res = search(null, { start, length: 30000, direction: dir, seed: 2, tries: 800 });
    const cen = (pts) => [pts.reduce((s, p) => s + p[0], 0) / pts.length, pts.reduce((s, p) => s + p[1], 0) / pts.length];
    const good = res.best.slice(0, 8).filter((sh) => check(cen(sh.pts))).length;
    assert.ok(good >= 7, `direction ${dir}: ${good}/8 of the best lie that way`);
  }
  const res = search(null, { start, length: 30000, seed: 4, tries: 600 });
  const region = sr(start, null, 30000);
  for (const sh of res.best) assert.ok(sh.pts.every(region.inside));
}
console.log("direction ok");

// drawing: shapes keep the rough form they started as; resample spreads points evenly
{
  const { searchShapes: search, resample: rs, pathLength: pl } = await import("../../app/static/js/pathifier_hills.js");
  const res = search(null, { start: [11.4, 47.26], length: 20000, seed: 3, tries: 600, direction: 90 });
  assert.ok(res.best.some((sh) => sh.from && sh.from !== sh.pts), "polished shapes know their origin");
  assert.ok(res.shapes.length > 150, "a dense sample to draw");
  const line = [[11.4, 47.26], [11.41, 47.26], [11.41, 47.27]];
  const r = rs(line, 21);
  assert.equal(r.length, 21);
  assert.deepEqual(r[0], line[0]);
  assert.ok(Math.abs(r[20][0] - 11.41) < 1e-9 && Math.abs(r[20][1] - 47.27) < 1e-9);
  assert.ok(Math.abs(pl(r) - pl(line)) < pl(line) * 0.05); // corners cut a little
}
console.log("drawing ok");

// direction points far out: the reach covers them, the length has a minimum, shapes pass them
{
  const h = await import("../../app/static/js/pathifier_hills.js");
  const start = [11.4, 47.26];
  const via = [[11.52, 47.30], [11.50, 47.20]]; // ~10 km out
  const min = h.minLength(start, null, via);
  const straight = h.pathLength([start, ...h.orderVia(start, null, via), start]);
  assert.ok(Math.abs(min - straight * h.DETOUR) < 1);
  const region = h.stringRegion(start, null, min * 1.4, h.DETOUR, 72, h.SPREAD, via);
  for (const v of via) assert.ok(region.inside(v), "the direction points lie in the reach");
  assert.ok(region.arcs.length >= 1 && region.bbox[2] > 11.52);
  const plain = h.stringRegion(start, null, min * 1.4);
  assert.ok(!plain.inside(via[0]) || plain.bbox[2] < region.bbox[2], "without them it was smaller");
  const res = h.searchShapes(null, { start, length: min * 1.4, via, seed: 2, tries: 500 });
  assert.ok(res.best.length > 0, "shapes through far direction points");
  for (const sh of res.best) for (const v of via) assert.ok(sh.pts.some((p) => p[0] === v[0] && p[1] === v[1]));
  // too short for them: nothing
  assert.equal(h.searchShapes(null, { start, length: min * 0.7, via, seed: 2, tries: 200 }).best.length, 0);
}
console.log("via ok");

// three direction points far out and a length just above the minimum: still plenty of shapes
// (free corners bend out from the leg they sit on; before they piled up at the start -> 0 shapes)
{
  const h = await import("../../app/static/js/pathifier_hills.js");
  const start = [8.45, 49.03];
  const via = [[8.78, 49.08], [8.62, 48.93], [8.83, 48.95]];
  const min = h.minLength(start, null, via);
  for (const f of [1.05, 1.3]) {
    const res = h.searchShapes(null, { start, length: min * f, via, seed: 1, tries: 600 });
    assert.ok(res.tried > 300, `length ×${f}: ${res.tried} shapes tried`);
    assert.ok(res.best.length >= 10, `length ×${f}: ${res.best.length} diverse shapes`);
    const L = (min * f) / h.DETOUR;
    for (const sh of res.best) assert.ok(Math.abs(h.pathLength(sh.pts) - L) < L * 0.03);
  }
}
console.log("three points ok");
