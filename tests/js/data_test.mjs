// Run by tests/test_stats.py: the filter predicate shared by map and dashboard.
import assert from "node:assert/strict";
import { formatDuration, matchesFilter, typeInfo, monthIndex, niceMax, niceTop, pickChip, tempoOf, tourShade, weatherText, weatherInfo } from "../../app/static/js/pathifier_data.js";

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
// ascent (hm): tours without elevation data drop out once the ascent is filtered
assert.ok(matchesFilter({ ...hike, asc: 800 }, { ...all, ascMin: 500, ascMax: 1000 }, "hiking"));
assert.ok(!matchesFilter({ ...hike, asc: 300 }, { ...all, ascMin: 500 }, "hiking"));
assert.ok(!matchesFilter({ ...hike, asc: 1300 }, { ...all, ascMax: 1000 }, "hiking"));
assert.ok(!matchesFilter(hike, { ...all, ascMax: 1000 }, "hiking"));
assert.ok(matchesFilter(hike, all, "hiking"));
assert.ok(!matchesFilter({ ...hike, geom: null }, all, "hiking")); // tracks without geometry never match
// tempo (km/h over the moving time, else the whole time); planned routes and tours without times
// drop out once it filters
const ride = { ...hike, type: "cycling", dist: 60000, dur: 3 * 3600, moving: 2.5 * 3600 };
assert.equal(tempoOf(ride), 24);
assert.equal(tempoOf(hike), 12500 / (4 * 3600) * 3.6);
assert.equal(tempoOf({ ...ride, plan: true }), null);
assert.equal(tempoOf(undated), null);
assert.ok(matchesFilter(ride, { ...all, spdMin: 20, spdMax: 25 }, "cycling"));
assert.ok(!matchesFilter(ride, { ...all, spdMin: 25 }, "cycling"));
assert.ok(!matchesFilter(ride, { ...all, spdMax: 20 }, "cycling"));
assert.ok(!matchesFilter(undated, { ...all, spdMax: 30 }, "cycling"));
assert.ok(matchesFilter(undated, all, "cycling"));
// slider tops: a little above the largest value
assert.deepEqual([42, 115, 1850, 7, 0].map(niceTop), [45, 150, 2000, 7, 1]);
// Garmin activities without a track (statistics only): no geometry, but they match like tours
const strength = { id: "g9", kind: "activity", type: "strength", geom: null, name: "Krafttraining",
                   start: Date.UTC(2024, 5, 3) / 1000, dist: null, dur: 3600 };
assert.ok(matchesFilter(strength, all, "strength"));
assert.ok(matchesFilter(strength, { ...all, ...june, text: "kraft" }, "strength"));
assert.ok(!matchesFilter(strength, { ...all, types: ["hiking"] }, "strength"));
assert.ok(!matchesFilter(strength, { ...all, distMin: 1 }, "strength")); // no distance: out of a km range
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
// per-tour shades: same hue, a few distinct steps; light colours only darker; bad input unchanged
const shades = new Set([1, 2, 3, 4, 5, 6, 7, 8, 9, 10].map((i) => tourShade("#2A78D6", i)));
assert.ok(shades.size >= 4);
assert.equal(tourShade("#2A78D6", 7), tourShade("#2A78D6", 7)); // stable
for (let i = 1; i < 30; i++) assert.ok(parseInt(tourShade("#EDA100", i).slice(1, 3), 16) <= 0xED);
assert.equal(tourShade("nope", 3), "nope");
// weather: category and mean temperature; tours without weather drop out once it filters
const rainy = { ...hike, wx: ["rain", 12.4, 9, 15, 6.2, 0, 22, 41] };
assert.ok(matchesFilter(rainy, { ...all, wx: ["rain", "snow"] }, "hiking"));
assert.ok(!matchesFilter(rainy, { ...all, wx: ["clear"] }, "hiking"));
assert.ok(!matchesFilter(hike, { ...all, wx: ["rain"] }, "hiking"));
assert.ok(matchesFilter(rainy, { ...all, tempMin: 10, tempMax: 20 }, "hiking"));
assert.ok(!matchesFilter(rainy, { ...all, tempMin: 15 }, "hiking"));
assert.ok(!matchesFilter(hike, { ...all, tempMax: 30 }, "hiking"));
assert.ok(matchesFilter(poi, { ...all, wx: ["rain"] }, "other")); // POIs have no weather filter
// equipment: any of the chosen pieces; tours without equipment drop out once it filters
const ridden = { ...hike, gear: ["bike-a", "shoe-b"] };
assert.ok(matchesFilter(ridden, { ...all, gear: ["bike-a"] }, "hiking"));
assert.ok(!matchesFilter(ridden, { ...all, gear: ["bike-c"] }, "hiking"));
assert.ok(!matchesFilter(hike, { ...all, gear: ["bike-a"] }, "hiking"));
assert.ok(matchesFilter(hike, { ...all, gear: null }, "hiking"));
assert.equal(weatherText(rainy.wx), "12 °C · Regen 6 mm");
assert.equal(weatherText(["clear", -3.6, -5, -1, 0, 0, 5, 9]), "-4 °C · Sonnig");
assert.equal(weatherText(null), "");
assert.equal(weatherInfo("storm").icon, "thunderstorm");
console.log("ok");

// filter chips: all on -> the clicked one alone; then add/remove; the last one off -> all again
{
  const all = ["a", "b", "c"];
  assert.deepEqual(pickChip(all, all, "b"), ["b"]);
  assert.deepEqual(pickChip(["b"], all, "c"), ["b", "c"]);
  assert.deepEqual(pickChip(["b", "c"], all, "b"), ["c"]);
  assert.deepEqual(pickChip(["c"], all, "c"), all);
  assert.deepEqual(pickChip(["b", "c"], all, "a"), ["b", "c", "a"]);
  assert.deepEqual(pickChip([], all, "a"), ["a"]); // "Keine" first, then a click
}

// durations: whole minutes first, so 3 h 59.8 min is 4 h 00 min (never "3 h 60 min")
assert.equal(formatDuration(4 * 3600 - 10), "4 h 00 min");
assert.equal(formatDuration(3590), "1 h 00 min");
assert.equal(formatDuration(125), "2 min");
