import assert from "node:assert/strict";
import {
  DEFAULT_DIAMETER, MAX_DIAMETER, MIN_DIAMETER, SLIDER_MAX, circleBounds, circlePolygon, circleStats,
  diameterToSlider, distanceM, formatDiameter, lineHitsCircle, roundDiameter, sliderToDiameter,
  toursInCircle, zoomForCircle,
} from "../../app/static/js/pathifier_circle.js";

const C = [8.4, 49.0]; // Karlsruhe
const east = (m) => [C[0] + m / (6371008.8 * Math.PI / 180 * Math.cos(49 * Math.PI / 180)), C[1]];
const north = (m) => [C[0], C[1] + m / (6371008.8 * Math.PI / 180)];

// distances in metres
assert.ok(Math.abs(distanceM(C, east(500)) - 500) < 0.5);
assert.ok(Math.abs(distanceM(C, north(1200)) - 1200) < 0.5);

// a straight segment through a small circle counts, even without a vertex inside
const through = [east(-2000), east(2000)];
assert.equal(lineHitsCircle(through, C, 15), true);
// passing 40 m beside it: not in a 30 m circle, in a 50 m one
const beside = [[east(-2000)[0], north(40)[1]], [east(2000)[0], north(40)[1]]];
assert.equal(lineHitsCircle(beside, C, 30), false);
assert.equal(lineHitsCircle(beside, C, 50), true);
assert.equal(lineHitsCircle([C], C, 1), true); // a single point inside
assert.equal(lineHitsCircle([], C, 100), false);

// the bounding box prefilter keeps far away tours out without looking at them
const lines = new Map([[1, through], [2, beside], [3, [north(5000), north(6000)]]]);
const boxes = new Map([[3, [C[0], north(5000)[1], C[0], north(6000)[1]]]]);
assert.deepEqual([...toursInCircle(lines, boxes, C, 30)], [1]);
assert.deepEqual([...toursInCircle(lines, boxes, C, 5500)].sort(), [1, 2, 3]);

// the polygon and box: radius right, closed ring
const ring = circlePolygon(C, 500, 64);
assert.equal(ring.length, 65);
assert.deepEqual(ring[0], ring[64]);
for (const p of ring) assert.ok(Math.abs(distanceM(C, p) - 500) < 1);
const box = circleBounds(C, 500);
assert.ok(Math.abs(distanceM(C, [box[2], C[1]]) - 500) < 0.5);

// the slider: log scale over 20 m .. 50 km, round values, the default in reach
assert.equal(sliderToDiameter(0), MIN_DIAMETER);
assert.equal(sliderToDiameter(SLIDER_MAX), MAX_DIAMETER);
assert.equal(sliderToDiameter(diameterToSlider(DEFAULT_DIAMETER)), DEFAULT_DIAMETER);
assert.ok(sliderToDiameter(diameterToSlider(50)) <= 55);
assert.equal(roundDiameter(1234), 1250);
assert.equal(roundDiameter(37), 35);
assert.equal(formatDiameter(40), "40 m");
assert.equal(formatDiameter(1500), "1,5 km");
assert.equal(formatDiameter(25000), "25 km");

// stats: per type (most first), days, first and last
const t = (y, m, d, h = 8) => new Date(y, m - 1, d, h).getTime() / 1000;
const items = [
  { type: "bike", start: t(2024, 3, 1) }, { type: "bike", start: t(2024, 3, 1, 18) },
  { type: "run", start: t(2023, 5, 2) }, { type: "bike", start: t(2026, 1, 9) }, { type: "bike", start: null },
];
const s = circleStats(items, (it) => it.type);
assert.equal(s.count, 5);
assert.deepEqual(s.types, [{ key: "bike", count: 4 }, { key: "run", count: 1 }]);
assert.equal(s.days, 3); // there and back on one day: one day
assert.equal(s.first, t(2023, 5, 2));
assert.equal(s.last, t(2026, 1, 9));

// zoom: a 1 km circle on a 600 px map at 49° fills ~45 %
const z = zoomForCircle(49, 1000, 600);
const mpp = ((2 * Math.PI * 6378137) / 512 * Math.cos(49 * Math.PI / 180)) / 2 ** z;
assert.ok(Math.abs(1000 / mpp - 270) < 1);

console.log("circle ok");
