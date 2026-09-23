-- Phase 3: Garmin connection, sync state, activity metadata, series.

-- encrypted with a key derived from PATHIFIER_SECRET_KEY; the Garmin password is never stored
CREATE TABLE credentials (
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    service    TEXT    NOT NULL CHECK (service IN ('garmin', 'immich')),
    ciphertext TEXT    NOT NULL,
    updated_at TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    PRIMARY KEY (user_id, service)
) STRICT;

CREATE TABLE garmin_state (
    user_id      INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    account      TEXT,
    state        TEXT    NOT NULL DEFAULT 'idle'
                 CHECK (state IN ('idle', 'running', 'error', 'auth_error')),
    message      TEXT,
    last_sync_at TEXT,
    initial_done INTEGER NOT NULL DEFAULT 0,
    done         INTEGER NOT NULL DEFAULT 0,
    total        INTEGER NOT NULL DEFAULT 0
) STRICT;

-- what Garmin Connect says about an activity (the FIT has no title)
CREATE TABLE garmin_activities (
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    activity_id INTEGER NOT NULL,
    name        TEXT,
    type_key    TEXT,
    start_time  REAL,
    downloaded  INTEGER NOT NULL DEFAULT 0,
    error       TEXT,
    PRIMARY KEY (user_id, activity_id)
) STRICT;

CREATE TABLE series (
    id       INTEGER PRIMARY KEY,
    owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name     TEXT    NOT NULL,
    hidden   INTEGER NOT NULL DEFAULT 0 CHECK (hidden IN (0, 1))
) STRICT;

CREATE TABLE series_members (
    series_id INTEGER NOT NULL REFERENCES series(id) ON DELETE CASCADE,
    item_id   INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    PRIMARY KEY (series_id, item_id)
) STRICT;
CREATE INDEX series_members_item ON series_members (item_id);
CREATE INDEX items_owner_start ON items (owner_id, start_time);
