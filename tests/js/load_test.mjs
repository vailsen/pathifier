// Run by tests/test_stats.py: training load helpers (pathifier_load.js).
import assert from "node:assert/strict";
import {
  acuteChronic, buckets, dailyLoads, edwards, effectOf, loadOf, punchCard, ratioStatus, weekStart,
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

// weeks start on Monday (local time); buckets are gap-free
assert.equal(new Date(weekStart(at(2026, 10, 18))).getDay(), 1); // Sunday -> the Monday before
assert.equal(new Date(weekStart(at(2026, 10, 18))).getDate(), 12);
assert.equal(buckets(at(2026, 10, 1), at(2026, 10, 31), "week").length, 5);
assert.equal(buckets(at(2026, 1, 15), at(2026, 3, 2), "month").length, 3);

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

console.log("ok");
