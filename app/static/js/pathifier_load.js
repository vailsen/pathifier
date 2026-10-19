// Training load from Garmin's activity summaries (/api/garmin/activities): pure helpers for the
// dashboard's load widget (tests: tests/js/load_test.mjs).

// heart rate zones 1-5, an ordinal scale (checked for colour blindness, like the type palette)
export const ZONE_COLORS = ["#D9D4CA", "#9DC3EC", "#2A78D6", "#F2A33A", "#B3261E"];

// what a session trained, after Garmin's "load focus" (its training effect label) plus strength
export const EFFECTS = [
  { key: "easy", label: "Locker", hint: "Erholung, Grundlage", color: "#7FB3E6" },
  { key: "aerobic", label: "Intensiv aerob", hint: "Tempo, Schwelle, VO2max", color: "#1F5F99" },
  { key: "anaerobic", label: "Anaerob", hint: "Anaerobe Kapazität, Sprint", color: "#EB6834" },
  { key: "strength", label: "Kraft", hint: "Krafttraining", color: "#5C3A21" },
  { key: "none", label: "Ohne Angabe", hint: "kein Trainingseffekt von Garmin", color: "#C9C3B8" },
];
const LABEL_EFFECT = {
  RECOVERY: "easy", BASE: "easy", AEROBIC_BASE: "easy",
  TEMPO: "aerobic", LACTATE_THRESHOLD: "aerobic", THRESHOLD: "aerobic", VO2MAX: "aerobic",
  ANAEROBIC_CAPACITY: "anaerobic", ANAEROBIC: "anaerobic", SPEED: "anaerobic", SPRINT: "anaerobic",
  ANAEROBIC_SPEED: "anaerobic",
};

export function effectOf(a) {
  if (a.type === "strength") return "strength";
  const e = LABEL_EFFECT[String(a.label || "").toUpperCase()];
  if (e) return e;
  // no label (older watches): from the training effect values themselves
  if (a.tean != null && a.tean >= 2) return "anaerobic";
  if (a.tea != null && a.tea >= 3) return "aerobic";
  if (a.tea != null && a.tea > 0) return "easy";
  return "none";
}

// Edwards' TRIMP: minutes in zone x zone number - the fallback when Garmin has no load value
export function edwards(zones) {
  if (!zones || !zones.length) return null;
  const v = zones.reduce((sum, s, i) => sum + ((s || 0) / 60) * (i + 1), 0);
  return v > 0 ? v : null;
}

export function loadOf(a) {
  return a.load ?? edwards(a.zones);
}

const DAY_MS = 86400000;

// local midnight of a timestamp (s) -> ms; weeks start on Monday
export function dayStart(ts) {
  const d = new Date(ts * 1000);
  return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
}

export function weekStart(ts) {
  const d = new Date(dayStart(ts));
  d.setDate(d.getDate() - ((d.getDay() + 6) % 7));
  return d.getTime();
}

export function monthStart(ts) {
  const d = new Date(ts * 1000);
  return new Date(d.getFullYear(), d.getMonth(), 1).getTime();
}

// gap-free bucket starts (ms) from the bucket of `from` to the one of `to` (both in s)
export function buckets(from, to, grain) {
  const out = [];
  if (grain === "month") {
    const d = new Date(monthStart(from));
    const end = monthStart(to);
    while (d.getTime() <= end) {
      out.push(d.getTime());
      d.setMonth(d.getMonth() + 1);
    }
  } else {
    const d = new Date(weekStart(from));
    const end = weekStart(to);
    while (d.getTime() <= end) {
      out.push(d.getTime());
      d.setDate(d.getDate() + 7);
    }
  }
  return out;
}

// load per local day (ms -> sum)
export function dailyLoads(rows) {
  const days = new Map();
  for (const a of rows) {
    const v = loadOf(a);
    if (a.start == null || v == null) continue;
    const k = dayStart(a.start);
    days.set(k, (days.get(k) || 0) + v);
  }
  return days;
}

function sumDays(days, endDay, n) {
  let s = 0;
  for (let i = 0; i < n; i++) {
    const d = new Date(endDay);
    d.setDate(d.getDate() - i);
    s += days.get(d.getTime()) || 0;
  }
  return s;
}

// acute (7 days) vs chronic (28 days, as a weekly average) load up to the day `at` (ms)
export function acuteChronic(days, at) {
  const end = dayStart(at / 1000);
  const acute = sumDays(days, end, 7);
  const chronic = sumDays(days, end, 28) / 4;
  return { acute, chronic, ratio: chronic > 0 ? acute / chronic : null };
}

// how the ratio reads (the usual bands of the acute:chronic workload ratio)
export function ratioStatus(ratio) {
  if (ratio == null) return { key: "none", text: "noch zu wenig Verlauf" };
  if (ratio < 0.8) return { key: "low", text: "weniger als gewohnt" };
  if (ratio <= 1.3) return { key: "ok", text: "im Gleichgewicht" };
  if (ratio <= 1.5) return { key: "high", text: "steigt schnell" };
  return { key: "risk", text: "zu schnell – Verletzungsrisiko" };
}

// weekday (Mon = 0) x hour of day: how often (and how long) training starts there
export function punchCard(rows) {
  const cells = Array.from({ length: 7 }, () => Array.from({ length: 24 }, () => ({ n: 0, h: 0 })));
  for (const it of rows) {
    if (it.start == null) continue;
    const d = new Date(it.start * 1000);
    const c = cells[(d.getDay() + 6) % 7][d.getHours()];
    c.n++;
    c.h += (it.moving ?? it.dur ?? 0) / 3600;
  }
  return cells;
}

export { DAY_MS };
