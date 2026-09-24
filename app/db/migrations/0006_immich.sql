-- Phase 4: Immich connection per user and a local index of the user's photos.
-- The API key lives encrypted in credentials (service 'immich').

CREATE TABLE immich_state (
    user_id      INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    url          TEXT    NOT NULL,
    account      TEXT,
    state        TEXT    NOT NULL DEFAULT 'idle'
                 CHECK (state IN ('idle', 'running', 'error', 'auth_error')),
    message      TEXT,
    last_sync_at TEXT,
    last_full_at REAL,                         -- epoch; a full sync also drops deleted photos
    cursor       TEXT,                         -- max updatedAt seen (ISO), for incremental syncs
    rev          INTEGER NOT NULL DEFAULT 0    -- bumped when the index changes (photo layer ETag)
) STRICT;

-- only what matching photos to tours needs; thumbnails are proxied, never stored
CREATE TABLE immich_assets (
    id       INTEGER PRIMARY KEY,              -- local id: short, and the proxy only serves these
    user_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    asset_id TEXT    NOT NULL,
    taken_at REAL    NOT NULL,
    lat      REAL,
    lon      REAL,
    kind     TEXT    NOT NULL CHECK (kind IN ('image', 'video')),
    name     TEXT,
    UNIQUE (user_id, asset_id)
) STRICT;
CREATE INDEX immich_assets_time ON immich_assets (user_id, taken_at);
