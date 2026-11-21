// Run by tests/test_routing_plan.py: pure route-planner logic.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  encodeCoords, decodeCoords, decodeLeg, legPairs, legKey, addPoint, insertPoint, movePoint, removePoint,
  reversePoints, makeStart, makeEnd, nearestOnLegs, insertIndex, UndoStack, routeProfile, maxGrade, fmtKm,
  fmtDuration, haversine, paceSeconds,
} from "../../app/static/js/pathifier_plangeo.js";

// shared codec vectors with Python (app/routing/codec.py)
const vectors = JSON.parse(readFileSync(new URL("../fixtures/plan_codec.json", import.meta.url)));
for (const v of vectors.coords) {
  assert.deepEqual(encodeCoords(v.coords), v.encoded);
  const back = decodeCoords(v.encoded);
  back.forEach((c, i) => {
    assert.ok(Math.abs(c[0] - v.coords[i][0]) < 1e-5 && Math.abs(c[1] - v.coords[i][1]) < 1e-5);
    assert.equal(c[2] == null, v.coords[i].length < 3);
  });
}

// waypoints -> legs
let wps = [];
wps = addPoint(wps, [11, 47]);
wps = addPoint(wps, [11.1, 47]);
wps = addPoint(wps, [11.1, 47.1]);
assert.deepEqual(legPairs(wps, false).map((p) => p[1]), [[11.1, 47], [11.1, 47.1]]);
assert.equal(legPairs(wps, true).length, 3);
assert.deepEqual(legPairs(wps, true)[2][1], [11, 47]);
assert.deepEqual(legPairs([wps[0]], true), []);
assert.equal(legKey("hike", [[11, 47], [11.1, 47], false]), "hike|11.000000,47.000000|11.100000,47.000000|0");

wps = insertPoint(wps, 1, [11.05, 46.99]);
assert.deepEqual(wps.map((w) => w.lon), [11, 11.05, 11.1, 11.1]);
wps = movePoint(wps, 1, [11.06, 46.98]);
assert.equal(wps[1].lon, 11.06);
assert.deepEqual(removePoint(wps, 1).map((w) => w.lon), [11, 11.1, 11.1]);
assert.deepEqual(makeStart(wps, 2).map((w) => w.lon), [11.1, 11, 11.06, 11.1]);
assert.deepEqual(makeEnd(wps, 0).map((w) => w.lon), [11.06, 11.1, 11.1, 11]);

// reversing keeps beeline legs on the same stretch
const s = [{ lon: 0, lat: 0, straight: true }, { lon: 1, lat: 0 }, { lon: 2, lat: 0 }];
const r = reversePoints(s, false);
assert.deepEqual(r.map((w) => w.lon), [2, 1, 0]);
assert.deepEqual(r.map((w) => !!w.straight), [false, true, false]); // 1 -> 0 is the beeline now
const rl = reversePoints(s, true);
assert.deepEqual(rl.map((w) => w.lon), [0, 2, 1]);
// old legs: 0->1 (straight), 1->2, 2->0. Reversed: 0->2, 2->1, 1->0 (straight)
assert.deepEqual(rl.map((w) => !!w.straight), [false, false, true]);

// a click on the line goes into the right leg
const legCoords = [[[0, 0], [0.01, 0]], [[0.01, 0], [0.01, 0.01]], null];
assert.equal(insertIndex(legCoords, [0.005, 0.0001]), 1);
assert.equal(insertIndex(legCoords, [0.0101, 0.006]), 2);
const hit = nearestOnLegs(legCoords, [0.005, 0.001]);
assert.ok(Math.abs(hit.dist - 111.3) < 1 && hit.leg === 0);
assert.equal(insertIndex([], [0, 0]), null);

// undo / redo
const u = new UndoStack(3);
u.push({ w: 1 });
u.push({ w: 2 });
assert.deepEqual(u.undo({ w: 3 }), { w: 2 });
assert.deepEqual(u.undo({ w: 2 }), { w: 1 });
assert.equal(u.undo({ w: 1 }), null);
assert.deepEqual(u.redo({ w: 1 }), { w: 2 });
u.push({ w: 9 });
assert.ok(!u.canRedo());
for (let i = 0; i < 10; i++) u.push({ i });
assert.equal(u.past.length, 3);

// profile over two legs, one failed in between
const leg1 = decodeLeg({ ok: true, ...encodeCoords([[0, 0, 100], [0.001, 0, 110], [0.002, 0, 105]]),
  dist_m: 222.4, ascent_m: 10, descent_m: 5, time_s: 100, sections: [[0, 1, 1, 0], [1, 3, 4, 1]] });
const leg2 = decodeLeg({ ok: true, straight: true, ...encodeCoords([[0.002, 0], [0.003, 0]]), dist_m: 111.2,
  ascent_m: 0, descent_m: 0, time_s: 50, sections: [[0, 0, 0, 0]] });
const bad = decodeLeg({ ok: false, error: "unmapped", message: "x", index: 1 });
assert.equal(bad.ok, false);
assert.equal(bad.index, 1);
const p = routeProfile([leg1, bad, leg2]);
assert.equal(p.dist.length, 4); // the joint point once
assert.ok(Math.abs(p.total - 333.6) < 1e-6);
assert.deepEqual(p.marks.map(Math.round), [0, 222, 222, 334]);
assert.equal(p.ascent, 10);
assert.equal(p.time, 150);
assert.equal(p.maxEle, 110);
assert.ok(Math.abs(p.surfaces.paved - 111.2) < 0.5 && Math.abs(p.surfaces.gravel - 111.2) < 0.5);
assert.ok(Math.abs(p.surfaces.unknown - 111.2) < 0.5);
assert.ok(Math.abs(p.cycle - 111.2) < 0.5);
assert.ok(Math.abs(p.straight - 111.2) < 1e-6);
assert.ok(Math.abs(maxGrade(p, 100) - 10 / 111.2 * 100) < 0.5);

assert.equal(fmtKm(950), "950 m");
assert.equal(fmtKm(12345), "12,3 km");
assert.equal(fmtKm(2345), "2,35 km");
assert.equal(fmtDuration(9000), "2:30 h");
assert.equal(fmtDuration(600), "10 min");
assert.equal(fmtDuration(4 * 3600 - 10), "4:00 h"); // 3 h 59.8 min rounds up, never "3:60"
assert.equal(fmtDuration(3590), "1:00 h");
assert.ok(Math.abs(haversine([0, 0], [0, 1]) - 111195) < 1);
// personal: known metres and new tiles from the server legs
const k1 = decodeLeg({ ok: true, ...encodeCoords([[0, 0], [0.001, 0]]), dist_m: 111, sections: [], known_m: 50, new_tiles: [1, 2] });
const k2 = decodeLeg({ ok: true, ...encodeCoords([[0.001, 0], [0.002, 0]]), dist_m: 111, sections: [], known_m: 11, new_tiles: [2, 3] });
const pk = routeProfile([k1, k2]);
assert.equal(pk.known, 61);
assert.deepEqual([...pk.newTiles].sort(), [1, 2, 3]);
assert.equal(routeProfile([k1, leg1]).known, null); // a leg without personal data: unknown
assert.equal(Math.round(paceSeconds({ v: 1, k_up: 10, k_down: 0 }, 1000, 100, 50)), 2000);
console.log("plan ok");

// suggestion sliders: the scale follows the value
{
  const { scaleFor, LENGTH_SCALES, ASCENT_SCALES, lengthStep, ascentStep } = await import("../../app/static/js/pathifier_plangeo.js");
  assert.equal(scaleFor(20, LENGTH_SCALES), 50); // 20 would sit at the very top of 20
  assert.equal(scaleFor(7, LENGTH_SCALES), 10);
  assert.equal(scaleFor(8, LENGTH_SCALES), 20); // upper quarter of 10 already
  assert.equal(scaleFor(7.5, LENGTH_SCALES, 10), 20); // let go at 3/4: one step up
  assert.equal(scaleFor(7, LENGTH_SCALES, 10), 10);
  assert.equal(scaleFor(30, LENGTH_SCALES, 20), 50);
  assert.equal(scaleFor(30, LENGTH_SCALES, 50), 50); // in the middle: stays
  assert.equal(scaleFor(37.5, LENGTH_SCALES, 50), 100);
  assert.equal(scaleFor(37.5, LENGTH_SCALES, 100), 100); // after growing it sits above the shrink line
  assert.equal(scaleFor(10, LENGTH_SCALES, 50), 20); // lowest quarter: shrinks to fit
  assert.equal(scaleFor(300, LENGTH_SCALES, 300), 300); // no further
  assert.equal(scaleFor(0, ASCENT_SCALES, 2000), 1000); // "egal" shrinks back, never below 1000
  assert.equal(scaleFor(0, ASCENT_SCALES), 1000);
  assert.equal(scaleFor(750, ASCENT_SCALES, 1000), 2000);
  assert.equal(scaleFor(700, ASCENT_SCALES, 1000), 1000);
  assert.equal(lengthStep(10), 0.5);
  assert.equal(ascentStep(1000), 25);
}

// time along the route: climbs and rough surfaces take longer, the shares add up to the whole
{
  const g = await import("../../app/static/js/pathifier_plangeo.js");
  assert.ok(g.gradeCost(10, "bike") > 2.5 && g.gradeCost(-5, "bike") < 1 && g.gradeCost(0, "bike") === 1);
  assert.ok(g.gradeCost(-5, "foot") < 1 && g.gradeCost(15, "foot") > 1.5);
  assert.equal(g.sportOf("hiking"), "foot");
  assert.equal(g.sportOf("cycling"), "bike");
  // 2 km flat on asphalt, then 2 km at 8 % on gravel
  const prof = [];
  for (let d = 0; d <= 4000; d += 100) prof.push({ d, grade: d <= 2000 ? 0 : 8 });
  const sections = [{ from: 0, to: 2000, surface: 1 }, { from: 2000, to: 4000, surface: 3 }];
  for (const sport of ["bike", "foot"]) {
    const sh = g.timeShares(prof, sections, sport);
    assert.equal(sh[0], 0);
    assert.ok(Math.abs(sh[sh.length - 1] - 1) < 1e-9);
    for (let i = 1; i < sh.length; i++) assert.ok(sh[i] >= sh[i - 1]);
    const half = sh[20]; // at 2 km: half the distance, clearly less than half the time
    assert.ok(half < (sport === "bike" ? 0.3 : 0.45), `${sport}: ${half}`);
  }
  assert.equal(g.fmtPace(390), "6:30 min/km");
  assert.ok(Math.abs(g.speedToPace(g.paceToSpeed(400)) - 400) < 1e-9);
}
console.log("time ok");

// a point along a line
{
  const g = await import("../../app/static/js/pathifier_plangeo.js");
  const line = [[11.0, 47.0], [11.01, 47.0], [11.01, 47.01]];
  const first = g.haversine(line[0], line[1]);
  const p = g.pointAlong(line, first / 2);
  assert.ok(Math.abs(p[0] - 11.005) < 1e-6 && Math.abs(p[1] - 47.0) < 1e-9);
  assert.deepEqual(g.pointAlong(line, 1e9), [11.01, 47.01]);
  assert.deepEqual(g.pointAlong(line, 0), [11.0, 47.0]);
}
console.log("along ok");

// how important places to stop are -> how many breaks
{
  const g = await import("../../app/static/js/pathifier_plangeo.js");
  assert.equal(g.stopsWanted(0, 30, "foot"), 0);
  assert.equal(g.stopsWanted(1, 80, "bike"), 1);
  assert.equal(g.stopsWanted(3, 30, "foot"), 4);
  assert.equal(g.stopsWanted(3, 80, "bike"), 4);
  assert.equal(g.stopsWanted(2, 30, "foot"), 2);
  assert.equal(g.stopsWanted(2, 5, "foot"), 1); // short: still one
  assert.equal(g.stopsWanted(3, 5, "foot"), 2);
  assert.equal(g.stopsWanted(3, 300, "bike"), g.MAX_WANT_STOPS);
}
console.log("stop levels ok");
