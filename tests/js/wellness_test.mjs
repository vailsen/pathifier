// Run by tests/test_wellness.py: windows, aggregation and key figures of the health widgets.
import assert from "node:assert/strict";
import {
  DAY_MS, parseDay, isoDay, windowFor, clampSpan, zoomView, grainFor, points, lastValue, firstValue, mean, goalShare,
  hasValues, movingAverage, monthsToDays,
} from "../../app/static/js/pathifier_welldata.js";

const start = parseDay("2024-01-01"); // a Monday
assert.equal(isoDay(start + 31 * DAY_MS), "2024-02-01");

const data = { start: "2024-01-01", days: 100, series: {} };
assert.deepEqual(windowFor(data, "30"), { from: 70, to: 99 });
assert.deepEqual(windowFor(data, "365"), { from: 0, to: 99 }); // shorter history: all of it
assert.deepEqual(windowFor(data, "all"), { from: 0, to: 99 });
// the slider: a span of ISO days, clamped to the data and at least a week
const day = (i) => isoDay(parseDay(data.start) + i * DAY_MS);
assert.deepEqual(windowFor(data, "custom", { from: day(10), to: day(40) }), { from: 10, to: 40 });
assert.deepEqual(windowFor(data, "custom", { from: day(-50), to: day(500) }), { from: 0, to: 99 });
assert.deepEqual(windowFor(data, "custom", { from: day(50), to: day(51) }), { from: 47, to: 53 });
assert.deepEqual(windowFor(data, "custom", { from: day(98), to: day(99) }), { from: 93, to: 99 });
assert.deepEqual(windowFor(data, "custom", null), windowFor(data, "90")); // no span yet
assert.deepEqual(clampSpan(5, 2, 4), { from: 0, to: 3 }); // shorter history than a week
// the slider zooms in: 90 of 3000 days fill 3/4 of a 120-day view, at the end of the data
assert.deepEqual(zoomView(2910, 2999, 3000), { min: 2880, max: 2999 });
assert.deepEqual(zoomView(1000, 1009, 3000), { min: 975, max: 1034 }); // at least 60 days
assert.deepEqual(zoomView(0, 2500, 3000), { min: 0, max: 2999 }); // most of it: everything
assert.equal(grainFor(90), "day");
assert.equal(grainFor(365), "week");
assert.equal(grainFor(2000), "month");

// gaps are skipped; weekly means start on Monday, monthly on the 1st
const v = [10, null, 20, null, null, null, null, 30, 50, null];
assert.deepEqual(points(v, start, 0, 9, "day").map((p) => p[1]), [10, 20, 30, 50]);
assert.deepEqual(points(v, start, 0, 9, "week"), [[start, 15], [start + 7 * DAY_MS, 40]]);
const long = Array.from({ length: 40 }, (_, i) => i);
const months = points(long, start, 0, 39, "month");
assert.deepEqual(months.map((p) => isoDay(p[0])), ["2024-01-01", "2024-02-01"]);
assert.equal(months[0][1], 15); // mean of 0..30
assert.deepEqual(points(undefined, start, 0, 9), []);

assert.deepEqual(lastValue(v, 0, 9), { v: 50, i: 8 });
assert.deepEqual(lastValue(v, 0, 6), { v: 20, i: 2 });
assert.equal(lastValue(v, 3, 6), null);
assert.deepEqual(firstValue(v, 1, 9), { v: 20, i: 2 });
assert.equal(mean(v, 0, 9), 27.5);
assert.equal(mean(v, 3, 6), null);

const steps = [9000, 4000, null, 12000], goals = [8000, 8000, 8000, null];
assert.equal(goalShare(steps, goals, 0, 3), 0.5); // day 3 has no goal, day 2 no steps
assert.equal(goalShare(steps, undefined, 0, 3), null);
assert.ok(hasValues({ rhr: v }, ["hr_avg", "rhr"], 0, 9));
assert.ok(!hasValues({ rhr: v }, ["rhr"], 3, 6));
// moving average: trailing window, gaps skipped, only between the first and the last value
assert.deepEqual(movingAverage([null, 2, 4, null, 6, null], 2), [null, 2, 3, 4, 6, null]);
assert.deepEqual(movingAverage([1, null, null, null, 5], 2), [1, 1, null, null, 5]); // empty window: gap
assert.deepEqual(movingAverage([null, null], 3), [null, null]);
assert.deepEqual(movingAverage(undefined, 3), []);
const ma = movingAverage(Array.from({ length: 10 }, (_, i) => i), 4);
assert.equal(ma[9], 7.5); // (6 + 7 + 8 + 9) / 4
assert.equal(ma[1], 0.5); // short window at the start
assert.equal(monthsToDays(3), 91);
console.log("ok");
