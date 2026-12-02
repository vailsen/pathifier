// Run by tests/test_stats.py: the filter predicate shared by map and dashboard.
import assert from "node:assert/strict";
process.env.TZ = "Europe/Berlin"; // clock filter: the browser's zone (before any Date use)
import { formatDuration, matchesFilter, typeInfo, monthIndex, niceMax, niceTop, pickChip, tempoOf, tourShade, weatherText, weatherInfo,
         sunDay, sunPhase, polylineStart, timeSpans, sunWindowMatch, clockWindowMatch, TIME_MODES, sunStrip, sunTone, skySymbols, sunLabel, clockText, SUN_AXIS } from "../../app/static/js/pathifier_data.js";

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

// ---- time of day and the sun
{
  const utc = (s) => Date.parse(s) / 1000;
  const hm = (t) => new Date(t * 1000).toISOString().slice(11, 16);
  const near = (t, want) => Math.abs(t - utc(want)) <= 120; // NOAA approximation: ±2 min
  // Munich, midsummer / midwinter (sunrise 05:12 CEST / 08:01 CET, sunset 21:17 / 16:22)
  let d = sunDay(utc("2024-06-21") / 86400, 48.14, 11.58);
  assert.ok(near(d.noon - d.rise, "2024-06-21T03:12Z"), hm(d.noon - d.rise));
  assert.ok(near(d.noon + d.rise, "2024-06-21T19:17Z"), hm(d.noon + d.rise));
  d = sunDay(utc("2024-12-21") / 86400, 48.14, 11.58);
  assert.ok(near(d.noon - d.rise, "2024-12-21T07:01Z"), hm(d.noon - d.rise));
  assert.ok(near(d.noon + d.rise, "2024-12-21T15:21Z"), hm(d.noon + d.rise));
  // polar night (Tromsø, December): no sunrise - it collapses into noon, twilight remains
  d = sunDay(utc("2024-12-21") / 86400, 69.65, 18.96);
  assert.equal(d.rise, 0);
  assert.ok(d.civil > 3600);
  // midnight sun: everything collapses into midnight - the whole day is "day"
  d = sunDay(utc("2024-06-21") / 86400, 69.65, 18.96);
  assert.equal(d.rise, 43200);
  const frac = (p) => p - Math.floor(p);
  const ph = sunPhase(utc("2024-06-21T23:00Z"), 69.65, 18.96);
  assert.ok(frac(ph) > SUN_AXIS[2] && frac(ph) < SUN_AXIS[4]);
  // the same clock time is dusk in summer, night in winter
  const at = (s) => frac(sunPhase(utc(s), 48.14, 11.58));
  assert.ok(at("2024-06-21T19:30Z") > 0.68 && at("2024-06-21T19:30Z") < 0.78); // 21:30 CEST: dusk
  assert.ok(at("2024-12-21T19:30Z") > 0.78); // 20:30 CET: night
  assert.ok(Math.abs(at("2024-06-21T11:15Z") - 0.5) < 0.005); // solar noon
  // monotonic and continuous over days (unwrapped: whole days + position)
  let prev = -Infinity;
  for (let t = utc("2024-03-28"); t < utc("2024-04-02"); t += 300) {
    const p = sunPhase(t, 48.14, 11.58);
    assert.ok(p > prev && (prev === -Infinity || p - prev < 0.02));
    prev = p;
  }

  // polylines: the first point only
  assert.deepEqual(polylineStart("_p~iF~ps|U_ulLnnqC_mqNvxq`@"), [-120.2, 38.5]);
  assert.equal(polylineStart(""), null);

  // a run at 21:30-22:15 local time in Munich, in June (dusk) and December (night)
  const geom = "_p~iF~ps|U"; // only the start matters: put it at Munich
  const munich = { kind: "track", type: "running", geom: "x", lon: 11.58, lat: 48.14, dur: 45 * 60 };
  const june = { ...munich, start: utc("2024-06-21T19:30Z") };
  const dec = { ...munich, start: utc("2024-12-21T20:30Z") };
  assert.deepEqual(timeSpans(june).clock, [21 * 60 + 30, 22 * 60 + 15]);
  assert.equal(timeSpans(june), timeSpans(june)); // cached per item object
  const f = (extra) => ({ ...all, timeMode: "cover", ...extra });
  // "cover": started at or before the window's start, still under way at its end
  assert.ok(matchesFilter(june, f({ clockFrom: 21 * 60 + 30, clockTo: 22 * 60 + 15 }), "running")); // exactly
  assert.ok(matchesFilter(june, f({ clockFrom: 21 * 60 + 45, clockTo: 22 * 60 }), "running")); // inside
  assert.ok(matchesFilter(june, f({ clockFrom: 22 * 60, clockTo: 22 * 60 }), "running")); // under way at 22:00
  assert.ok(!matchesFilter(june, f({ clockFrom: 21 * 60, clockTo: 22 * 60 }), "running")); // started later
  assert.ok(!matchesFilter(june, f({ clockFrom: 22 * 60, clockTo: 23 * 60 }), "running")); // over earlier
  assert.ok(!matchesFilter(june, f({ clockTo: 22 * 60 }), "running")); // from 00:00: not under way then
  // the sun: in June the run spans sunset's end of dusk (21:58 CEST), in December it is all night
  const atDusk = f({ sunFrom: 0.78, sunTo: 0.78 }); // the moment it gets dark
  assert.ok(matchesFilter(june, atDusk, "running"));
  assert.ok(!matchesFilter(dec, atDusk, "running"));
  const deepNight = f({ sunFrom: 0.92, sunTo: 0.93 });
  assert.ok(matchesFilter(dec, deepNight, "running"));
  assert.ok(!matchesFilter(june, deepNight, "running")); // over before that
  assert.ok(!matchesFilter(dec, f({ sunFrom: 0.78, sunTo: 1.22 }), "running")); // not the whole night
  // no time (planned) or no place: out once the filter is on, in while it is off
  const planned = { ...munich, start: null, plan: true };
  assert.ok(!matchesFilter(planned, f({ clockFrom: 0, clockTo: 600 }), "running"));
  assert.ok(matchesFilter(planned, all, "running"));
  const nowhere = { kind: "activity", type: "running", start: utc("2024-06-21T10:00Z"), dur: 600 };
  assert.ok(!matchesFilter(nowhere, deepNight, "running"));
  assert.ok(matchesFilter(nowhere, f({ clockFrom: 12 * 60 + 2, clockTo: 12 * 60 + 8 }), "running"));
  // a tour over midnight (23:30-02:30 local) covers windows over midnight
  const late = { ...munich, start: utc("2024-06-21T21:30Z"), dur: 3 * 3600 };
  assert.ok(timeSpans(late).clock[1] > 1440);
  assert.ok(matchesFilter(late, f({ clockFrom: 23 * 60 + 45, clockTo: 26 * 60 }), "running"));
  assert.ok(matchesFilter(late, f({ clockFrom: 60, clockTo: 120 }), "running")); // 01:00-02:00, after midnight
  assert.ok(!matchesFilter(late, f({ clockFrom: 23 * 60, clockTo: 25 * 60 }), "running"));
  assert.ok(clockWindowMatch([30, 90], 40, 80, "cover"));
  assert.ok(!clockWindowMatch([30, 90], 20, 80, "cover"));
  assert.ok(clockWindowMatch([1400, 1500], 1420, 1480, "cover")); // over midnight
  assert.ok(clockWindowMatch([1400, 1500], 10, 50, "cover")); // the part after midnight
  assert.ok(clockWindowMatch([600, 700], 0, 1440, "cover")); // the whole day: the filter is off
  assert.equal(clockText(1500), "01:00");
  // the start point of the track is the place (no lon/lat on tracks)
  const tracked = { kind: "track", geom, start: utc("2024-06-21T12:00Z"), dur: 600 };
  assert.ok(timeSpans(tracked).sun);

  // the circular sun axis
  assert.ok(sunWindowMatch([0.75, 0.5], 0.8, 1.2, "cover"));
  assert.ok(!sunWindowMatch([0.85, 0.5], 0.8, 1.2, "cover"));
  assert.ok(sunWindowMatch([0.9, 0.2], 0.05, 0.1, "cover")); // after midnight
  assert.ok(sunWindowMatch([0.5, 0], 0.5, 0.5, "cover")); // a moment: the tour's own
  assert.ok(sunWindowMatch([0.5, 3], 0.1, 0.9, "cover")); // a tour over days covers anything

  // the three ways a tour sits in a window; the default is "touch" (a wider window finds more)
  assert.deepEqual(TIME_MODES, ["touch", "inside", "cover"]);
  const run = [8 * 60 + 30, 9 * 60 + 15]; // 08:30-09:15
  const nine = [9 * 60, 10 * 60]; // window 09:00-10:00
  assert.ok(clockWindowMatch(run, ...nine)); // under way at 9:00 - touches
  assert.ok(!clockWindowMatch(run, ...nine, "inside")); // started before 9
  assert.ok(!clockWindowMatch(run, ...nine, "cover")); // over before 10
  const short = [9 * 60 + 10, 9 * 60 + 50];
  assert.ok(clockWindowMatch(short, ...nine) && clockWindowMatch(short, ...nine, "inside"));
  assert.ok(!clockWindowMatch(short, ...nine, "cover"));
  const long = [8 * 60, 11 * 60];
  assert.ok(clockWindowMatch(long, ...nine) && clockWindowMatch(long, ...nine, "cover"));
  assert.ok(!clockWindowMatch(long, ...nine, "inside"));
  assert.ok(!clockWindowMatch([10 * 60 + 1, 11 * 60], ...nine)); // after the window
  assert.ok(!clockWindowMatch([7 * 60, 8 * 60 + 59], ...nine)); // before it
  assert.ok(clockWindowMatch([10 * 60, 11 * 60], ...nine)); // starts as it ends: touches
  // over midnight, both ways
  assert.ok(clockWindowMatch([1400, 1460], 10, 120)); // 23:20-00:20 touches 00:10-02:00
  assert.ok(clockWindowMatch([30, 60], 1380, 1500, "inside")); // 00:30-01:00 inside 23:00-01:00
  assert.ok(!clockWindowMatch([30, 90], 1380, 1500, "inside")); // ends 01:30
  // a moment: under way then for "touch" and "cover", nothing fits "inside" a moment
  assert.ok(clockWindowMatch(run, 540, 540) && clockWindowMatch(run, 540, 540, "cover"));
  assert.ok(!clockWindowMatch(run, 540, 540, "inside"));
  // the sun: by day = sunrise to sunset; a run around sunset touches it, but neither lies
  // inside nor covers it; a short one at noon lies inside
  assert.ok(sunWindowMatch([0.66, 0.05], 0.32, 0.68));
  assert.ok(!sunWindowMatch([0.66, 0.05], 0.32, 0.68, "inside"));
  assert.ok(!sunWindowMatch([0.66, 0.05], 0.32, 0.68, "cover"));
  assert.ok(sunWindowMatch([0.45, 0.1], 0.32, 0.68, "inside"));
  assert.ok(!sunWindowMatch([0.1, 0.1], 0.32, 0.68)); // all before dawn
  // matchesFilter passes the mode on (none = touch)
  const touchF = (extra) => ({ ...all, ...extra });
  assert.ok(matchesFilter(june, touchF({ clockFrom: 21 * 60, clockTo: 22 * 60 }), "running")); // 21:30-22:15
  assert.ok(!matchesFilter(june, touchF({ clockFrom: 21 * 60, clockTo: 22 * 60, timeMode: "inside" }), "running"));
  assert.ok(matchesFilter(dec, touchF({ sunFrom: 0.78, sunTo: 1.22 }), "running")); // at night

  // the strip of the detail view: colours and moments between two times
  const sunset = utc("2024-06-21T19:17Z");
  const strip = sunStrip(sunset - 3600, sunset + 2 * 3600, 48.14, 11.58);
  assert.equal(strip.stops[0].x, 0);
  assert.equal(strip.stops.at(-1).x, 1);
  for (let i = 1; i < strip.stops.length; i++) assert.ok(strip.stops[i].x >= strip.stops[i - 1].x);
  assert.equal(strip.stops[0].a, "day"); // an hour before sunset: day
  assert.equal(strip.stops.at(-1).a, "night");
  assert.deepEqual(strip.events.map((e) => e.key), ["sunset", "dusk"]);
  // stretches of one sky: day, twilight, night - end to end
  assert.deepEqual(strip.runs.map((r) => r.tone), ["day", "twilight", "night"]);
  assert.equal(strip.runs[0].from, 0);
  assert.equal(strip.runs.at(-1).to, 1);
  const noon = sunStrip(utc("2024-06-21T10:00Z"), utc("2024-06-21T12:00Z"), 48.14, 11.58);
  assert.deepEqual(noon.runs.map((r) => r.tone), ["day"]); // all day: one run (gets a sun)
  assert.deepEqual(skySymbols(noon.runs).map((m) => m.icon), ["light_mode", "light_mode", "light_mode"]);
  assert.deepEqual(skySymbols([{ from: 0, to: 0.5, tone: "day" }, { from: 0.5, to: 0.53, tone: "twilight" },
                               { from: 0.53, to: 1, tone: "night" }]).map((m) => m.tone), ["day", "night"]);
  assert.ok(Math.abs(strip.events[0].t - sunset) < 120 && Math.abs(strip.events[0].x - 1 / 3) < 0.02);
  assert.deepEqual(sunStrip(utc("2024-12-21T22:00Z"), utc("2024-12-21T23:00Z"), 48.14, 11.58).events, []);
  // midnight sun: no sunset to show
  assert.deepEqual(sunStrip(utc("2024-06-21T18:00Z"), utc("2024-06-22T06:00Z"), 69.65, 18.96).events, []);
  assert.equal(sunTone(0.5).a, "day");
  assert.equal(sunTone(0.5).b, "day");
  assert.equal(sunTone(0.25).a, "night");
  assert.equal(sunTone(0.25).b, "twilight");

  assert.equal(sunLabel(0.32), "Sonnenaufgang");
  assert.equal(sunLabel(1.68), "Sonnenuntergang");
  assert.equal(sunLabel(0.4), "Vormittag");
  assert.equal(sunLabel(0.9), "Nacht");
  assert.equal(clockText(390), "06:30");
  assert.equal(clockText(1440), "24:00");
}
console.log("ok");
