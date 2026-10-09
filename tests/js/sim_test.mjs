// Run by tests/test_stats.py: replay timeline of the simulation and the race.
import assert from "node:assert/strict";
import { timeline, stateAt, indexAt, bearing, turnTowards, fmtClock, sliceStreams } from "../../app/static/js/pathifier_sim.js";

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
console.log("ok");
