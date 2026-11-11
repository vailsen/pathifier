// Run by tests/test_stats.py: replay timeline of the simulation and the race.
import assert from "node:assert/strict";
import { timeline, stateAt, indexAt, bearing, turnTowards, fmtClock, sliceStreams, directedSlice, gradeProfile, gradeClass, nearestSample, GRADES, flowGradient, scaleColor, valueRange, metricGradient, profilePaths, gradeAt, simRows, speedFor, fmtPace, SPEEDS } from "../../app/static/js/pathifier_sim.js";

// 4 points, 100 m apart; a 10-minute stop between the 2nd and 3rd
const s = { lat: [48, 48.0009, 48.0018, 48.0027], lon: [11, 11, 11, 11], dist: [0, 100, 200, 300],
            time: [0, 20, 620, 640], ele: [500, 510, 505, 520], hr: [100, null, 120, 130] };
const tl = timeline(s);
assert.ok(tl.timed);
assert.deepEqual([...tl.tReal], [0, 20, 620, 640]);
assert.deepEqual([...tl.tPlay], [0, 20, 22, 42]); // the stop replays in 2 s
assert.equal(tl.duration, 42);
assert.deepEqual([...tl.asc], [0, 10, 10, 25]); // 510->505 is noise, then +15 from 505
const mid = stateAt(tl, 10);
assert.equal(mid.i, 0);
assert.ok(Math.abs(mid.dist - 50) < 1e-9 && Math.abs(mid.lat - 48.00045) < 1e-9);
assert.equal(stateAt(tl, 21).tReal, 320); // half way through the stop in real time
assert.ok(stateAt(tl, 99).done && stateAt(tl, 99).i === 3);
assert.equal(indexAt(tl.tPlay, 21.9), 1);
// a planned route without times: at 15 km/h
const plan = timeline({ ...s, time: [null, null, null, null] });
assert.ok(!plan.timed && Math.abs(plan.tReal[3] - 72) < 1e-9);
// gaps in the times are filled by distance
const gap = timeline({ ...s, time: [0, null, 40, 60] });
assert.deepEqual([...gap.tReal], [0, 20, 40, 60]);
assert.ok(Math.abs(bearing([11, 48], [11, 49])) < 1e-6); // north
assert.ok(Math.abs(bearing([11, 48], [12, 48]) - 90) < 1); // east
assert.equal(turnTowards(350, 10, 0.5), 0); // the short way round
assert.equal(fmtClock(3725), "1:02:05");
assert.equal(fmtClock(65), "1:05");
// the race on a segment: only the stretch A -> B, clock and distance from A
const part = sliceStreams(s, [48.0009, 11], [48.0027, 11]);
assert.deepEqual(part.dist, [0, 100, 200]);
assert.deepEqual(part.time, [0, 600, 620]);
assert.equal(sliceStreams(s, [48.0027, 11], [48.0009, 11]), null); // the other way round
assert.equal(sliceStreams(s, [48.1, 11], [48.0027, 11]), null); // not passing A
// colour scale: blue (low) .. red (high), the middle in between
assert.equal(scaleColor(0, 0, 10), "rgb(42, 120, 214)");
assert.equal(scaleColor(10, 0, 10), "rgb(227, 73, 72)");
assert.equal(scaleColor(99, 0, 10), "rgb(227, 73, 72)"); // clamped
assert.equal(scaleColor(null, 0, 10), "#8A847A");
const range = valueRange([1, 2, 3, null, 100]);
assert.equal(range.min, 1) && assert.equal(range.max, 100);
const grad = metricGradient(tl, s.ele);
assert.equal(grad.expr[0], "interpolate");
assert.ok(grad.expr.length > 5 && grad.expr.slice(3).filter((_, k) => k % 2 === 0).every((f, k, a) => k === 0 || f > a[k - 1]));
const prof = profilePaths(tl, s.ele, 100, 40);
assert.ok(prof.line.startsWith("M0.0,") && prof.area.endsWith("Z"));
// incline: +10 m over 100 m is 10 %
const g = gradeAt(tl, 50, 50);
assert.ok(Math.abs(g - 10) < 1e-9, String(g));
// the values shown at a state (simulation overlay, video, VR panel)
{
  const st2 = { lat: [48, 48.0009, 48.0018], lon: [11, 11, 11], dist: [0, 100, 200], time: [0, 30, 60],
                ele: [500, 510, 520], hr: [100, 110, null], speed: [null, 12, 12] };
  const t2 = timeline(st2);
  const rows = simRows(t2, st2, stateAt(t2, 30));
  assert.deepEqual(rows.map((r) => r.key), ["time", "dist", "ele", "asc", "grade", "speed", "hr"]);
  assert.equal(rows.find((r) => r.key === "dist").value, "0,10 km");
  assert.equal(rows.find((r) => r.key === "speed").value, "12,0 km/h");
  const pace = simRows(t2, st2, stateAt(t2, 30), { pace: true });
  assert.equal(pace.find((r) => r.key === "speed").value, "5:00 /km");
  assert.equal(fmtPace(5.5), "5:30 /km");
  // about a minute of replay: 2 h -> 120x
  assert.equal(speedFor(7200), 120);
  assert.ok(SPEEDS.includes(speedFor(10)) && SPEEDS.includes(speedFor(1e6)));
}

console.log("ok");

// a known segment on a tour's line: from A to the point near B *after* it; the way back is none
{
  const line = [[11, 48], [11, 48.001], [11, 48.002], [11, 48.003]]; // northwards, [lon, lat]
  const part = directedSlice(line, [48.0005, 11.0001], [48.0025, 11]);
  assert.equal(part.length, 4);
  assert.ok(Math.abs(part[0][1] - 48.0005) < 1e-9 && Math.abs(part[3][1] - 48.0025) < 1e-9);
  assert.equal(directedSlice(line, [48.0025, 11], [48.0005, 11]), null);
  // out and back: A, then B on the way out - not the return
  const outBack = [...line, [11, 48.002], [11, 48.001], [11, 48]];
  const ob = directedSlice(outBack, [48.0005, 11], [48.0025, 11]);
  assert.ok(ob.length <= 4 && Math.abs(ob[ob.length - 1][1] - 48.0025) < 1e-9);
}

// elevation profile of a stretch with its incline: 1 km flat, then 1 km at 10 %
{
  const n = 21, dist = Array.from({ length: n }, (_, i) => i * 100);
  const ele = dist.map((d) => 500 + Math.max(0, d - 1000) * 0.1);
  const prof = gradeProfile({ lat: dist.map((d) => 48 + d / 111320), lon: dist.map(() => 11), dist, ele });
  assert.ok(prof.length > 100 && prof[0].d === 0 && prof[prof.length - 1].d === 2000);
  const at = (m) => prof.reduce((b, p) => (Math.abs(p.d - m) < Math.abs(b.d - m) ? p : b));
  assert.ok(Math.abs(at(500).grade) < 0.01 && Math.abs(at(1500).grade - 10) < 0.01);
  assert.ok(Math.abs(at(1500).ele - 550) < 0.01);
  assert.ok(Math.abs(at(1500).lat - (48 + 1500 / 111320)) < 1e-9); // positions for the map hover
  assert.ok(Math.abs(prof[nearestSample(prof, 48 + 1500 / 111320, 11.0001)].d - 1500) < 10);
  assert.equal(GRADES[gradeClass(at(1500).grade)].label, "10–15 %");
  assert.equal(GRADES[gradeClass(0)].label, "−2 bis 3 %");
  assert.equal(GRADES[gradeClass(-20)].label, "< −6 %");
  assert.deepEqual(gradeProfile({ lat: [48, 48], lon: [11, 11], dist: [0, 100], ele: [null, null] }), []);
}

// the streak along a selected tour: stops strictly increasing over line-progress, any position
for (let k = -20; k <= 1020; k++) { // also just outside 0..1 (clamped)
  const g = flowGradient(k / 1000);
  const stops = g.slice(3).filter((_, i) => i % 2 === 0);
  assert.equal(stops[0], 0);
  assert.equal(stops[stops.length - 1], 1);
  for (let i = 1; i < stops.length; i++) assert.ok(stops[i] > stops[i - 1], `p=${k / 1000}`);
}
