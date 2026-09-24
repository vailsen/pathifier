-- Phase 7: single sign-on (Authelia forward-auth headers or OpenID Connect).
-- external_id: "<issuer>|<sub>" for OIDC accounts; auth_source: how the account was created.
-- SSO-created accounts have no usable local password (pw_hash '!').
ALTER TABLE users ADD COLUMN external_id TEXT;
ALTER TABLE users ADD COLUMN auth_source TEXT NOT NULL DEFAULT 'local';
ALTER TABLE users ADD COLUMN last_login_at TEXT;
CREATE UNIQUE INDEX users_external_id ON users (external_id) WHERE external_id IS NOT NULL;
