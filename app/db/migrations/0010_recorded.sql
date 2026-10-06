-- Recorded activities vs planned routes (tracks only; NULL for POIs). The parser decides
-- (app/ingest/stats.is_recorded); the user can override it per item.
ALTER TABLE items ADD COLUMN recorded INTEGER;
UPDATE items SET recorded = (start_time IS NOT NULL AND COALESCE(duration_s, 0) >= 60)
WHERE kind = 'track';

CREATE TABLE recorded_overrides (
    item_id  INTEGER PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
    recorded INTEGER NOT NULL CHECK (recorded IN (0, 1))
) STRICT;

-- Timed tracks in library files may be planner exports with made-up times: parse those
-- files again once, so the full check (constant speed, <rte>, FIT course) runs on them. Their item ids
-- stay (items are updated in place by position).
UPDATE files SET status = 'pending'
WHERE source = 'library' AND status = 'ok'
  AND id IN (SELECT file_id FROM items WHERE kind = 'track' AND recorded = 1);
