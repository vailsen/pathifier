// Photo markers shared by the overview and the detail map: a photo is a round tiny
// thumbnail, a cluster a small stack of two of its photos with the count. Thumbnails
// (/api/immich/mini, ~3 KB, cached by browser and server) load only for markers MapLibre
// actually places, a few at a time; until then a grey disc with a camera.
const RATIO = 2;
const thumbs = new Map(); // photo id -> Promise<ImageBitmap | null>
const thumbQueue = [];
let thumbsLoading = 0;

function loadThumb(id) {
  if (!thumbs.has(id)) {
    thumbs.set(id, new Promise((resolve) => {
      thumbQueue.push({ id, resolve });
      pumpThumbs();
    }));
    if (thumbs.size > 800) thumbs.delete(thumbs.keys().next().value);
  }
  return thumbs.get(id);
}

function pumpThumbs() {
  while (thumbsLoading < 4 && thumbQueue.length) {
    const { id, resolve } = thumbQueue.shift();
    thumbsLoading++;
    fetch(`/api/immich/mini/${id}`, { credentials: "same-origin" })
      .then((r) => (r.ok ? r.blob() : null))
      .then((blob) => (blob ? createImageBitmap(blob) : null))
      .catch(() => null)
      .then((bitmap) => {
        thumbsLoading--;
        resolve(bitmap);
        pumpThumbs();
      });
  }
}

// one round photo: white ring, soft shadow, the thumbnail (or a camera on grey)
function drawPhotoDisc(ctx, cx, cy, r, bitmap) {
  ctx.save();
  ctx.shadowColor = "rgba(31, 41, 55, 0.35)";
  ctx.shadowBlur = 3 * RATIO;
  ctx.shadowOffsetY = RATIO;
  ctx.beginPath();
  ctx.arc(cx, cy, r, 0, Math.PI * 2);
  ctx.fillStyle = "#ffffff";
  ctx.fill();
  ctx.restore();
  const inner = r - 2.5 * RATIO;
  ctx.save();
  ctx.beginPath();
  ctx.arc(cx, cy, inner, 0, Math.PI * 2);
  ctx.clip();
  if (bitmap) {
    ctx.drawImage(bitmap, cx - inner, cy - inner, inner * 2, inner * 2);
  } else {
    ctx.fillStyle = "#dcd8cf";
    ctx.fill();
    ctx.fillStyle = "#57534e";
    ctx.font = `${Math.round(inner * 1.1)}px "Material Icons"`;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText("photo_camera", cx, cy + RATIO);
  }
  ctx.restore();
}

function canvasOf(w, h) {
  const canvas = document.createElement("canvas");
  canvas.width = w * RATIO;
  canvas.height = h * RATIO;
  return [canvas, canvas.getContext("2d")];
}

function photoImage(bitmap) {
  const [canvas, ctx] = canvasOf(44, 44);
  drawPhotoDisc(ctx, 22 * RATIO, 22 * RATIO, 18 * RATIO, bitmap);
  return { image: ctx.getImageData(0, 0, canvas.width, canvas.height), pixelRatio: RATIO };
}

// a cluster: two photos stacked (a third ring behind from 3 photos on) and the count
function clusterImage(front, back, label, three) {
  const [canvas, ctx] = canvasOf(64, 56);
  if (three) drawPhotoDisc(ctx, 18 * RATIO, 18 * RATIO, 14 * RATIO, null);
  drawPhotoDisc(ctx, 24 * RATIO, 24 * RATIO, 17 * RATIO, back);
  drawPhotoDisc(ctx, 34 * RATIO, 30 * RATIO, 20 * RATIO, front);
  ctx.font = `600 ${11 * RATIO}px Inter, system-ui, sans-serif`;
  const w = Math.max(20 * RATIO, ctx.measureText(label).width + 10 * RATIO), h = 17 * RATIO;
  const x = canvas.width - w - RATIO, y = canvas.height - h - RATIO;
  ctx.beginPath();
  ctx.roundRect(x, y, w, h, h / 2);
  ctx.fillStyle = "#1f2937";
  ctx.fill();
  ctx.lineWidth = 1.5 * RATIO;
  ctx.strokeStyle = "#ffffff";
  ctx.stroke();
  ctx.fillStyle = "#ffffff";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(label, x + w / 2, y + h / 2 + RATIO / 2);
  return { image: ctx.getImageData(0, 0, canvas.width, canvas.height), pixelRatio: RATIO };
}

// For "styleimagemissing": a placeholder for "pth-<id>" (photo) or "pcl-<a>-<b>-<count>"
// (cluster) right away - MapLibre needs it in the same tick - and the thumbnails later via
// onReady({id, data}). Returns false if the id is not a photo marker or already there.
export function ensurePhotoImage(map, id, onReady) {
  if (map.hasImage(id)) return false;
  // the map may be gone when a thumbnail arrives (e.g. its dialog was closed): hasImage throws
  const alive = () => { try { return map.hasImage(id); } catch (e) { return false; } };
  if (id.startsWith("pth-")) {
    const { image, pixelRatio } = photoImage(null);
    map.addImage(id, image, { pixelRatio });
    loadThumb(Number(id.slice(4))).then((bitmap) => {
      if (bitmap && alive()) onReady({ id, data: photoImage(bitmap).image });
    });
    return true;
  }
  if (id.startsWith("pcl-")) {
    const [a, b, label] = id.slice(4).split("-");
    const three = label.endsWith("+") || Number(label) > 2;
    const { image, pixelRatio } = clusterImage(null, null, label, three);
    map.addImage(id, image, { pixelRatio });
    Promise.all([loadThumb(Number(a)), loadThumb(Number(b))]).then(([front, back]) => {
      if (alive()) onReady({ id, data: clusterImage(front, back, label, three).image });
    });
    return true;
  }
  return false;
}

// Photos taken in a batch (many on a few metres) on the detail map: instead of a stack that
// only comes apart at the highest zoom, a short column of thumbnails beside the spot, each
// with a thin line to a dot where it was taken. At most ``max`` per batch; from then on the
// last place is a collector ("+N", the rest). Pure, in screen pixels:
// points [{id, x, y}] (in time order) -> [{kind: "photo"|"more", id, ids, x, y, from}]
// where (x, y) is the marker and ``from`` the true spots it stands for (with a line each,
// only when the marker moved).
// A thumbnail on the detail map is ~31 px across (44 px image at icon-size 0.85): ``step`` 26
// lets each overlap the one above by about a fifth - a compact column, every photo still
// recognisable (each later one lies on top, see the layer's symbol-sort-key).
export function layoutPhotos(points, { radius = 26, max = 5, step = 26, dx = 28, size = 26 } = {}) {
  // batches: photos within ``radius`` of each other, chained (a long walk-and-shoot row too)
  const parent = points.map((_, i) => i);
  const root = (i) => (parent[i] === i ? i : (parent[i] = root(parent[i])));
  for (let i = 0; i < points.length; i++) {
    for (let j = i + 1; j < points.length; j++) {
      if (Math.hypot(points[i].x - points[j].x, points[i].y - points[j].y) <= radius) parent[root(j)] = root(i);
    }
  }
  const byRoot = new Map();
  points.forEach((p, i) => {
    const r = root(i);
    if (!byRoot.has(r)) byRoot.set(r, []);
    byRoot.get(r).push(p); // in time order
  });
  const groups = [...byRoot.values()].map((members) => ({ members }));
  // where a group's markers go: one photo on its spot, a batch as a column beside its centre
  const place = (g) => {
    const n = g.members.length;
    g.x = g.members.reduce((a, p) => a + p.x, 0) / n;
    g.y = g.members.reduce((a, p) => a + p.y, 0) / n;
    const slots = n === 1 ? 1 : Math.min(n, max);
    const cx = n === 1 ? g.members[0].x : g.x + dx;
    const top = n === 1 ? g.members[0].y : g.y - ((slots - 1) * step) / 2;
    g.box = [cx - size / 2, top - size / 2, cx + size / 2, top + (slots - 1) * step + size / 2];
    g.cx = cx;
    g.top = top;
  };
  groups.forEach(place);
  // markers of two groups overlapping: one batch (until nothing overlaps)
  const order = new Map(points.map((p, k) => [p, k]));
  const hit = (a, b) => a.box[0] < b.box[2] && b.box[0] < a.box[2] && a.box[1] < b.box[3] && b.box[1] < a.box[3];
  for (let merged = true; merged;) {
    merged = false;
    outer: for (let i = 0; i < groups.length; i++) {
      for (let j = i + 1; j < groups.length; j++) {
        if (!hit(groups[i], groups[j])) continue;
        groups[i].members = [...groups[i].members, ...groups[j].members].sort((a, b) => order.get(a) - order.get(b));
        groups.splice(j, 1);
        place(groups[i]);
        merged = true;
        break outer;
      }
    }
  }
  const out = [];
  for (const g of groups) {
    if (g.members.length === 1) {
      const p = g.members[0];
      out.push({ kind: "photo", id: p.id, ids: [p.id], x: p.x, y: p.y, from: [], z: 0 });
      continue;
    }
    const n = g.members.length;
    const shown = n <= max ? g.members : g.members.slice(0, max - 1);
    shown.forEach((p, k) => {
      out.push({ kind: "photo", id: p.id, ids: [p.id], x: g.cx, y: g.top + k * step, from: [[p.x, p.y]], z: k });
    });
    if (n > max) {
      const rest = g.members.slice(max - 1);
      out.push({ kind: "more", id: rest[0].id, ids: rest.map((p) => p.id), x: g.cx,
                 y: g.top + (max - 1) * step, from: rest.map((p) => [p.x, p.y]), z: max });
    }
  }
  return out;
}
