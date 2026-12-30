// OSM opening_hours, the common part of it: rules "Mo-Fr 11:00-14:00,17:00-22:00; Sa,Su 10:00-22:00;
// Mo off", months ("Apr-Oct ..."), "24/7", times past midnight ("18:00-02:00"), open ends ("17:00+").
// Later rules override earlier ones for their days (as in the spec). Anything else (holidays,
// day-of-month dates, sunrise, comments only) makes the whole text unknown: null, never "closed".
// Pure (no DOM), tests: tests/js/hours_test.mjs.

import { LANG } from "/static/js/pathifier_i18n.js";

const DAYS = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

function range(list, from, to) {
  const out = new Set();
  const a = list.indexOf(from), b = list.indexOf(to);
  if (a < 0 || b < 0) return null;
  for (let i = a; ; i = (i + 1) % list.length) { out.add(i); if (i === b) break; }
  return out;
}

// "Mo-Fr,Su" -> Set of day indexes (0 = Monday); "PH" alone -> "holiday" (unknown to us)
function selector(text, list) {
  const out = new Set();
  for (const part of text.split(",")) {
    const [a, b] = part.split("-").map((x) => x.trim());
    if (!b) {
      const i = list.indexOf(a);
      if (i < 0) return null;
      out.add(i);
    } else {
      const r = range(list, a, b);
      if (!r) return null;
      r.forEach((i) => out.add(i));
    }
  }
  return out;
}

const toMin = (t) => {
  const m = /^(\d{1,2}):(\d{2})$/.exec(t);
  return m ? Number(m[1]) * 60 + Number(m[2]) : null;
};

function spans(text) {
  const out = [];
  for (const part of text.split(",")) {
    const p = part.trim();
    const plus = /^(\d{1,2}:\d{2})\+$/.exec(p);
    if (plus) { out.push([toMin(plus[1]), 24 * 60]); continue; }
    const [a, b] = p.split("-").map((x) => x.trim());
    const s = toMin(a), e = toMin(b || "");
    if (s == null || e == null) return null;
    out.push([s, e === 0 ? 24 * 60 : e]); // "-24:00" / "-00:00": until midnight
  }
  return out;
}

const MONTH_RE = new RegExp(`^((?:${MONTHS.join("|")})(?:-(?:${MONTHS.join("|")}))?(?:,(?:${MONTHS.join("|")})(?:-(?:${MONTHS.join("|")}))?)*)\\s+`);
const DAY_RE = new RegExp(`^((?:${DAYS.join("|")}|PH)(?:-(?:${DAYS.join("|")}))?(?:,(?:${DAYS.join("|")}|PH)(?:-(?:${DAYS.join("|")}))?)*)(?:\\s+|$)`);

// [{months, days, spans, off, holiday}] or null (not understood)
export function parseHours(text) {
  if (typeof text !== "string" || !text.trim()) return null;
  const rules = [];
  for (let raw of text.replace(/"[^"]*"/g, "").split(/;|\|\|/)) {
    raw = raw.trim();
    if (!raw) continue;
    if (raw === "24/7") { rules.push({ months: null, days: null, spans: [[0, 24 * 60]], off: false }); continue; }
    const rule = { months: null, days: null, spans: [], off: false, holiday: false };
    let rest = raw;
    const m = MONTH_RE.exec(rest);
    if (m) {
      rule.months = selector(m[1], MONTHS);
      if (!rule.months) return null;
      rest = rest.slice(m[0].length);
    }
    const d = DAY_RE.exec(rest);
    if (d) {
      const parts = d[1].split(",").filter((x) => x !== "PH");
      if (parts.length < d[1].split(",").length && !parts.length) rule.holiday = true; // PH only
      rule.days = parts.length ? selector(parts.join(","), DAYS) : new Set();
      if (!rule.days) return null;
      rest = rest.slice(d[0].length);
    }
    rest = rest.trim();
    if (/^(off|closed)$/i.test(rest)) rule.off = true;
    else if (rest === "24/7") rule.spans = [[0, 24 * 60]];
    else {
      rule.spans = spans(rest);
      if (!rule.spans) return null;
    }
    if (!rule.holiday) rules.push(rule); // public holidays: we cannot know them
  }
  return rules.length ? rules : null;
}

const dayOf = (date) => (date.getDay() + 6) % 7;

function ruleFor(rules, month, day) {
  let found = null;
  for (const r of rules) {
    if (r.months && !r.months.has(month)) continue;
    if (r.days && !r.days.has(day)) continue;
    found = r; // later rules override earlier ones for their days
  }
  return found;
}

// true (open) / false (closed) / null (unknown) at `date` (local time)
export function openAt(text, date) {
  const rules = typeof text === "string" ? parseHours(text) : text;
  if (!rules) return null;
  const min = date.getHours() * 60 + date.getMinutes();
  const today = ruleFor(rules, date.getMonth(), dayOf(date));
  if (today && !today.off && today.spans.some(([s, e]) => (e > s ? min >= s && min < e : min >= s))) return true;
  // still open from the evening before (a span past midnight)
  const prev = new Date(date.getTime() - 24 * 3600 * 1000);
  const yesterday = ruleFor(rules, prev.getMonth(), dayOf(prev));
  if (yesterday && !yesterday.off && yesterday.spans.some(([s, e]) => e < s && min < e)) return true;
  return false;
}

// open at some time between `from` and `to` (checked every `stepMin` minutes)
export function openWithin(text, from, to, stepMin = 15) {
  const rules = parseHours(text);
  if (!rules) return null;
  for (let t = from.getTime(); t <= to.getTime(); t += stepMin * 60000) if (openAt(rules, new Date(t))) return true;
  return false;
}

// the OSM text for people: day names, "off" -> "Ruhetag", a little air ("Mo,Tu" -> "Mo, Di")
const DAY_NAMES = LANG === "de"
  ? { Mo: "Mo", Tu: "Di", We: "Mi", Th: "Do", Fr: "Fr", Sa: "Sa", Su: "So", PH: "Feiertag" }
  : { PH: "public holidays" }; // OSM's own abbreviations are English
const MONTH_NAMES = LANG === "de" ? { Mar: "Mär", May: "Mai", Oct: "Okt", Dec: "Dez" } : {};
export function hoursText(text) {
  if (typeof text !== "string") return "";
  return text
    .replace(/\b(Mo|Tu|We|Th|Fr|Sa|Su|PH)\b/g, (d) => DAY_NAMES[d] ?? d)
    .replace(/\b(Mar|May|Oct|Dec)\b/g, (m) => MONTH_NAMES[m] ?? m)
    .replace(/\b(off|closed)\b/gi, LANG === "de" ? "Ruhetag" : "closed")
    .replace(/\s*;\s*/g, "; ")
    .replace(/,(?=\S)/g, ", ")
    .replace(/(\d)-(\d)/g, "$1–$2");
}
