-- Garmin activities shared one by one with users or groups. Read-only (Garmin data is written
-- by the sync only); the rest of the owner's Garmin data stays private.
CREATE TABLE garmin_shares (
    owner_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    item_id      INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    grantee_kind TEXT    NOT NULL CHECK (grantee_kind IN ('user', 'group')),
    grantee_id   INTEGER NOT NULL,
    PRIMARY KEY (item_id, grantee_kind, grantee_id)
) STRICT;
CREATE INDEX garmin_shares_grantee ON garmin_shares (grantee_kind, grantee_id);
CREATE INDEX garmin_shares_owner ON garmin_shares (owner_id);

-- grantees are polymorphic (as in ``shares``): clean up by trigger
CREATE TRIGGER garmin_shares_drop_user AFTER DELETE ON users BEGIN
    DELETE FROM garmin_shares WHERE grantee_kind = 'user' AND grantee_id = old.id;
END;
CREATE TRIGGER garmin_shares_drop_group AFTER DELETE ON groups BEGIN
    DELETE FROM garmin_shares WHERE grantee_kind = 'group' AND grantee_id = old.id;
END;
