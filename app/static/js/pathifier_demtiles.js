// Elevation tiles for the height-map search (pathifier_hills.js), from the same source the map
// uses for 3D and relief: the configured xyz URL (PATHIFIER_DEM_URL, the browser loads it
// directly - nothing goes through the server) or the local terrain.pmtiles. Decoded tiles are
// kept for the page's lifetime, so a re-roll does not load them again.
import { ensurePmtiles } from "/static/js/pathifier_style.js";
import { HeightGrid, decodeMapbox, decodeTerrarium, pickZoom, tilesFor } from "/static/js/pathifier_hills.js";

const cache = new Map(); // "z/x/y" -> {size, rgba}
let pmArchive = null; // {url, archive, encoding}

const absolute = (url) => (url.startsWith("/") ? location.origin + url : url);

async function decode(blob) {
  const bmp = await createImageBitmap(blob);
  const canvas = typeof OffscreenCanvas !== "undefined" ? new OffscreenCanvas(bmp.width, bmp.height)
    : Object.assign(document.createElement("canvas"), { width: bmp.width, height: bmp.height });
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  ctx.drawImage(bmp, 0, 0);
  return { size: bmp.width, rgba: ctx.getImageData(0, 0, bmp.width, bmp.height).data };
}

async function tile(dem, z, x, y) {
  const key = `${z}/${x}/${y}`;
  if (cache.has(key)) return cache.get(key);
  let out = null;
  try {
    if (dem.kind === "pmtiles") {
      const pm = await ensurePmtiles();
      const url = absolute(dem.url);
      if (pmArchive?.url !== url) {
        const archive = new pm.PMTiles(url);
        const meta = (await archive.getMetadata().catch(() => ({}))) || {};
        pmArchive = { url, archive, encoding: meta.encoding || "terrarium" };
      }
      const res = await pmArchive.archive.getZxy(z, x, y);
      if (res?.data) out = await decode(new Blob([res.data]));
    } else {
      const url = dem.tiles[0].replace("{z}", z).replace("{x}", x).replace("{y}", y);
      const res = await fetch(url, { mode: "cors" });
      if (res.ok) out = await decode(await res.blob());
    }
  } catch (e) {
    console.warn("Elevation tile not loadable", key, e);
  }
  cache.set(key, out);
  return out;
}

// The height grid over a bbox [w, s, e, n], or null without elevation data.
export async function loadHeightGrid(dem, bbox) {
  if (!dem) return null;
  const z = pickZoom(bbox, Math.min(dem.maxzoom || 15, 13), 16);
  const t = tilesFor(bbox, z);
  const tiles = await Promise.all(t.tiles.map((k) => tile(dem, k.z, k.x, k.y)));
  const first = tiles.find(Boolean);
  if (!first) return null;
  const grid = new HeightGrid(z, t.x0, t.y0, first.size, t.nx, t.ny);
  const enc = dem.kind === "pmtiles" ? pmArchive?.encoding : dem.encoding;
  const fn = enc === "mapbox" ? decodeMapbox : decodeTerrarium;
  t.tiles.forEach((k, i) => { if (tiles[i] && tiles[i].size === first.size) grid.putTile(k.x, k.y, tiles[i].rgba, fn); });
  return grid;
}
