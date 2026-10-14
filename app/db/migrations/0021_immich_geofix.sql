-- Photo locations Pathifier wrote to Immich ("Fotoorte korrigieren"): photos placed by hand at
-- one spot, moved to their place on the tour. One row per photo and run (``batch`` = the run's
-- unix time); the old location makes every run undoable. ``asset_id`` never leaves the server.
CREATE TABLE immich_geofix (
    id        INTEGER PRIMARY KEY,
    user_id   INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    batch     REAL    NOT NULL,
    asset_id  TEXT    NOT NULL,
    item_id   INTEGER,          -- the tour it was placed on (may be gone later)
    taken_at  REAL    NOT NULL,
    old_lat   REAL    NOT NULL,
    old_lon   REAL    NOT NULL,
    new_lat   REAL    NOT NULL,
    new_lon   REAL    NOT NULL,
    undone_at REAL
) STRICT;
CREATE INDEX immich_geofix_user ON immich_geofix (user_id, batch);
