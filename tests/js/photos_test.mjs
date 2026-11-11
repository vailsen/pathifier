// Run by tests/test_stats.py: photo batches on the detail map laid out as a short column.
import assert from "node:assert/strict";
import { layoutPhotos } from "../../app/static/js/pathifier_photos.js";

// far apart: each where it was taken, no lines
let out = layoutPhotos([{ id: 1, x: 0, y: 0 }, { id: 2, x: 200, y: 0 }]);
assert.deepEqual(out.map((m) => [m.kind, m.id, m.x, m.y, m.from.length]), [["photo", 1, 0, 0, 0], ["photo", 2, 200, 0, 0]]);

// a batch of three on (almost) one spot: a column beside it, a line from each true spot
out = layoutPhotos([{ id: 1, x: 100, y: 100 }, { id: 2, x: 104, y: 98 }, { id: 3, x: 101, y: 103 }]);
assert.deepEqual(out.map((m) => m.id), [1, 2, 3]);
const cx = (100 + 104 + 101) / 3, cy = (100 + 98 + 103) / 3;
assert.ok(out.every((m) => m.kind === "photo" && m.x === cx + 28 && m.from.length === 1));
assert.deepEqual(out.map((m) => Math.round(m.y - cy)), [-26, 0, 26]); // centred, overlapping by ~1/5
assert.deepEqual(out.map((m) => m.z), [0, 1, 2]); // each later one on top

// twenty in a batch: four thumbnails and a collector for the other sixteen
const batch = Array.from({ length: 20 }, (_, i) => ({ id: i + 1, x: 50 + (i % 3), y: 50 }));
out = layoutPhotos(batch);
assert.equal(out.length, 5);
assert.deepEqual(out.slice(0, 4).map((m) => m.kind), ["photo", "photo", "photo", "photo"]);
const more = out[4];
assert.equal(more.kind, "more");
assert.equal(more.ids.length, 16);
assert.equal(more.id, 5); // the first one it holds (opens the viewer there)
assert.equal(more.from.length, 16);
// exactly five: all as thumbnails, no collector
assert.ok(layoutPhotos(batch.slice(0, 5)).every((m) => m.kind === "photo"));
// a row of photos 12 px apart (more than the radius end to end): still one batch, chained
out = layoutPhotos(Array.from({ length: 6 }, (_, i) => ({ id: i + 1, x: 300, y: 300 + i * 12 })));
assert.equal(out.length, 5);
assert.equal(out.filter((m) => m.kind === "more").length, 1);
// a lone photo where a column would land: it joins the batch instead of hiding under it
out = layoutPhotos([{ id: 1, x: 0, y: 0 }, { id: 2, x: 2, y: 2 }, { id: 3, x: 30, y: 0 }]);
assert.equal(new Set(out.map((m) => m.x)).size, 1);
// no two markers overlap
const big = Array.from({ length: 40 }, (_, i) => ({ id: i + 1, x: (i * 37) % 120, y: (i * 53) % 150 }));
const ms = layoutPhotos(big);
for (let i = 0; i < ms.length; i++) {
  for (let j = i + 1; j < ms.length; j++) {
    // only within a column do markers overlap (by design); columns and lone photos never
    const same = ms[i].x === ms[j].x && ms[i].from.length && ms[j].from.length;
    assert.ok(same || Math.abs(ms[i].x - ms[j].x) >= 26 || Math.abs(ms[i].y - ms[j].y) >= 26, `overlap ${i} ${j}`);
  }
}
console.log("ok");
