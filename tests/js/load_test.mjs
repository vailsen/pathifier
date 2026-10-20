// Run by tests/test_stats.py: training load helpers (pathifier_load.js).
import assert from "node:assert/strict";
import {
  acuteChronic, autoGrain, banister, bucketStart, buckets, consistency, dailyLoads, edwards, effectOf, hrProfile, loadOf,
  loadSource, polarClass, polarisation, punchCard, ratioStatus, recovery, trend, weekStart,
} from "../../app/static/js/pathifier_load.js";

const at = (y, m, d, h = 12) => new Date(y, m - 1, d, h).getTime() / 1000;

// effect: Garmin's label first, strength by type, else from the training effect numbers
assert.equal(effectOf({ type: "running", label: "TEMPO" }), "aerobic");
assert.equal(effectOf({ type: "running", label: "aerobic_base" }), "easy");
assert.equal(effectOf({ type: "running", label: "SPRINT" }), "anaerobic");
assert.equal(effectOf({ type: "strength", label: "ANAEROBIC_CAPACITY" }), "strength");
assert.equal(effectOf({ type: "cycling", tea: 3.4, tean: 0.5 }), "aerobic");
assert.equal(effectOf({ type: "cycling", tea: 2.0, tean: 2.4 }), "anaerobic");
assert.equal(effectOf({ type: "cycling", tea: 1.5 }), "easy");
assert.equal(effectOf({ type: "cycling" }), "none");

// load: Garmin's value, else Edwards' TRIMP from the zones (minutes x zone number)
assert.equal(edwards([600, 600, 0, 0, 0]), 10 + 20);
assert.equal(edwards(null), null);
assert.equal(edwards([0, 0, 0, 0, 0]), null);
assert.equal(loadOf({ load: 80, zones: [6000, 0, 0, 0, 0] }), 80);
assert.equal(loadOf({ zones: [0, 0, 1200, 0, 0] }), 60);
assert.equal(loadOf({}), null);
// without a summary: Banister's TRIMP from the average pulse (profile: max ~98th pct., rest 60)
const prof = hrProfile([{ hrmax: 186 }, { hrmax: 181 }, { hrmax: 250 }, { hrmax: null }]);
assert.deepEqual(prof, { max: 186, rest: 60 }); // 250: implausible, left out
assert.equal(hrProfile([{ hrmax: null }]), null);
const est = banister({ hr: 123, moving: 3600 }, prof); // half the heart rate reserve, one hour
assert.ok(Math.abs(est - 60 * 0.5 * 0.64 * Math.exp(0.96)) < 1e-9);
assert.equal(banister({ hr: 55, moving: 3600 }, prof), null); // below rest: nothing
assert.equal(loadOf({ hr: 123, moving: 3600 }, prof), est);
assert.equal(loadOf({ load: 80, hr: 123, moving: 3600 }, prof), 80);
assert.equal(loadSource({ hr: 123, dur: 3600 }, prof), "pulse");
assert.equal(loadSource({ zones: [600, 0, 0, 0, 0] }, prof), "zones");
assert.equal(loadSource({}, prof), null);

// weeks start on Monday (local time); buckets are gap-free
assert.equal(new Date(weekStart(at(2026, 10, 18))).getDay(), 1); // Sunday -> the Monday before
assert.equal(new Date(weekStart(at(2026, 10, 18))).getDate(), 12);
assert.equal(buckets(at(2026, 10, 1), at(2026, 10, 31), "week").length, 5);
assert.equal(buckets(at(2026, 1, 15), at(2026, 3, 2), "month").length, 3);
assert.equal(buckets(at(2024, 2, 1), at(2026, 1, 1), "quarter").length, 9); // Q1 24 .. Q1 26
assert.equal(new Date(bucketStart(at(2026, 8, 20), "quarter")).getMonth(), 6); // August -> July
assert.equal(buckets(at(2016, 5, 1), at(2026, 10, 1), "year").length, 11);
// as fine as fits: a few months in weeks, years in months / quarters, a decade in years
assert.equal(autoGrain(at(2026, 6, 1), at(2026, 10, 1), 40), "week");
assert.equal(autoGrain(at(2024, 1, 1), at(2026, 10, 1), 40), "month");
assert.equal(autoGrain(at(2020, 1, 1), at(2026, 10, 1), 40), "quarter");
assert.equal(autoGrain(at(2010, 1, 1), at(2026, 10, 1), 40), "year");
assert.equal(autoGrain(at(2016, 1, 1), at(2026, 10, 1), 140, "month"), "month");

// acute (7 days) vs chronic (28 days as a weekly average)
const rows = [];
for (let d = 1; d <= 28; d++) rows.push({ start: at(2026, 9, d), load: 10 }); // steady: 70 a week
let ac = acuteChronic(dailyLoads(rows), at(2026, 9, 28) * 1000);
assert.equal(ac.acute, 70);
assert.equal(ac.chronic, 70);
assert.equal(ac.ratio, 1);
assert.equal(ratioStatus(ac.ratio).key, "ok");
rows.push({ start: at(2026, 9, 28, 18), load: 100 }); // a big day at the end
ac = acuteChronic(dailyLoads(rows), at(2026, 9, 28) * 1000);
assert.ok(ac.ratio > 1.5 && ratioStatus(ac.ratio).key === "risk");
assert.equal(ratioStatus(0.6).key, "low");
assert.equal(ratioStatus(1.4).key, "high");
assert.equal(ratioStatus(null).key, "none");
assert.equal(acuteChronic(new Map(), at(2026, 9, 28) * 1000).ratio, null);

// punch card: Monday first, local hours
const pc = punchCard([{ start: at(2026, 10, 19, 18), dur: 3600 }, { start: at(2026, 10, 18, 7) }]);
assert.equal(pc[0][18].n, 1); // Monday 18:00
assert.equal(pc[0][18].h, 1);
assert.equal(pc[6][7].n, 1); // Sunday 07:00

// polarisation: easy (Z1-2), moderate (Z3), hard (Z4-5)
const pol = polarisation([{ zones: [600, 2400, 300, 300, 120] }, { zones: null }, { zones: [0, 600, 0, 0, 0] }]);
assert.deepEqual(pol, { easy: 3600, mid: 300, hard: 420 });
assert.equal(polarClass(pol).key, "polarised");
assert.equal(polarClass({ easy: 70, mid: 20, hard: 10 }).key, "pyramidal");
assert.equal(polarClass({ easy: 50, mid: 40, hard: 10 }).key, "threshold");
assert.equal(polarClass({ easy: 50, mid: 10, hard: 40 }).key, "hard");
assert.equal(polarClass({ easy: 0, mid: 0, hard: 0 }), null);

// consistency: active weeks, streaks of weeks, the longest pause (days without training)
const cons = consistency([
  { start: at(2026, 9, 1) }, { start: at(2026, 9, 2) }, // week of 31.8.
  { start: at(2026, 9, 8) }, // week of 7.9.
  { start: at(2026, 9, 29) }, // week of 28.9. (two weeks without in between)
  { start: at(2026, 10, 6) }, { start: at(2026, 10, 6, 18) }, // week of 5.10., same day twice
], at(2026, 8, 31, 0), at(2026, 10, 12, 0));
assert.equal(cons.weeks, 6);
assert.equal(cons.activeWeeks, 4);
assert.equal(cons.longestStreak, 2);
assert.equal(cons.currentStreak, 2);
assert.equal(cons.gap.days, 20); // 9.9. - 28.9.
assert.equal(cons.activeDays, 5);

// trend: least squares
const tr = trend([[0, 1], [1, 3], [2, 5]]);
assert.equal(tr.slope, 2);
assert.equal(tr.at(3), 7);
assert.equal(trend([[1, 1]]), null);

// recovery: the next morning against the 14 days before, by how hard the day was
const n = 40;
const hrv = new Array(n).fill(60), rhr = new Array(n).fill(50), sleep = new Array(n).fill(80);
const days = new Map();
for (const d of [20, 26, 32]) { // hard days: HRV drops 10 %, back on the third morning
  days.set(d, { load: 200, effect: "anaerobic" });
  hrv[d + 1] = 54; hrv[d + 2] = 57; rhr[d + 1] = 53; sleep[d + 1] = 74;
}
for (const d of [22, 28]) days.set(d, { load: 40, effect: "easy" });
const rec = recovery(days, { hrv, rhr, sleep }, 0, n - 1);
assert.equal(rec.groups.hard.n, 3);
assert.equal(Math.round(rec.groups.hard.hrv), -10);
assert.equal(rec.groups.hard.rhr, 3);
assert.equal(rec.groups.hard.sleep, -6);
assert.equal(rec.groups["fx:anaerobic"].n, 3);
assert.ok(Math.abs(rec.groups.rest.hrv) < 1); // rest days: nothing happens
assert.equal(rec.bounce, 3); // 54, 57 (< 97 %), then 60
assert.equal(rec.groups.light.n, 2);

console.log("ok");
