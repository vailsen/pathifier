-- Garmin health values for the dashboard ("Gesundheit"): one value per user, metric and
-- calendar day (Garmin's local day). Private like all Garmin data - only the owner sees them.
CREATE TABLE garmin_wellness (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    metric  TEXT    NOT NULL,                      -- rhr, hr_avg, weight, vo2max, sleep, ...
    day     TEXT    NOT NULL,                      -- YYYY-MM-DD
    value   REAL    NOT NULL,
    PRIMARY KEY (user_id, metric, day)
) STRICT, WITHOUT ROWID;

-- how far each source has been fetched: the history fills in step by step (newest first),
-- a few requests per sync, so the first sync never hammers Garmin
CREATE TABLE garmin_wellness_state (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind    TEXT    NOT NULL,                      -- steps, rhr, sleep, vo2max, weight, bp, hr
    oldest  TEXT    NOT NULL,                      -- first day fetched
    newest  TEXT    NOT NULL,                      -- last day fetched
    PRIMARY KEY (user_id, kind)
) STRICT;

-- moves when the stored values change (ETag of /api/garmin/wellness)
ALTER TABLE garmin_state ADD COLUMN wellness_rev INTEGER NOT NULL DEFAULT 0;
