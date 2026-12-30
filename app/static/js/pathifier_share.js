// A planned route as one picture to pass around (planner: "Teilen"): a PNG composed in the
// browser - the map is an offscreen copy of the planner's map (style from
// OverviewMap.shareStyle - the live map stays untouched), the elevation profile is the
// planner's own chart option for print. Landscape or portrait after the route's shape; always
// one picture (it grows taller rather than spilling over). Only the planner's numbers;
// estimates and OSM opening hours are marked as such.
import * as maplibregl from "/static/vendor/maplibre/maplibre-gl.mjs";
import { applyLayers } from "/static/js/pathifier_style.js";
import { GRADES, gradeClass, gradeProfile } from "/static/js/pathifier_sim.js";
import { LOCALE, tr } from "/static/js/pathifier_i18n.js";

const ACCENT = "#2F6B4F";
const STOP = "#B45309";
const INK = "#26241F";
const MUTED = "#6E685E";
const SOFT = "#F4F0E8";
const LINE = "#E6E0D6";
const CLOSED = "#B42318";
export const SCALE = 2; // device pixels per layout pixel
export const PROJECT_URL = "github.com/vailsen/pathifier";
const FONT = "Inter, system-ui, sans-serif";
// a figure's icon (weather): Material Icons ligature, coloured after what it shows
const ICON_TONES = { clear: "#E0A100", cloudy: "#7C8796", fog: "#9AA3AD", rain: "#2F6FB5", snow: "#5AA9D6", storm: "#5B5F97" };

// ------------------------------------------------------------------------------ geometry

function boundsOf(coords) {
  let w = Infinity, s = Infinity, e = -Infinity, n = -Infinity;
  for (const [x, y] of coords) {
    if (x < w) w = x;
    if (x > e) e = x;
    if (y < s) s = y;
    if (y > n) n = y;
  }
  return [w, s, e, n];
}

const mercY = (lat) => (Math.log(Math.tan(Math.PI / 4 + (lat * Math.PI) / 360)) * 180) / Math.PI;

// a route wider than tall (as the map draws it) gets a landscape picture
export function orientation(coords) {
  const [w, s, e, n] = boundsOf(coords);
  const h = mercY(n) - mercY(s);
  return (e - w) > 1.15 * Math.max(h, 1e-9) ? "landscape" : "portrait";
}

// a little extra around the route, so that the bounds of the explorer grid cover the picture
export function paddedBounds(coords, frac = 0.35) {
  const [w, s, e, n] = boundsOf(coords);
  const dx = Math.max(0.01, (e - w) * frac), dy = Math.max(0.01, (n - s) * frac);
  return [w - dx, s - dy, e + dx, n + dy];
}

// ------------------------------------------------------------------------------- layout

const STAT_H = 92, PROFILE_H = 190, BAND_H = 230, SURF_H = 44, GRADE_H = 30, ROW_H = 50, STOPS_HEAD = 40, NOTE_H = 42, FOOT_H = 64;
const GEAR_H = 40, PHOTO_H = 160, SKY_H = 84;
// day and night (the detail view's strip, light tokens of app/ui/theme.py --pf-sun-*)
const SKY = { night: [38, 52, 79], twilight: [239, 163, 94], day: [247, 227, 160] };
const SKY_INK = { night: "#E8ECF3", twilight: "#5B4417", day: "#5B4417" };

// Where everything goes, in layout pixels: {W, H, pad, map, stats, gear, photos, profile,
// grades, surfaces, stops, foot} (boxes {x, y, w[, h, cols]}; a box is null when that part is
// not there). opts: {stops: rows, gear: bool, photos: count, surfaces: bool, sky: bool, profile: bool (default
// true), stats: count (default 6; landscape 3 per row, portrait one row up to 6, else 4 per row)}.
// Portrait: map on top, everything else below it. Landscape: map left, a column on the right
// (figures, equipment, photos, surfaces, places to stop, credit) and the profile as a band
// across the bottom.
export function layoutFor(kind, opts = {}) {
  if (typeof opts === "number") opts = { stops: opts, surfaces: true }; // (older callers)
  const stopsH = opts.stops ? STOPS_HEAD + opts.stops * ROW_H + 12 : 0;
  const gearH = opts.gear ? GEAR_H : 0;
  const surfH = opts.surfaces ? SURF_H + 10 : 0;
  const hasProfile = opts.profile !== false;
  const nStats = opts.stats ?? 6;
  const skyH = opts.sky ? SKY_H : 0;
  if (kind === "landscape") {
    const W = 1600, mapW = 1060, pad = 32;
    const cx = mapW + pad, cw = W - mapW - 2 * pad;
    const photoH = opts.photos ? Math.round((cw - 2 * 10) / 3 * 0.75) + 14 : 0;
    const statRows = Math.max(1, Math.ceil(Math.min(nStats, 9) / 3));
    const colNeed = pad + STAT_H * statRows + 18 + gearH + photoH + surfH + stopsH + NOTE_H + FOOT_H + 8;
    const mapH = Math.max(700, colNeed);
    let y = pad;
    const stats = { x: cx, y, w: cw, cols: 3, max: 9 };
    y += STAT_H * statRows + 18;
    const gear = opts.gear ? { x: cx, y, w: cw } : null;
    y += gearH;
    const photos = opts.photos ? { x: cx, y, w: cw, h: photoH - 14, n: Math.min(3, opts.photos) } : null;
    y += photoH;
    const surfaces = opts.surfaces ? { x: cx, y, w: cw } : null;
    y += surfH;
    const profile = hasProfile ? { x: pad - 8, y: mapH + 18, w: W - 2 * pad + 16, h: BAND_H } : null;
    const grades = hasProfile ? { x: pad, y: profile.y + BAND_H + 4, w: W - 2 * pad } : null;
    // day and night: a band across the bottom, under the profile
    const below = hasProfile ? grades.y + GRADE_H + 6 : mapH + 18;
    const sky = opts.sky ? { x: pad, y: below, w: W - 2 * pad, h: SKY_H } : null;
    return {
      kind, W, H: opts.sky ? below + SKY_H + 8 : hasProfile ? grades.y + GRADE_H + 14 : mapH, pad,
      map: { x: 0, y: 0, w: mapW, h: mapH }, stats, gear, photos, surfaces,
      profile, grades, sky, stops: { x: cx, y, w: cw }, foot: { x: cx, y: mapH - FOOT_H, w: cw },
    };
  }
  const W = 1080, pad = 40, cw = W - 2 * pad;
  const photoH = opts.photos ? PHOTO_H + 14 : 0;
  const profH = hasProfile ? PROFILE_H + GRADE_H + 10 : 0;
  const statCols = nStats <= 6 ? Math.max(1, nStats) : 4;
  const statRows = nStats <= 6 ? 1 : 2;
  const below = 26 + STAT_H * statRows + 22 + gearH + profH + skyH + photoH + surfH + stopsH + NOTE_H + FOOT_H + 8;
  const mapH = Math.max(560, 1350 - below);
  let y = mapH + 26;
  const stats = { x: pad, y, w: cw, cols: statCols, max: statCols * statRows };
  y += STAT_H * statRows + 22;
  const gear = opts.gear ? { x: pad, y: y - 8, w: cw } : null;
  y += gearH;
  const profile = hasProfile ? { x: pad - 8, y, w: cw + 16, h: PROFILE_H } : null;
  const grades = hasProfile ? { x: pad, y: y + PROFILE_H + 4, w: cw } : null;
  y += profH;
  const sky = opts.sky ? { x: pad, y, w: cw, h: SKY_H } : null;
  y += skyH;
  const photos = opts.photos ? { x: pad, y, w: cw, h: PHOTO_H, n: Math.min(5, opts.photos) } : null;
  y += photoH;
  const surfaces = opts.surfaces ? { x: pad, y, w: cw } : null;
  y += surfH;
  const H = mapH + below;
  return {
    kind, W, H, pad, map: { x: 0, y: 0, w: W, h: mapH }, stats, gear, photos, profile, grades, sky, surfaces,
    stops: { x: pad, y, w: cw }, foot: { x: pad, y: H - FOOT_H, w: cw },
  };
}

// Day and night during the tour: the detail view's strip (skyInfo: stops, symbols, events,
// startX / endX in %, start / end times) - the tour's part full height, before and after thin
// and pale, start and end lines with their times above, sunrise / sunset below.
function drawSky(g, box, sky) {
  const top = box.y + 24, h = 30, { x, w } = box;
  const at = (pct) => x + (w * pct) / 100;
  const rgb = (s) => {
    const a = SKY[s.a], b = SKY[s.b], f = s.a === s.b ? 0 : s.f;
    return `rgb(${a.map((v, i) => Math.round(v + (b[i] - v) * f)).join(",")})`;
  };
  const grad = g.createLinearGradient(x, 0, x + w, 0);
  for (const s of sky.stops) grad.addColorStop(Math.min(1, Math.max(0, s.x)), rgb(s));
  g.save();
  roundRect(g, x, top, w, h, 8);
  g.clip();
  g.fillStyle = grad;
  g.fillRect(x, top, w, h);
  // before the start / after the end: thinner and paler
  g.fillStyle = "#ffffff";
  for (const [a, b] of [[x, at(sky.startX)], [at(sky.endX), x + w]]) {
    g.fillRect(a, top, b - a, 8);
    g.fillRect(a, top + h - 8, b - a, 8);
    g.globalAlpha = 0.4;
    g.fillRect(a, top + 8, b - a, h - 16);
    g.globalAlpha = 1;
  }
  g.restore();
  g.textBaseline = "middle";
  g.textAlign = "center";
  g.font = `22px "Material Icons"`;
  for (const m of sky.symbols || []) {
    g.fillStyle = SKY_INK[m.tone];
    g.fillText(m.icon, x + w * m.x, top + h / 2 + 1);
  }
  // sunrise, sunset, twilight: dashed lines, times below
  for (const e of sky.events || []) {
    const ex = at(e.x);
    g.save();
    g.strokeStyle = "rgba(38,36,31,0.55)";
    g.setLineDash([4, 3]);
    g.lineWidth = 1.5;
    g.beginPath();
    g.moveTo(ex, top);
    g.lineTo(ex, top + h);
    g.stroke();
    g.restore();
    if (!e.shown) continue;
    g.fillStyle = MUTED;
    const label = e.text;
    g.font = `400 14px ${FONT}`;
    const tw = g.measureText(label).width + 20;
    const lx = Math.min(x + w - tw, Math.max(x, ex - tw / 2));
    g.textAlign = "left";
    g.font = `16px "Material Icons"`;
    g.fillText(e.icon, lx, top + h + 14);
    g.font = `400 14px ${FONT}`;
    g.fillText(label, lx + 20, top + h + 14);
    g.textAlign = "center";
  }
  // start / end: solid lines from above the strip, their times next to them
  g.font = `600 15px ${FONT}`;
  for (const m of sky.marks || []) {
    const mx = at(m.x);
    g.fillStyle = INK;
    g.fillRect(mx - 1.25, box.y + 2, 2.5, top + h - box.y - 2);
    const text = `${m.label} ${m.text}`;
    g.textAlign = m.side === "after" ? "left" : "right";
    g.fillText(text, mx + (m.side === "after" ? 7 : -7), box.y + 11);
  }
  g.textAlign = "left";
}

// -------------------------------------------------------------------------------- the map

function arrowImage() {
  const size = 32;
  const c = document.createElement("canvas");
  c.width = c.height = size;
  const g = c.getContext("2d");
  g.strokeStyle = "#ffffff";
  g.lineWidth = 4.5;
  g.lineCap = "round";
  g.lineJoin = "round";
  g.beginPath();
  g.moveTo(11, 8);
  g.lineTo(21, 16);
  g.lineTo(11, 24);
  g.stroke();
  return g.getImageData(0, 0, size, size);
}

function plainText(html) {
  const doc = new DOMParser().parseFromString(`<body>${html}</body>`, "text/html");
  return (doc.body.textContent || "").replace(/\s+/g, " ").trim();
}

function attributionOf(style) {
  const used = new Set(style.layers.filter((l) => l.source && l.layout?.visibility !== "none").map((l) => l.source));
  const parts = [];
  for (const id of used) {
    const a = style.sources[id]?.attribution;
    if (a) for (const p of plainText(a).split(/\s*[|,]\s*(?=©)/)) if (p && !parts.includes(p)) parts.push(p);
  }
  return parts.join(" · ");
}

function circle(g, x, y, r, fill, ring, ringW) {
  g.beginPath();
  g.arc(x, y, r, 0, Math.PI * 2);
  g.fillStyle = fill;
  g.fill();
  if (ringW) {
    g.lineWidth = ringW;
    g.strokeStyle = ring;
    g.stroke();
  }
}

// a scale bar: a round length that fills ~120-240 px
function scaleBar(g, map, x, y, k) {
  const lat = map.getCenter().lat;
  const mpp = (40075016.686 * Math.cos((lat * Math.PI) / 180)) / (512 * 2 ** map.getZoom()); // m per css px
  const steps = [100, 200, 500, 1000, 2000, 5000, 10000, 20000, 50000];
  const m = [...steps].reverse().find((s) => s / mpp <= 200) || steps[0]; // 100-200 px
  const px = (m / mpp) * k;
  const label = m >= 1000 ? `${m / 1000} km` : `${m} m`;
  g.fillStyle = "rgba(255,255,255,0.85)";
  roundRect(g, x - 8 * k, y - 24 * k, px + 16 * k, 34 * k, 6 * k);
  g.fill();
  g.fillStyle = INK;
  g.fillRect(x, y, px, 3 * k);
  g.fillRect(x, y - 5 * k, 2 * k, 8 * k);
  g.fillRect(x + px - 2 * k, y - 5 * k, 2 * k, 8 * k);
  g.font = `600 ${12 * k}px ${FONT}`;
  g.textAlign = "left";
  g.textBaseline = "alphabetic";
  g.fillText(label, x, y - 8 * k);
}

// The map as a canvas (box.w x box.h layout px, SCALE device px each): route with white
// casing and direction chevrons, numbered waypoints, start and destination, scale bar and
// attribution. pad: the margins the fit keeps free (the title sits on top of the map).
// points: [{lon, lat, kind: start|end|via|stop, n}]
// layers/config: the map look ({base, relief, contours}) as on the map (pathifier_style.applyLayers)
export async function renderMap(style, { coords, points, box, pad, layers = null, config = null, timeoutMs = 30000 }) {
  const container = document.createElement("div");
  container.style.cssText = `position:fixed;left:-${box.w + 4000}px;top:0;width:${box.w}px;height:${box.h}px;pointer-events:none;`;
  document.body.appendChild(container);
  const [w, s, e, n] = boundsOf(coords);
  const map = new maplibregl.Map({
    container, style, interactive: false, attributionControl: false, fadeDuration: 0,
    pixelRatio: SCALE, canvasContextAttributes: { preserveDrawingBuffer: true },
    bounds: [[w, s], [e, n]], fitBoundsOptions: { padding: pad, maxZoom: 16 },
  });
  try {
    await new Promise((resolve, reject) => {
      const t = setTimeout(() => reject(new Error(tr("Karte lädt nicht"))), timeoutMs);
      map.once("load", () => { clearTimeout(t); resolve(); });
    });
    if (layers) {
      try {
        await applyLayers(map, config, layers); // satellite, relief, contour lines
      } catch (e) {
        console.warn("Map look for the picture incomplete", e);
      }
    }
    map.addImage("pf-share-arrow", arrowImage(), { pixelRatio: 2 });
    map.addSource("share-route", { type: "geojson", data: { type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: coords } } });
    map.addLayer({ id: "share-casing", type: "line", source: "share-route", layout: { "line-cap": "round", "line-join": "round" },
                   paint: { "line-color": "#ffffff", "line-width": 10, "line-opacity": 0.95 } });
    map.addLayer({ id: "share-line", type: "line", source: "share-route", layout: { "line-cap": "round", "line-join": "round" },
                   paint: { "line-color": ACCENT, "line-width": 5.5 } });
    map.addLayer({ id: "share-arrows", type: "symbol", source: "share-route",
                   layout: { "symbol-placement": "line", "symbol-spacing": 140, "icon-image": "pf-share-arrow", "icon-size": 0.85,
                             "icon-allow-overlap": true, "icon-ignore-placement": true, "icon-rotation-alignment": "map" } });
    await new Promise((resolve) => {
      const done = () => { clearTimeout(t); resolve(); };
      const t = setTimeout(done, timeoutMs);
      map.once("idle", done);
    });
    const src = map.getCanvas();
    const out = document.createElement("canvas");
    out.width = src.width;
    out.height = src.height;
    const g = out.getContext("2d");
    const k = SCALE;
    g.drawImage(src, 0, 0);
    for (const p of points) {
      const xy = map.project([p.lon, p.lat]);
      const x = xy.x * k, y = xy.y * k;
      g.textAlign = "center";
      g.textBaseline = "middle";
      if (p.kind === "via" || p.kind === "stop") {
        circle(g, x, y, 12 * k, p.kind === "stop" ? STOP : ACCENT, "#ffffff", 2.5 * k);
        g.fillStyle = "#ffffff";
        g.font = `700 ${12.5 * k}px ${FONT}`;
        g.fillText(String(p.n), x, y + 0.5 * k);
      } else {
        circle(g, x, y, 16 * k, p.kind === "end" ? INK : ACCENT, "#ffffff", 3 * k);
        g.fillStyle = "#ffffff";
        g.font = `${19 * k}px "Material Icons"`;
        g.fillText(p.kind === "start" ? "play_arrow" : "flag", x + (p.kind === "start" ? 1 * k : 0), y + 1 * k);
      }
    }
    scaleBar(g, map, 22 * k, out.height - 22 * k, k);
    const text = attributionOf(map.getStyle());
    if (text) {
      g.font = `${10 * k}px ${FONT}`;
      const tw = Math.min(out.width * 0.6, g.measureText(text).width);
      g.fillStyle = "rgba(255,255,255,0.8)";
      g.fillRect(out.width - tw - 14 * k, out.height - 18 * k, tw + 14 * k, 18 * k);
      g.fillStyle = "#3b3a36";
      g.textAlign = "right";
      g.textBaseline = "middle";
      g.fillText(text, out.width - 7 * k, out.height - 9 * k, out.width * 0.6);
    }
    return out;
  } finally {
    map.remove();
    container.remove();
  }
}

// ----------------------------------------------------------------------------- drawing

function roundRect(g, x, y, w, h, r) {
  g.beginPath();
  g.roundRect(x, y, w, h, r);
}

// text cut to a width with "…"
function fit(g, text, width) {
  if (g.measureText(text).width <= width) return text;
  let t = text;
  while (t.length > 1 && g.measureText(`${t}…`).width > width) t = t.slice(0, -1);
  return `${t.trimEnd()}…`;
}

// words onto at most `lines` lines
function wrap(g, text, width, lines) {
  const words = text.split(/\s+/);
  const out = [];
  let cur = "";
  for (const w of words) {
    const next = cur ? `${cur} ${w}` : w;
    if (g.measureText(next).width <= width || !cur) cur = next;
    else {
      out.push(cur);
      cur = w;
    }
  }
  if (cur) out.push(cur);
  if (out.length > lines) {
    const rest = out.slice(lines - 1).join(" ");
    out.length = lines - 1;
    out.push(fit(g, rest, width));
  }
  return out;
}

const loadImage = (src) => new Promise((resolve, reject) => {
  const img = new Image();
  img.onload = () => resolve(img);
  img.onerror = () => reject(new Error(tr("Bild nicht ladbar")));
  img.src = src;
});

// data: {title, kicker, when, stats: [{label, value, note}], surfaces: [{label, color, pct}],
//        stops: [{n, name, kind, km, after, clock, open, hours}], notes: [text], created,
//        grades: [{label, color, pct}] (most common first), profile: url | null}; layout from layoutFor, mapCanvas from renderMap
export async function compose(layout, mapCanvas, data) {
  await Promise.all([
    document.fonts.load(`700 40px Inter`), document.fonts.load(`600 20px Inter`), document.fonts.load(`400 16px Inter`),
    document.fonts.load(`28px "Material Icons"`),
  ]).catch(() => {});
  const [profile, icon, photos, gearIcons] = await Promise.all([
    data.profile ? loadImage(data.profile) : null,
    loadImage("/static/pwa/icon-192.png").catch(() => null),
    Promise.all((layout.photos ? (data.photos || []).slice(0, layout.photos.n) : []).map((u) => loadImage(u).catch(() => null))),
    Promise.all((data.gear || []).map((g) => loadImage(`/static/icons/gear-${g.icon}.svg`).catch(() => null))),
  ]);
  const k = SCALE;
  const out = document.createElement("canvas");
  out.width = layout.W * k;
  out.height = layout.H * k;
  const g = out.getContext("2d");
  g.scale(k, k);
  g.fillStyle = "#ffffff";
  g.fillRect(0, 0, layout.W, layout.H);
  const M = layout.map;
  g.drawImage(mapCanvas, M.x, M.y, M.w, M.h);

  // title on the map: a soft dark veil from the top
  const veilH = layout.kind === "landscape" ? 230 : 250;
  const veil = g.createLinearGradient(0, M.y, 0, M.y + veilH);
  veil.addColorStop(0, "rgba(20,24,20,0.72)");
  veil.addColorStop(0.6, "rgba(20,24,20,0.35)");
  veil.addColorStop(1, "rgba(20,24,20,0)");
  g.fillStyle = veil;
  g.fillRect(M.x, M.y, M.w, veilH);
  const tx = M.x + layout.pad;
  let ty = M.y + layout.pad + 4;
  g.textBaseline = "top";
  g.textAlign = "left";
  g.fillStyle = "#BFE3CC";
  g.font = `600 15px ${FONT}`;
  g.letterSpacing = "2px";
  g.fillText(data.kicker.toUpperCase(), tx, ty);
  g.letterSpacing = "0px";
  ty += 28;
  g.fillStyle = "#ffffff";
  g.font = `700 ${layout.kind === "landscape" ? 46 : 50}px ${FONT}`;
  g.shadowColor = "rgba(0,0,0,0.35)";
  g.shadowBlur = 12;
  for (const line of wrap(g, data.title, M.w - 2 * layout.pad, 2)) {
    g.fillText(line, tx, ty);
    ty += layout.kind === "landscape" ? 54 : 58;
  }
  if (data.when) {
    g.font = `500 19px ${FONT}`;
    g.fillStyle = "rgba(255,255,255,0.92)";
    g.fillText(data.when, tx, ty + 2);
  }
  g.shadowBlur = 0;
  g.shadowColor = "transparent";

  // figures: a soft band, one cell each
  {
    const { x: px, y, w: pw, cols } = layout.stats;
    const stats = data.stats.slice(0, layout.stats.max ?? data.stats.length);
    const rows = Math.ceil(stats.length / cols);
    const cw = pw / cols;
    g.fillStyle = SOFT;
    roundRect(g, px, y, pw, STAT_H * rows, 16);
    g.fill();
    stats.forEach((s, i) => {
      const cx = px + (i % cols) * cw + 18, cy = y + Math.floor(i / cols) * STAT_H;
      if (i % cols) {
        g.strokeStyle = LINE;
        g.lineWidth = 1;
        g.beginPath();
        g.moveTo(px + (i % cols) * cw, cy + 16);
        g.lineTo(px + (i % cols) * cw, cy + STAT_H - 16);
        g.stroke();
      }
      g.textAlign = "left";
      g.textBaseline = "top";
      g.fillStyle = MUTED;
      g.font = `500 14px ${FONT}`;
      g.fillText(fit(g, s.label, cw - 24), cx, cy + 16);
      // an icon in front of the value (weather)
      let vx = cx;
      const full = cols > 5 ? 25 : 28;
      if (s.icon) {
        g.font = `${full + 2}px "Material Icons"`;
        g.fillStyle = ICON_TONES[s.tone] || MUTED;
        g.fillText(s.icon, cx, cy + 35);
        vx += full + 8;
      }
      g.fillStyle = INK;
      // the value whole: a smaller font before it is cut
      const room = cw - 24 - (vx - cx);
      let size = full;
      g.font = `600 ${size}px ${FONT}`;
      while (size > 17 && g.measureText(s.value).width > room) g.font = `600 ${--size}px ${FONT}`;
      g.fillText(fit(g, s.value, room), vx, cy + 36 + (full - size) * 0.7);
      if (s.note) {
        g.fillStyle = MUTED;
        g.font = `400 12px ${FONT}`;
        g.fillText(fit(g, s.note, cw - 24), cx, cy + 70);
      }
    });
  }

  // equipment (Garmin): icon, name, what it is
  if (layout.gear && data.gear?.length) {
    let x = layout.gear.x;
    const y = layout.gear.y + GEAR_H / 2;
    g.textBaseline = "middle";
    g.textAlign = "left";
    const right = layout.gear.x + layout.gear.w;
    data.gear.forEach((piece, i) => {
      g.font = `600 16px ${FONT}`;
      const need = 32 + g.measureText(piece.name).width;
      if (x + need > right) return; // no room for more
      if (gearIcons[i]) g.drawImage(gearIcons[i], x, y - 13, 26, 26);
      x += 32;
      g.fillStyle = INK;
      g.font = `600 16px ${FONT}`;
      g.fillText(piece.name, x, y);
      x += g.measureText(piece.name).width + 8;
      g.fillStyle = MUTED;
      g.font = `400 13px ${FONT}`;
      if (x + g.measureText(piece.label).width <= right) g.fillText(piece.label, x, y + 1);
      x += g.measureText(piece.label).width + 26;
    });
  }
  // photos of the tour: a row of rounded pictures, cut to fill
  if (layout.photos && photos.some(Boolean)) {
    const shown = photos.filter(Boolean);
    const { x: px0, y: py, w: pw0, h: ph } = layout.photos;
    const gap = 10, w = (pw0 - gap * (shown.length - 1)) / shown.length;
    shown.forEach((img, i) => {
      const x = px0 + i * (w + gap);
      const scale = Math.max(w / img.width, ph / img.height);
      const sw = w / scale, sh = ph / scale;
      g.save();
      roundRect(g, x, py, w, ph, 12);
      g.clip();
      g.drawImage(img, (img.width - sw) / 2, (img.height - sh) / 2, sw, sh, x, py, w, ph);
      g.restore();
    });
  }

  if (profile && layout.profile) {
    const b = layout.profile;
    g.drawImage(profile, b.x, b.y, b.w, b.h);
  }
  // the profile's colours: grade classes with their share of the route
  if (layout.grades && data.grades?.length) {
    const { x: gx, y, w } = layout.grades;
    let x = gx;
    g.font = `400 13px ${FONT}`;
    g.textBaseline = "middle";
    g.textAlign = "left";
    g.fillStyle = MUTED;
    g.fillText(tr("Steigung:"), x, y + 10);
    x += g.measureText(tr("Steigung:")).width + 10;
    for (const s of data.grades) {
      const label = `${s.label} (${s.pct} %)`;
      const lw = 16 + g.measureText(label).width + 14;
      if (x + lw > gx + w) break; // no room for more (the rarest come last)
      g.fillStyle = s.color;
      roundRect(g, x, y + 4, 11, 11, 2);
      g.fill();
      g.fillStyle = MUTED;
      g.fillText(label, x + 16, y + 10);
      x += lw;
    }
  }
  if (layout.sky && data.sky) drawSky(g, layout.sky, data.sky);
  if (layout.surfaces && data.surfaces?.length) {
    const { x: sx, y, w: sw } = layout.surfaces;
    let x = sx;
    g.save();
    roundRect(g, sx, y, sw, 8, 4);
    g.clip();
    for (const s of data.surfaces) {
      const w = (sw * s.pct) / 100;
      g.fillStyle = s.color;
      g.fillRect(x, y, w + 1, 8);
      x += w;
    }
    g.restore();
    x = sx;
    g.font = `400 14px ${FONT}`;
    g.textBaseline = "middle";
    g.textAlign = "left";
    for (const s of data.surfaces) {
      const label = `${s.label} ${s.pct} %`;
      const lw = 16 + g.measureText(label).width + 18;
      if (x + lw - 18 > sx + sw) break;
      g.fillStyle = s.color;
      roundRect(g, x, y + 21, 11, 11, 2);
      g.fill();
      g.fillStyle = MUTED;
      g.fillText(label, x + 16, y + 27);
      x += lw;
    }
  }

  if (data.stops?.length) {
    const { x: px, w: pw } = layout.stops;
    let y = layout.stops.y;
    g.textAlign = "left";
    g.textBaseline = "top";
    g.fillStyle = INK;
    g.font = `600 19px ${FONT}`;
    g.fillText(tr("Einkehr unterwegs"), px, y + 6);
    y += STOPS_HEAD;
    const right = px + pw;
    data.stops.forEach((s, i) => {
      if (i % 2 === 0) {
        g.fillStyle = SOFT;
        roundRect(g, px, y, pw, ROW_H - 4, 10);
        g.fill();
      }
      const mid = y + (ROW_H - 4) / 2;
      circle(g, px + 22, mid, 13, STOP);
      g.fillStyle = "#ffffff";
      g.font = `700 13px ${FONT}`;
      g.textAlign = "center";
      g.textBaseline = "middle";
      g.fillText(String(s.n), px + 22, mid + 0.5);
      // the right side: km · after the start · clock (+ open then)
      g.textAlign = "right";
      g.font = `600 16px ${FONT}`;
      g.fillStyle = INK;
      const when = s.clock || tr`nach ${s.after}`;
      g.fillText(when, right - 14, s.open == null ? mid : mid - 8);
      if (s.open != null) {
        g.font = `600 12px ${FONT}`;
        g.fillStyle = s.open ? ACCENT : CLOSED;
        g.fillText(s.open ? tr("geöffnet") : tr("bei Ankunft zu"), right - 14, mid + 11);
      }
      const whenW = Math.max(100, g.measureText(when).width + 20);
      g.font = `400 14px ${FONT}`;
      g.fillStyle = MUTED;
      const meta = s.clock ? tr`km ${s.km} · nach ${s.after}` : `km ${s.km}`;
      g.fillText(meta, right - 14 - whenW, mid);
      const metaW = g.measureText(meta).width;
      // the left side: name, kind and opening hours
      g.textAlign = "left";
      const nameW = right - 14 - whenW - metaW - 20 - (px + 46);
      g.fillStyle = INK;
      g.font = `600 16px ${FONT}`;
      g.fillText(fit(g, s.name, nameW), px + 46, mid - 9);
      g.fillStyle = MUTED;
      g.font = `400 12.5px ${FONT}`;
      g.fillText(fit(g, [s.kind, s.hours].filter(Boolean).join(" · "), nameW), px + 46, mid + 10);
      y += ROW_H;
    });
  }

  // notes and credit
  const { x: px, y: footY, w: pw } = layout.foot;
  g.textAlign = "left";
  g.textBaseline = "middle";
  g.font = `400 12.5px ${FONT}`;
  g.fillStyle = MUTED;
  const notes = wrap(g, data.notes.join(" · "), pw, 2);
  notes.forEach((line, i) => g.fillText(line, px, footY - NOTE_H / 2 + 4 - (notes.length - 1 - i) * 17));
  g.strokeStyle = LINE;
  g.lineWidth = 1;
  g.beginPath();
  g.moveTo(px, footY + 6);
  g.lineTo(px + pw, footY + 6);
  g.stroke();
  const fy = footY + FOOT_H / 2 + 3;
  let fx = px;
  if (icon) {
    g.save();
    roundRect(g, fx, fy - 14, 28, 28, 7);
    g.clip();
    g.drawImage(icon, fx, fy - 14, 28, 28);
    g.restore();
    fx += 38;
  }
  g.fillStyle = INK;
  g.font = `600 15px ${FONT}`;
  g.fillText(tr("Erstellt mit Pathifier"), fx, fy - 8);
  g.fillStyle = MUTED;
  g.font = `400 13px ${FONT}`;
  g.fillText(PROJECT_URL, fx, fy + 10);
  g.textAlign = "right";
  g.fillText(data.created, px + pw, fy);
  return out;
}

// ------------------------------------------------------------------- recorded tours

// A map's style for the picture: everything of the page's own (tour line, photos, cursor,
// simulation, segment hints) taken out - the picture draws the route itself. No 3D.
export function baseStyle(map, own = /^(track|photos|cursor|ends|segment|known|sim|seg-|pf-)/) {
  const style = map.getStyle();
  delete style.terrain;
  delete style.sky;
  style.projection = { type: "mercator" };
  style.layers = style.layers.filter((l) => !own.test(l.id));
  return style;
}

// the tour's elevation profile (streams {dist, ele, lat, lon}) as samples with grade
export function profileOf(streams) {
  if (!streams?.ele?.some((v) => v != null)) return [];
  return gradeProfile(streams, { maxSamples: 500 });
}

// how much of the route climbs/descends how steeply (most common first)
export function gradeShares(prof) {
  if (prof.length < 2) return [];
  const m = new Array(GRADES.length).fill(0);
  for (let i = 1; i < prof.length; i++) m[gradeClass(prof[i].grade)] += prof[i].d - prof[i - 1].d;
  const total = prof[prof.length - 1].d - prof[0].d || 1;
  return GRADES.map((gr, k) => ({ label: gr.label, color: gr.color, pct: Math.round((m[k] / total) * 100) }))
    .filter((x) => x.pct > 0).sort((a, b) => b.pct - a.pct);
}

// The profile for the picture: area per grade class (the planner's look), white, as a data URL.
// echarts: the loaded ECharts (window.echarts); w x h layout px.
export function profileImage(echarts, prof, w, h) {
  const box = document.createElement("div");
  box.style.cssText = `position:fixed;left:-${w + 4000}px;top:0;width:${w}px;height:${h}px;`;
  document.body.appendChild(box);
  const chart = echarts.init(box, null, { renderer: "canvas", devicePixelRatio: SCALE, width: w, height: h });
  try {
    const cls = prof.map((p) => gradeClass(p.grade));
    const used = new Set(cls);
    const eles = prof.map((p) => p.ele);
    const lo = Math.min(...eles), hi = Math.max(...eles), pad = Math.max(5, (hi - lo) * 0.1);
    const km = prof[prof.length - 1].d / 1000;
    const nf = new Intl.NumberFormat(LOCALE, { maximumFractionDigits: 1 });
    chart.setOption({
      animation: false, backgroundColor: "#ffffff", textStyle: { fontFamily: "Inter, sans-serif" },
      grid: { left: 58, right: 18, top: 12, bottom: 30 },
      xAxis: { type: "value", min: 0, max: km, splitLine: { show: false },
               axisLabel: { color: MUTED, fontSize: 13, formatter: (v) => `${nf.format(v)} km` } },
      yAxis: { type: "value", min: Math.floor(lo - pad), max: Math.ceil(hi + pad),
               axisLabel: { color: MUTED, fontSize: 13, formatter: (v) => `${Math.round(v)} m` },
               splitLine: { lineStyle: { color: "#EEE9E0" } } },
      series: GRADES.map((gr, k) => ({
        type: "line", showSymbol: false, connectNulls: false, z: 2,
        lineStyle: { width: 2, color: gr.color }, itemStyle: { color: gr.color }, areaStyle: { color: gr.color, opacity: 0.55 },
        data: prof.map((p, i) => [p.d / 1000, cls[i] === k || (i > 0 && cls[i - 1] === k) ? p.ele : null]),
      })).filter((_, k) => used.has(k)),
    }, true);
    return chart.getDataURL({ type: "png", pixelRatio: SCALE, backgroundColor: "#ffffff" });
  } finally {
    chart.dispose();
    box.remove();
  }
}

export const toBlob = (canvas) => new Promise((resolve, reject) => {
  canvas.toBlob((b) => (b ? resolve(b) : reject(new Error(tr("Bild nicht erzeugt")))), "image/png");
});

// a file name from the title: "Rund um den Hohberg" -> "Rund-um-den-Hohberg.png"
export function fileName(title) {
  const base = (title || "Route").replace(/ß/g, "ss").normalize("NFKD").replace(/[̀-ͯ]/g, "")
    .replace(/[^A-Za-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 60);
  return `${base || "Route"}.png`;
}

export function download(blob, name) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 60000);
}

const asFile = (blob, name) => new File([blob], name, { type: "image/png" });

// the system's share sheet (phones), if it takes image files
export function canShareFile(blob, name) {
  try {
    return !!navigator.canShare?.({ files: [asFile(blob, name)] });
  } catch (e) {
    return false;
  }
}

export async function shareFile(blob, name, title) {
  await navigator.share({ files: [asFile(blob, name)], title });
}

export const canCopy = () => typeof window.ClipboardItem === "function" && !!navigator.clipboard?.write;

export async function copyImage(blob) {
  await navigator.clipboard.write([new window.ClipboardItem({ "image/png": blob })]);
}
