-- Small key/value store for the app itself, e.g. which version of derived data (twins,
-- groups) each user's index was computed with: a new algorithm recomputes it once.
CREATE TABLE app_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
) STRICT;
