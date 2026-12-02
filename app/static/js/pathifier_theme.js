// Light / dark palette for what CSS cannot reach (ECharts, canvas, MapLibre paint). The CSS
// tokens live in app/ui/theme.py; dark mode is Quasar's `body--dark` (the user's choice:
// light, dark or the device's setting - which may change while a page is open).

export const LIGHT = {
  dark: false,
  surface: "#FFFFFF", ink: "#26241F", muted: "#6E685E", grid: "#EEE9E0", border: "#E6E0D6",
  accent: "#2F6B4F", accentFill: "rgba(47,107,79,.15)", strong: "#1f2937",
  // calendar: one-hue green ramp (light -> dark = more), empty days neutral
  ramp: ["#D5E8DB", "#9FCBAE", "#62A57E", "#357C56", "#1C4D34"], empty: "#ECE8DF", dot: "#357C56",
  muted2: "#C9C4B8",
};

export const DARK = {
  dark: true,
  surface: "#1F1D19", ink: "#ECE6DA", muted: "#A69E90", grid: "#2F2C27", border: "#36322C",
  accent: "#7DBE97", accentFill: "rgba(125,190,151,.18)", strong: "#ECE6DA",
  // on dark the ramp runs the other way: more = brighter
  ramp: ["#1F3A2B", "#2B5A40", "#3D7F5A", "#5BA57A", "#93D2AB"], empty: "#2A2723", dot: "#7DBE97",
  muted2: "#5E584F",
};

export function isDark() {
  return typeof document !== "undefined" && document.body.classList.contains("body--dark");
}

export function palette() {
  return isDark() ? DARK : LIGHT;
}

// cb(dark) whenever light/dark flips; returns the function that stops listening
export function onThemeChange(cb) {
  let last = isDark();
  const obs = new MutationObserver(() => {
    const now = isDark();
    if (now !== last) {
      last = now;
      cb(now);
    }
  });
  obs.observe(document.body, { attributes: true, attributeFilter: ["class"] });
  return () => obs.disconnect();
}

// A CSS gradient from sun stops ({x 0..1, a, b, f}, see SUN_GRADIENT / sunStrip in
// pathifier_data.js). The colours are the --pf-sun-* tokens: light and dark follow by themselves.
export function sunCss(stops) {
  const col = (s) => (s.a === s.b || s.f <= 0 ? `var(--pf-sun-${s.a})` : s.f >= 1 ? `var(--pf-sun-${s.b})`
    : `color-mix(in srgb, var(--pf-sun-${s.b}) ${(s.f * 100).toFixed(1)}%, var(--pf-sun-${s.a}))`);
  return `linear-gradient(90deg, ${stops.map((s) => `${col(s)} ${(s.x * 100).toFixed(2)}%`).join(", ")})`;
}
