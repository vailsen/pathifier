// OSM opening_hours subset (app/static/js/pathifier_hours.js)
import assert from "node:assert/strict";
import { hoursText, openAt, openWithin, parseHours } from "../../app/static/js/pathifier_hours.js";

// 2026-06-17 is a Wednesday, 2026-06-20 a Saturday, 2026-01-14 a Wednesday
const at = (iso) => new Date(iso);
const wed = (t) => at(`2026-06-17T${t}:00`);
const sat = (t) => at(`2026-06-20T${t}:00`);

assert.equal(openAt("24/7", wed("03:00")), true);
assert.equal(openAt("Mo-Fr 11:00-14:00,17:00-22:00", wed("12:00")), true);
assert.equal(openAt("Mo-Fr 11:00-14:00,17:00-22:00", wed("15:00")), false);
assert.equal(openAt("Mo-Fr 11:00-14:00,17:00-22:00", sat("12:00")), false);
// later rules override earlier ones for their days
assert.equal(openAt("Mo-Su 10:00-22:00; We off", wed("12:00")), false);
assert.equal(openAt("Mo-Su 10:00-22:00; We off", sat("12:00")), true);
assert.equal(openAt("We-Su 11:30-14:00,17:30-22:00; Mo,Tu off", wed("18:00")), true);
// wrapping weekday range, past midnight, open end
assert.equal(openAt("Fr-Mo 18:00-02:00", at("2026-06-21T01:00:00")), true); // Sunday 1:00, from Saturday
assert.equal(openAt("Fr-Mo 18:00-02:00", wed("01:00")), false); // Tuesday evening was closed
assert.equal(openAt("Sa 17:00+", sat("23:30")), true);
// months (a Besen open in spring and autumn)
assert.equal(openAt("Mar-May,Sep-Nov Fr-Su 15:00-23:00", sat("16:00")), false); // June
assert.equal(openAt("Mar-May,Sep-Nov Fr-Su 15:00-23:00", at("2026-10-17T16:00:00")), true);
// not understood: unknown, never closed
assert.equal(openAt("sunrise-sunset", wed("12:00")), null);
assert.equal(openAt("", wed("12:00")), null);
assert.equal(openAt("Mo-Fr 12:00-14:00; PH off", wed("13:00")), true); // holidays left out
assert.equal(parseHours("Jan 06 off"), null);
assert.equal(openAt('Mo-Fr 11:00-22:00 "nur bei schönem Wetter"', wed("12:00")), true);
// within a window
assert.equal(openWithin("Mo-Fr 17:00-22:00", wed("10:00"), wed("16:30")), false);
assert.equal(openWithin("Mo-Fr 17:00-22:00", wed("10:00"), wed("17:30")), true);
assert.equal(openWithin("kaputt", wed("10:00"), wed("17:30")), null);
// for people
assert.equal(hoursText("We-Su 11:30-14:00,17:30-22:00; Mo,Tu off"), "Mi-So 11:30–14:00, 17:30–22:00; Mo, Di Ruhetag");
assert.equal(hoursText("Mar-May Sa 10:00-18:00"), "Mär-Mai Sa 10:00–18:00");
console.log("hours ok");
