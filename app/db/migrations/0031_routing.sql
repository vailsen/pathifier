-- Route planner (docs/ROUTING.md §8): runtime settings set by the admin (a deliberate
-- exception to "configuration only via env", like the Immich address), the state of the
-- downloaded BRouter map tiles, and saved routes ("Meine Routen", not library items).
CREATE TABLE routing_config (              -- exactly one row (id = 1)
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    enabled     INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0, 1)),
    brouter_url TEXT,
    tiles_json  TEXT    NOT NULL DEFAULT '[]',   -- selected rd5 names
    max_jobs    INTEGER NOT NULL DEFAULT 2,
    updated_at  INTEGER
) STRICT;
INSERT INTO routing_config (id) VALUES (1);

CREATE TABLE routing_segments (
    name          TEXT PRIMARY KEY,               -- "E10_N45"
    size          INTEGER,
    last_modified TEXT,
    etag          TEXT,
    loaded_at     INTEGER,
    error         TEXT
) STRICT;

CREATE TABLE plans (
    id             INTEGER PRIMARY KEY,
    owner_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name           TEXT    NOT NULL,
    profile        TEXT    NOT NULL,
    options_json   TEXT    NOT NULL DEFAULT '{}',  -- profile parameters
    waypoints_json TEXT    NOT NULL,               -- [{lon, lat, kind, name?, straight?}]
    loop           INTEGER NOT NULL DEFAULT 0 CHECK (loop IN (0, 1)),
    generator_json TEXT,                           -- inputs of a generated suggestion
    length_m       REAL, ascent_m REAL, descent_m REAL, duration_s REAL,
    min_lon REAL, min_lat REAL, max_lon REAL, max_lat REAL,
    color          TEXT,
    notes          TEXT,
    favorite       INTEGER NOT NULL DEFAULT 0 CHECK (favorite IN (0, 1)),
    garmin_course_id  INTEGER,
    garmin_synced_at  INTEGER,
    created_at     INTEGER NOT NULL,
    updated_at     INTEGER NOT NULL
) STRICT;
CREATE INDEX plans_owner ON plans(owner_id);
