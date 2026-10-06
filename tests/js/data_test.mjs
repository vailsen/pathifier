// Run by tests/test_stats.py: the filter predicate shared by map and dashboard.
import assert from "node:assert/strict";
import { matchesFilter, typeInfo, monthIndex, niceMax } from "../../app/static/js/pathifier_data.js";

const hike = { id: 1, kind: "track", type: "hiking", geom: "abc", name: "Rundweg & Gipfel",
               start: Date.UTC(2024, 5, 1) / 1000, dist: 12500, dur: 4 * 3600 };
const poi = { id: 2, kind: "poi", name: "Gipfel", start: null };
const undated = { id: 3, kind: "track", type: "cycling", geom: "x", name: "Alt", start: null, dist: 50000, dur: null };

const all = { text: "", types: null, from: null, to: null, distMin: null, distMax: null, durMin: null, durMax: null, pois: true };
assert.ok(matchesFilter(hike, all, "hiking"));
assert.ok(matchesFilter(poi, all, "other"));
assert.ok(!matchesFilter(poi, { ...all, pois: false }, "other"));
assert.ok(matchesFilter(hike, { ...all, text: "GIPFEL" }, "hiking")); // case-insensitive
assert.ok(!matchesFilter(hike, { ...all, types: ["cycling"] }, "hiking"));
const june = { from: Date.UTC(2024, 5, 1) / 1000, to: Date.UTC(2024, 6, 1) / 1000 };
assert.ok(matchesFilter(hike, { ...all, ...june }, "hiking"));
assert.ok(!matchesFilter(hike, { ...all, from: june.to, to: june.to + 86400 * 31 }, "hiking"));
assert.ok(!matchesFilter(undated, { ...all, ...june }, "cycling")); // no date: out of any range
assert.ok(matchesFilter(hike, { ...all, distMin: 10, distMax: 13 }, "hiking"));
assert.ok(!matchesFilter(hike, { ...all, distMin: 13 }, "hiking"));
assert.ok(!matchesFilter(undated, { ...all, durMax: 5 }, "cycling")); // no duration: out of a duration range
assert.ok(!matchesFilter({ ...hike, geom: null }, all, "hiking")); // tracks without geometry never match
// recorded activities vs planned routes
const plan = { ...undated, plan: true };
assert.ok(matchesFilter(plan, all, "cycling") && matchesFilter(hike, all, "hiking"));
assert.ok(matchesFilter(plan, { ...all, rec: "planned" }, "cycling"));
assert.ok(!matchesFilter(hike, { ...all, rec: "planned" }, "hiking"));
assert.ok(!matchesFilter(plan, { ...all, rec: "recorded" }, "cycling"));
assert.ok(matchesFilter(hike, { ...all, rec: "recorded" }, "hiking"));
assert.ok(!matchesFilter(hike, { ...all, rec: "none" }, "hiking"));
assert.ok(matchesFilter(poi, { ...all, rec: "none" }, "other")); // POIs are neither

assert.equal(typeInfo([{ key: "hiking", name: "Wandern" }], "nope").key, "other");
assert.equal(monthIndex(Date.UTC(2024, 5, 15) / 1000), 2024 * 12 + 5);
assert.equal(niceMax(37), 40);
console.log("ok");
