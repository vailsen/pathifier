-- Library index: files on disk -> items (tracks/POIs). Geometry truth stays in the files.

CREATE TABLE activity_types (
    id    INTEGER PRIMARY KEY,
    key   TEXT NOT NULL UNIQUE,
    name  TEXT NOT NULL,
    icon  TEXT NOT NULL,
    color TEXT NOT NULL
) STRICT;

INSERT INTO activity_types (key, name, icon, color) VALUES
    ('hiking', 'Wandern', 'hiking', '#C2410C'),
    ('walking', 'Spazieren', 'directions_walk', '#B45309'),
    ('running', 'Laufen', 'directions_run', '#DC2626'),
    ('trail_running', 'Traillauf', 'directions_run', '#9F1239'),
    ('cycling', 'Rad', 'directions_bike', '#1D4ED8'),
    ('mtb', 'Mountainbike', 'pedal_bike', '#0F766E'),
    ('ski', 'Ski', 'downhill_skiing', '#0369A1'),
    ('water', 'Wasser', 'kayaking', '#0E7490'),
    ('other', 'Sonstiges', 'route', '#475569');

-- per-user change counter; every index change bumps it (drives /api/overview?since=)
CREATE TABLE library_state (
    owner_id  INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    revision  INTEGER NOT NULL DEFAULT 0
) STRICT;

CREATE TABLE folders (
    owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    rel_path TEXT    NOT NULL,
    PRIMARY KEY (owner_id, rel_path)
) STRICT;

CREATE TABLE files (
    id                 INTEGER PRIMARY KEY,
    owner_id           INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    source             TEXT    NOT NULL CHECK (source IN ('library', 'garmin')),
    rel_path           TEXT    NOT NULL,
    sha256             TEXT,
    size               INTEGER NOT NULL,
    mtime_ns           INTEGER NOT NULL,
    format             TEXT,
    garmin_activity_id INTEGER,
    status             TEXT    NOT NULL CHECK (status IN ('pending', 'ok', 'error', 'conflict')),
    error              TEXT,
    UNIQUE (owner_id, source, rel_path)
) STRICT;
CREATE INDEX files_owner_sha ON files (owner_id, sha256);

-- AUTOINCREMENT: ids of deleted items must never come back (clients cache by id)
CREATE TABLE items (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id       INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    owner_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    idx_in_file   INTEGER NOT NULL,
    kind          TEXT    NOT NULL CHECK (kind IN ('track', 'poi')),
    name          TEXT,
    description   TEXT,
    type_id       INTEGER REFERENCES activity_types(id),
    icon          TEXT,
    start_time    REAL,
    end_time      REAL,
    duration_s    REAL,
    moving_s      REAL,
    distance_m    REAL,
    ascent_m      REAL,
    descent_m     REAL,
    ele_min       REAL,
    ele_max       REAL,
    hr_avg        REAL,
    hr_max        REAL,
    speed_avg     REAL,
    power_avg     REAL,
    cadence_avg   REAL,
    calories      REAL,
    lon_min       REAL,
    lat_min       REAL,
    lon_max       REAL,
    lat_max       REAL,
    geom_overview TEXT,    -- encoded polyline, simplified + quantized to 1e-5 deg
    lon           REAL,    -- POIs
    lat           REAL,
    n_points      INTEGER NOT NULL DEFAULT 0,
    duplicate_of  INTEGER REFERENCES items(id) ON DELETE SET NULL,
    updated_rev   INTEGER NOT NULL,
    UNIQUE (file_id, idx_in_file)
) STRICT;
CREATE INDEX items_owner_rev ON items (owner_id, updated_rev);

CREATE TABLE item_tombstones (
    owner_id    INTEGER NOT NULL,
    item_id     INTEGER NOT NULL,
    deleted_rev INTEGER NOT NULL,
    PRIMARY KEY (owner_id, item_id)
) STRICT;

-- also fires for ON DELETE CASCADE from files
CREATE TRIGGER items_tombstone AFTER DELETE ON items BEGIN
    INSERT OR REPLACE INTO item_tombstones (owner_id, item_id, deleted_rev)
    VALUES (old.owner_id, old.id,
            COALESCE((SELECT revision FROM library_state WHERE owner_id = old.owner_id), 0));
END;

CREATE TABLE jobs (
    id          INTEGER PRIMARY KEY,
    kind        TEXT    NOT NULL,
    owner_id    INTEGER REFERENCES users(id) ON DELETE CASCADE,
    state       TEXT    NOT NULL CHECK (state IN ('running', 'done', 'failed')),
    done        INTEGER NOT NULL DEFAULT 0,
    total       INTEGER NOT NULL DEFAULT 0,
    message     TEXT,
    created_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    finished_at TEXT
) STRICT;
