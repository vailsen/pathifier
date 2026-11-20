// A planned route as a designed PDF to pass around (planner: "Teilen"). Everything happens in
// the browser: the map is an offscreen copy of the planner's map (style from
// OverviewMap.shareStyle - the live map stays untouched), the elevation profile is the
// planner's own chart option for print, the page is laid out with jsPDF (vendored, loaded on
// demand) in Inter (TTF, loaded on demand). Numbers and times are the planner's - estimated
// times and OSM opening hours are marked as such on the page.
import * as maplibregl from "/static/vendor/maplibre/maplibre-gl.mjs";
import { loadScript } from "/static/js/pathifier_style.js";

const ACCENT = "#2F6B4F";
const STOP = "#B45309";
const INK = "#26241F";
const MUTED = "#6E685E";
const SOFT = "#F4F0E8"; // the app's warm neutral
const LINE = "#E6E0D6";

const PAGE_W = 210, PAGE_H = 297, MARGIN = 14;
const CONTENT_W = PAGE_W - 2 * MARGIN;
const MAP_CSS_W = 900; // css px across the map: labels read ~7 pt on paper
const MAP_RATIO = 2.5; // device pixels per css px (~310 dpi)

// ------------------------------------------------------------------------------- the map

const rgb = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));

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

// the visible text of an attribution (sources carry HTML links)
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

// a little extra around the route, so that the bounds of the explorer grid cover the picture
export function paddedBounds(coords, frac = 0.25) {
  const [w, s, e, n] = boundsOf(coords);
  const dx = Math.max(0.005, (e - w) * frac), dy = Math.max(0.005, (n - s) * frac);
  return [w - dx, s - dy, e + dx, n + dy];
}

function circle(g, x, y, r, fill, ring = "#ffffff", ringW = 0) {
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

// The map as a JPEG: the route (white casing, direction chevrons), numbered waypoints, start
// and destination, rounded corners. points: [{lon, lat, kind: start|end|startend|via|stop, n}]
export async function renderMap(style, { coords, points, widthMm, heightMm, timeoutMs = 30000 }) {
  const cssW = MAP_CSS_W, cssH = Math.round((MAP_CSS_W * heightMm) / widthMm);
  const box = document.createElement("div");
  box.style.cssText = `position:fixed;left:-${cssW + 4000}px;top:0;width:${cssW}px;height:${cssH}px;pointer-events:none;`;
  document.body.appendChild(box);
  const [w, s, e, n] = boundsOf(coords);
  const map = new maplibregl.Map({
    container: box, style, interactive: false, attributionControl: false, fadeDuration: 0,
    pixelRatio: MAP_RATIO, canvasContextAttributes: { preserveDrawingBuffer: true },
    bounds: [[w, s], [e, n]], fitBoundsOptions: { padding: { top: 70, bottom: 60, left: 60, right: 60 }, maxZoom: 16 },
  });
  try {
    await new Promise((resolve, reject) => {
      map.once("load", resolve);
      map.once("error", (ev) => { if (!map.loaded()) reject(ev.error || new Error("Karte nicht ladbar")); });
      setTimeout(() => reject(new Error("Karte lädt nicht")), timeoutMs);
    });
    map.addImage("pf-share-arrow", arrowImage(), { pixelRatio: 2 });
    map.addSource("share-route", { type: "geojson", data: { type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: coords } } });
    map.addLayer({ id: "share-casing", type: "line", source: "share-route", layout: { "line-cap": "round", "line-join": "round" },
                   paint: { "line-color": "#ffffff", "line-width": 9, "line-opacity": 0.95 } });
    map.addLayer({ id: "share-line", type: "line", source: "share-route", layout: { "line-cap": "round", "line-join": "round" },
                   paint: { "line-color": ACCENT, "line-width": 5 } });
    map.addLayer({ id: "share-arrows", type: "symbol", source: "share-route",
                   layout: { "symbol-placement": "line", "symbol-spacing": 110, "icon-image": "pf-share-arrow", "icon-size": 0.62,
                             "icon-allow-overlap": true, "icon-ignore-placement": true, "icon-rotation-alignment": "map" } });
    // all tiles there (or as many as come within the time)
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
    const k = MAP_RATIO;
    const radius = 14 * k;
    g.fillStyle = "#ffffff"; // JPEG has no transparency: the rounded corners white like the page
    g.fillRect(0, 0, out.width, out.height);
    g.save();
    g.beginPath();
    g.roundRect(0, 0, out.width, out.height, radius);
    g.clip();
    g.drawImage(src, 0, 0);
    // markers: on top of the picture, in the page's font (no glyphs needed from the map style)
    for (const p of points) {
      const xy = map.project([p.lon, p.lat]);
      const x = xy.x * k, y = xy.y * k;
      if (p.kind === "via" || p.kind === "stop") {
        circle(g, x, y, 11 * k, p.kind === "stop" ? STOP : ACCENT, "#ffffff", 2.5 * k);
        g.fillStyle = "#ffffff";
        g.font = `600 ${12 * k}px Inter, sans-serif`;
        g.textAlign = "center";
        g.textBaseline = "middle";
        g.fillText(String(p.n), x, y + 0.5 * k);
      } else {
        const end = p.kind === "end";
        circle(g, x, y, 14 * k, end ? INK : ACCENT, "#ffffff", 3 * k);
        g.fillStyle = "#ffffff";
        g.font = `${17 * k}px "Material Icons"`;
        g.textAlign = "center";
        g.textBaseline = "middle";
        g.fillText(p.kind === "start" ? "play_arrow" : "flag", x + (p.kind === "start" ? 1 * k : 0), y + 1 * k);
      }
    }
    // attribution, as on every map
    const text = attributionOf(map.getStyle());
    if (text) {
      g.font = `${9 * k}px Inter, sans-serif`;
      const tw = Math.min(out.width - 16 * k, g.measureText(text).width);
      g.fillStyle = "rgba(255,255,255,0.8)";
      g.fillRect(out.width - tw - 12 * k, out.height - 16 * k, tw + 12 * k, 16 * k);
      g.fillStyle = "#3b3a36";
      g.textAlign = "right";
      g.textBaseline = "middle";
      g.fillText(text, out.width - 6 * k, out.height - 8 * k, out.width - 16 * k);
    }
    g.restore();
    return { url: out.toDataURL("image/jpeg", 0.88), attribution: text, heightMm };
  } finally {
    map.remove();
    box.remove();
  }
}

// --------------------------------------------------------------------------------- fonts

const FONTS = [["Inter_400Regular.ttf", "Inter"], ["Inter_600SemiBold.ttf", "InterSemi"], ["Inter_700Bold.ttf", "InterBold"]];
let fontData = null;

function base64(buf) {
  const bytes = new Uint8Array(buf);
  let s = "";
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  return btoa(s);
}

async function loadFonts() {
  fontData ??= Promise.all(FONTS.map(async ([file]) => {
    const res = await fetch(`/static/fonts/ttf/${file}`);
    if (!res.ok) throw new Error(`Schrift fehlt (${res.status})`);
    return base64(await res.arrayBuffer());
  })).catch((e) => { fontData = null; throw e; });
  return fontData;
}

// -------------------------------------------------------------------------------- the PDF

const STAT_H = 17, ROW_H = 8.4, FOOT_H = 12, PROFILE_ASPECT = 1000 / 250;
const titleLines = (title) => (title.length > 34 ? 2 : 1); // Inter Bold 25 pt: ~36 characters a line

// the map's height on the page: what the rest leaves on page one (95-150 mm), worked out
// before the map is drawn so that the picture has the right shape
export function mapHeight({ title, when, profile, surfaces, stops }) {
  let y = MARGIN + 2 + 6 + titleLines(title) * 25 * 0.3528 * 1.1 + 1 + (when ? 11 * 0.3528 + 3 : 0) + 3 + STAT_H + 5;
  const below = (profile ? CONTENT_W / PROFILE_ASPECT + 9 : 0) + (surfaces ? 9 : 0) + (stops ? 9 + 7 + stops * ROW_H + 4 : 0);
  const room = PAGE_H - MARGIN - FOOT_H - y - below - 5;
  return Math.round(Math.max(95, Math.min(150, room)));
}

// data: {title, kicker, when, stats: [{label, value, note}], map: {url, attribution},
//        profile: {url, aspect} | null, surfaces: [{label, color, pct}], stops: [{n, name, kind,
//        km, after, clock, open, hours}], notes: [text], created}
export async function buildPdf(data) {
  const [jspdf, fonts] = await Promise.all([loadScript("/static/vendor/jspdf/jspdf.umd.min.js", "jspdf"), loadFonts()]);
  const doc = new jspdf.jsPDF({ unit: "mm", format: "a4", compress: true });
  FONTS.forEach(([file, name], i) => {
    doc.addFileToVFS(file, fonts[i]);
    doc.addFont(file, name, "normal");
  });
  doc.setProperties({ title: data.title, creator: "Pathifier" });
  const font = (name, size, color = INK) => {
    doc.setFont(name, "normal");
    doc.setFontSize(size);
    doc.setTextColor(...rgb(color));
  };
  const fill = (hex) => doc.setFillColor(...rgb(hex));
  const pt = (size) => size * 0.3528; // pt -> mm

  // ---- head: kicker, title, date
  let y = MARGIN + 2;
  doc.setCharSpace(0.35);
  font("InterSemi", 8.5, ACCENT);
  doc.text(data.kicker.toUpperCase(), MARGIN, y + pt(8.5));
  doc.setCharSpace(0);
  y += 6;
  font("InterBold", 25);
  const title = doc.splitTextToSize(data.title, CONTENT_W).slice(0, 2);
  doc.text(title, MARGIN, y + pt(25) * 0.8, { lineHeightFactor: 1.1 });
  y += title.length * pt(25) * 1.1 + 1;
  if (data.when) {
    font("Inter", 11, MUTED);
    doc.text(data.when, MARGIN, y + pt(11));
    y += pt(11) + 3;
  }
  y += 3;

  // ---- key figures: one soft band, values large
  const statH = STAT_H;
  fill(SOFT);
  doc.roundedRect(MARGIN, y, CONTENT_W, statH, 3, 3, "F");
  const cell = CONTENT_W / data.stats.length;
  data.stats.forEach((s, i) => {
    const x = MARGIN + i * cell + 5;
    font("Inter", 7.5, MUTED);
    doc.text(s.label, x, y + 5.6);
    font("InterSemi", 14.5);
    doc.text(s.value, x, y + 12.4);
    if (s.note) {
      font("Inter", 6.5, MUTED);
      doc.text(s.note, x, y + 15.4);
    }
    if (i) {
      doc.setDrawColor(...rgb(LINE));
      doc.setLineWidth(0.25);
      doc.line(MARGIN + i * cell, y + 3.5, MARGIN + i * cell, y + statH - 3.5);
    }
  });
  y += statH + 5;

  // ---- the map (its height from mapHeight), then profile, surfaces, stops
  const profH = data.profile ? CONTENT_W / data.profile.aspect : 0;
  const surfH = data.surfaces.length ? 9 : 0;
  const rowH = ROW_H, footH = FOOT_H;
  const mapH = data.map.heightMm;
  doc.addImage(data.map.url, "JPEG", MARGIN, y, CONTENT_W, mapH, "map", "NONE");
  doc.setDrawColor(...rgb(LINE));
  doc.setLineWidth(0.3);
  doc.roundedRect(MARGIN, y, CONTENT_W, mapH, 1.55, 1.55, "S");
  y += mapH + 6;

  const section = (text) => {
    font("InterSemi", 11);
    doc.text(text, MARGIN, y + pt(11));
    y += 5.5;
  };
  const footer = () => {
    const fy = PAGE_H - MARGIN + 2;
    doc.setDrawColor(...rgb(LINE));
    doc.setLineWidth(0.25);
    doc.line(MARGIN, fy - 7.5, PAGE_W - MARGIN, fy - 7.5);
    font("Inter", 6.8, MUTED);
    doc.text(doc.splitTextToSize(data.notes.join(" · "), CONTENT_W - 30), MARGIN, fy - 4);
    font("InterSemi", 8, ACCENT);
    doc.text("Pathifier", PAGE_W - MARGIN, fy - 4, { align: "right" });
    font("Inter", 6.8, MUTED);
    doc.text(data.created, PAGE_W - MARGIN, fy - 0.8, { align: "right" });
  };
  const ensure = (h) => {
    if (y + h <= PAGE_H - MARGIN - footH) return;
    footer();
    doc.addPage();
    y = MARGIN;
  };

  // ---- elevation profile
  if (data.profile) {
    ensure(profH + 9);
    section("Höhenprofil");
    doc.addImage(data.profile.url, "PNG", MARGIN, y, CONTENT_W, profH, "profile", "FAST");
    y += profH + 3;
  }
  // ---- surfaces: one bar, a legend under it
  if (data.surfaces.length) {
    ensure(surfH);
    let x = MARGIN;
    for (const s of data.surfaces) {
      const w = (CONTENT_W * s.pct) / 100;
      fill(s.color);
      doc.rect(x, y, w, 1.8, "F");
      x += w;
    }
    x = MARGIN;
    font("Inter", 7.5, MUTED);
    for (const s of data.surfaces) {
      fill(s.color);
      doc.rect(x, y + 3.6, 2.2, 2.2, "F");
      const label = `${s.label} ${s.pct} %`;
      doc.text(label, x + 3.2, y + 5.5);
      x += 3.2 + doc.getTextWidth(label) + 5;
    }
    y += surfH;
  }
  // ---- places to stop
  if (data.stops.length) {
    y += 4;
    ensure(9 + 7 + rowH);
    section("Einkehr unterwegs");
    const cols = { n: MARGIN + 1, name: MARGIN + 9, km: MARGIN + 110, after: MARGIN + 128, clock: MARGIN + 150 };
    const hasClock = data.stops.some((s) => s.clock);
    font("Inter", 7.5, MUTED);
    doc.text("Ort", cols.name, y + 3);
    doc.text("km", cols.km, y + 3);
    doc.text("nach Start", cols.after, y + 3);
    if (hasClock) doc.text("ca. Uhrzeit", cols.clock, y + 3);
    y += 5;
    data.stops.forEach((s, i) => {
      ensure(rowH);
      if (i % 2 === 0) {
        fill(SOFT);
        doc.roundedRect(MARGIN, y, CONTENT_W, rowH, 1.5, 1.5, "F");
      }
      fill(STOP);
      doc.circle(cols.n + 2.4, y + rowH / 2, 2.4, "F");
      font("InterSemi", 7.5, "#ffffff");
      doc.text(String(s.n), cols.n + 2.4, y + rowH / 2 + 0.95, { align: "center" });
      font("InterSemi", 9.5);
      const name = doc.splitTextToSize(s.name, cols.km - cols.name - 4)[0];
      doc.text(name, cols.name, y + 3.6);
      font("Inter", 7, MUTED);
      const sub = [s.kind, s.hours].filter(Boolean).join(" · ");
      doc.text(doc.splitTextToSize(sub, cols.km - cols.name - 4)[0] || "", cols.name, y + 6.9);
      font("Inter", 9.5);
      doc.text(s.km, cols.km, y + 5.2);
      doc.text(s.after, cols.after, y + 5.2);
      if (s.clock) {
        doc.text(s.clock, cols.clock, y + (s.open == null ? 5.2 : 3.9));
        // at arrival, by the OSM hours (unknown: nothing said)
        if (s.open != null) {
          font("InterSemi", 6.8, s.open ? ACCENT : "#B42318");
          doc.text(s.open ? "geöffnet" : "laut Angabe geschlossen", cols.clock, y + 7.1);
        }
      }
      y += rowH;
    });
  }
  footer();
  return doc.output("blob");
}

// a file name from the title: "Rund um den Hohberg" -> "Rund-um-den-Hohberg.pdf"
export function fileName(title) {
  const base = (title || "Route").normalize("NFKD").replace(/[̀-ͯ]/g, "").replace(/ß/g, "ss")
    .replace(/[^A-Za-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 60);
  return `${base || "Route"}.pdf`;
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

// the system's share sheet (phones), if it takes PDF files
export function canShareFile(blob, name) {
  try {
    return !!navigator.canShare?.({ files: [new File([blob], name, { type: "application/pdf" })] });
  } catch (e) {
    return false;
  }
}

export async function shareFile(blob, name, title) {
  await navigator.share({ files: [new File([blob], name, { type: "application/pdf" })], title });
}
