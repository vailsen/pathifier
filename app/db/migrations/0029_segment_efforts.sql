-- How each tour did on a saved segment (or that it does not ride it: effort NULL), so the
-- evaluation is not computed from the files again on every opening. ``sig``: the file's
-- content and the effort algorithm's version (segments.EFFORT_VERSION) - a change recomputes.
CREATE TABLE segment_efforts (
    segment_id  INTEGER NOT NULL REFERENCES segments(id) ON DELETE CASCADE,
    item_id     INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    sig         TEXT    NOT NULL,
    effort      TEXT,
    PRIMARY KEY (segment_id, item_id)
) STRICT;
CREATE INDEX segment_efforts_item ON segment_efforts (item_id);
