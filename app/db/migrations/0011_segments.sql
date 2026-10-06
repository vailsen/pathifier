-- Favourite segments: a stretch from A to B the user wants to compare over time.
-- distance_m: length along the track it was drawn on (efforts much longer are detours).
CREATE TABLE segments (
    id          INTEGER PRIMARY KEY,
    owner_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name        TEXT    NOT NULL,
    a_lat       REAL    NOT NULL,
    a_lon       REAL    NOT NULL,
    b_lat       REAL    NOT NULL,
    b_lon       REAL    NOT NULL,
    distance_m  REAL    NOT NULL,
    series_id   INTEGER REFERENCES series(id) ON DELETE SET NULL,  -- where it was drawn
    created_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;
CREATE INDEX segments_owner ON segments (owner_id);
