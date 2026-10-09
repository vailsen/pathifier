-- Garmin activities linked into library folders: no copy, the activity itself appears in the
-- folder (only for its owner - Garmin data is private, shares never carry links). Visibility
-- is per item, so hiding it in either place hides it in both; a hidden library folder hides
-- its linked activities, too.
CREATE TABLE garmin_links (
    owner_id   INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    item_id    INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    folder     TEXT    NOT NULL,                  -- library folder ('' = library root)
    created_at TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    PRIMARY KEY (item_id, folder)
) STRICT;
CREATE INDEX garmin_links_owner ON garmin_links (owner_id, folder);
