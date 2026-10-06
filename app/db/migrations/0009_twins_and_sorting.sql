-- Garmin twins: "does this Garmin activity have a library copy?" is asked for every item of
-- the overview, so duplicate_of gets an index.
CREATE INDEX items_duplicate_of ON items (duplicate_of) WHERE duplicate_of IS NOT NULL;

-- Folders can be sorted by creation date. Linux file systems (and NFS, Syncthing) do not
-- keep a reliable birth time, so the date is the oldest file inside when Pathifier first sees
-- the folder, or the moment it was first seen when it is empty. Moves in the WebUI keep it.
ALTER TABLE folders ADD COLUMN created_at REAL;
UPDATE folders SET created_at = COALESCE(
    (SELECT MIN(f.mtime_ns) / 1e9 FROM files f WHERE f.owner_id = folders.owner_id
     AND f.source = 'library'
     AND substr(f.rel_path, 1, length(folders.rel_path) + 1) = folders.rel_path || '/'),
    (julianday('now') - 2440587.5) * 86400.0);
