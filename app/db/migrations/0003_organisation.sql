-- Phase 2: styles, visibility, notes, type overrides, smart folders, groups + folder ACLs.
-- Folder rows reference the folder path (rewritten on WebUI renames); file/item rows the id,
-- which survives moves and edits thanks to the scanner's hash identity.

CREATE TABLE styles (
    owner_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    target_kind TEXT    NOT NULL CHECK (target_kind IN ('folder', 'file', 'item')),
    target_ref  TEXT    NOT NULL,
    color       TEXT,
    pattern     TEXT CHECK (pattern IN ('solid', 'dash', 'dot')),
    icon        TEXT,   -- Garmin symbol for POIs
    PRIMARY KEY (owner_id, target_kind, target_ref)
) STRICT;

-- per viewer: hiding something in a shared folder must not hide it for its owner;
-- hidden = 0 re-shows an element inside a hidden folder
CREATE TABLE visibility (
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    owner_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    target_kind TEXT    NOT NULL CHECK (target_kind IN ('folder', 'file', 'item')),
    target_ref  TEXT    NOT NULL,
    hidden      INTEGER NOT NULL CHECK (hidden IN (0, 1)),
    PRIMARY KEY (user_id, owner_id, target_kind, target_ref)
) STRICT;

CREATE TABLE notes (
    item_id    INTEGER PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
    markdown   TEXT    NOT NULL,
    updated_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    updated_at TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

-- user-chosen activity type; items.type_id is re-derived from the file on every parse
CREATE TABLE type_overrides (
    item_id INTEGER PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
    type_id INTEGER NOT NULL REFERENCES activity_types(id)
) STRICT;

CREATE TABLE smart_folders (
    id          INTEGER PRIMARY KEY,
    owner_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name        TEXT    NOT NULL,
    icon        TEXT    NOT NULL DEFAULT 'filter_alt',
    filter_json TEXT    NOT NULL,
    sort_order  INTEGER NOT NULL DEFAULT 0
) STRICT;

CREATE TABLE groups (
    id   INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE
) STRICT;

CREATE TABLE group_members (
    group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    user_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    PRIMARY KEY (group_id, user_id)
) STRICT;

CREATE TABLE folder_acl (
    owner_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    folder_path TEXT    NOT NULL,
    group_id    INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    perm        TEXT    NOT NULL CHECK (perm IN ('r', 'rw')),
    PRIMARY KEY (owner_id, folder_path, group_id)
) STRICT;

-- One revision for everything: a viewer's map mixes items of several owners.
CREATE TABLE revision (
    id    INTEGER PRIMARY KEY CHECK (id = 1),
    value INTEGER NOT NULL
) STRICT;
INSERT INTO revision (id, value) SELECT 1, COALESCE(MAX(revision), 0) FROM library_state;
DROP TABLE library_state;

DROP TRIGGER items_tombstone;
CREATE TRIGGER items_tombstone AFTER DELETE ON items BEGIN
    INSERT OR REPLACE INTO item_tombstones (owner_id, item_id, deleted_rev)
    VALUES (old.owner_id, old.id, (SELECT value FROM revision WHERE id = 1));
END;

-- POI icons are Garmin symbols now: re-parse everything (item ids are kept)
UPDATE files SET status = 'pending' WHERE status = 'ok';
