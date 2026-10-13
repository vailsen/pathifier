// Garmin health values for the dashboard widgets: period windows, aggregation per day / week /
// month, key figures. The payload holds one array per metric, index = days since `start`
// (null where there is no value). Pure functions, tested in tests/js/wellness_test.mjs.

export const DAY_MS = 86400000;

export function parseDay(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  return Date.UTC(y, m - 1, d);
}

export function isoDay(ms) {
  return new Date(ms).toISOString().slice(0, 10);
}

export const RANGES = [
  { value: "30", label: "30 Tage", days: 30 },
  { value: "90", label: "90 Tage", days: 90 },
  { value: "365", label: "1 Jahr", days: 365 },
  { value: "all", label: "Alles", days: Infinity },
];

// indices [from, to] of the period ending with the last day of data
export function windowFor(data, range) {
  const to = data.days - 1;
  const n = RANGES.find((r) => r.value === range)?.days ?? 90;
  return { from: Math.max(0, n === Infinity ? 0 : to - n + 1), to };
}

// day points for short periods, weekly / monthly means for long ones (fewer, calmer points)
export function grainFor(days) {
  return days <= 120 ? "day" : days <= 800 ? "week" : "month";
}

function bucketStart(ms, grain) {
  if (grain === "day") return ms;
  const d = new Date(ms);
  if (grain === "month") return Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), 1);
  return ms - ((d.getUTCDay() + 6) % 7) * DAY_MS; // Monday
}

// [[ms, value], ...] for the days with a value in [from, to]; per bucket the mean
export function points(values, startMs, from, to, grain = "day") {
  const out = [];
  if (!values) return out;
  let key = null, sum = 0, n = 0;
  for (let i = from; i <= to; i++) {
    const v = values[i];
    if (v == null) continue;
    const b = bucketStart(startMs + i * DAY_MS, grain);
    if (b !== key) {
      if (n) out.push([key, sum / n]);
      key = b; sum = 0; n = 0;
    }
    sum += v; n++;
  }
  if (n) out.push([key, sum / n]);
  return out;
}

// the latest value in [from, to]: {v, i} or null
export function lastValue(values, from, to) {
  for (let i = to; values && i >= from; i--) if (values[i] != null) return { v: values[i], i };
  return null;
}

export function firstValue(values, from, to) {
  for (let i = from; values && i <= to; i++) if (values[i] != null) return { v: values[i], i };
  return null;
}

export function mean(values, from, to) {
  let sum = 0, n = 0;
  for (let i = from; values && i <= to; i++) {
    if (values[i] != null) { sum += values[i]; n++; }
  }
  return n ? sum / n : null;
}

// share of the days with steps that reached the goal (null without goals)
export function goalShare(steps, goals, from, to) {
  let n = 0, hit = 0;
  for (let i = from; steps && goals && i <= to; i++) {
    if (steps[i] == null || goals[i] == null) continue;
    n++;
    if (steps[i] >= goals[i]) hit++;
  }
  return n ? hit / n : null;
}

// does any of the metrics have a value in [from, to]?
export function hasValues(series, metrics, from, to) {
  return metrics.some((m) => firstValue(series[m], from, to) != null);
}

// trailing moving average over `days` days: the mean of the values present in the window,
// from the series' first to its last value (null elsewhere and where the window is empty)
export function movingAverage(values, days) {
  const n = values?.length ?? 0;
  const out = new Array(n).fill(null);
  let first = 0, last = n - 1;
  while (first < n && values[first] == null) first++;
  while (last >= first && values[last] == null) last--;
  if (first > last) return out;
  const sum = new Float64Array(n + 1), cnt = new Uint32Array(n + 1);
  for (let i = 0; i < n; i++) {
    const v = values[i];
    sum[i + 1] = sum[i] + (v ?? 0);
    cnt[i + 1] = cnt[i] + (v == null ? 0 : 1);
  }
  for (let i = first; i <= last; i++) {
    const a = Math.max(0, i - days + 1), c = cnt[i + 1] - cnt[a];
    if (c) out[i] = (sum[i + 1] - sum[a]) / c;
  }
  return out;
}

export const SMOOTH_MONTHS = [1, 2, 3, 6, 12];

export function monthsToDays(months) {
  return Math.round(months * 30.44);
}
