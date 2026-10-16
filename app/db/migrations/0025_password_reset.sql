-- Forgotten passwords (local accounts, no e-mail in the app):
-- recovery_hash: argon2 hash of a recovery code the user created beforehand (single use);
-- password_resets: one-time links an admin hands out (sha256 of the token, expires).
ALTER TABLE users ADD COLUMN recovery_hash TEXT;

CREATE TABLE password_resets (
    token_hash TEXT    PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at INTEGER NOT NULL
) STRICT;
CREATE INDEX password_resets_user ON password_resets (user_id);
