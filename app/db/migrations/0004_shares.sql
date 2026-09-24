-- Sharing of single files or folders with users or groups (replaces folder_acl).
-- Folders are referenced by path (rewritten on WebUI renames), files by id (stable across
-- moves thanks to the scanner's hash identity).

CREATE TABLE shares (
    owner_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    target_kind  TEXT    NOT NULL CHECK (target_kind IN ('folder', 'file')),
    target_ref   TEXT    NOT NULL,
    grantee_kind TEXT    NOT NULL CHECK (grantee_kind IN ('user', 'group')),
    grantee_id   INTEGER NOT NULL,
    perm         TEXT    NOT NULL CHECK (perm IN ('r', 'rw')),
    PRIMARY KEY (owner_id, target_kind, target_ref, grantee_kind, grantee_id)
) STRICT;
CREATE INDEX shares_grantee ON shares (grantee_kind, grantee_id);

INSERT INTO shares (owner_id, target_kind, target_ref, grantee_kind, grantee_id, perm)
SELECT owner_id, 'folder', folder_path, 'group', group_id, perm FROM folder_acl;
DROP TABLE folder_acl;

-- grantees are polymorphic, so clean up by trigger instead of foreign keys
CREATE TRIGGER shares_drop_user AFTER DELETE ON users BEGIN
    DELETE FROM shares WHERE grantee_kind = 'user' AND grantee_id = old.id;
END;
CREATE TRIGGER shares_drop_group AFTER DELETE ON groups BEGIN
    DELETE FROM shares WHERE grantee_kind = 'group' AND grantee_id = old.id;
END;

-- rows keyed by file/item id must not outlive their target (ids are never reused, but
-- stale rows would pile up)
CREATE TRIGGER files_cleanup AFTER DELETE ON files BEGIN
    DELETE FROM shares WHERE target_kind = 'file' AND target_ref = CAST(old.id AS TEXT);
    DELETE FROM styles WHERE target_kind = 'file' AND target_ref = CAST(old.id AS TEXT);
    DELETE FROM visibility WHERE target_kind = 'file' AND target_ref = CAST(old.id AS TEXT);
END;
CREATE TRIGGER items_cleanup AFTER DELETE ON items BEGIN
    DELETE FROM styles WHERE target_kind = 'item' AND target_ref = CAST(old.id AS TEXT);
    DELETE FROM visibility WHERE target_kind = 'item' AND target_ref = CAST(old.id AS TEXT);
END;
