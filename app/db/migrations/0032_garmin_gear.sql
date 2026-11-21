-- Equipment from Garmin Connect (bikes, shoes, ...) and which activity used which.
CREATE TABLE garmin_gear (
    user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    uuid          TEXT    NOT NULL,
    name          TEXT    NOT NULL,
    kind          TEXT    NOT NULL,       -- shoes | bike | other (Garmin's gear type)
    style         TEXT,                   -- bikes: road | mtb | gravel | bike (from their activities)
    make          TEXT,
    model         TEXT,
    retired       INTEGER NOT NULL DEFAULT 0,
    activities_at REAL,                   -- when its activity list was last read
    PRIMARY KEY (user_id, uuid)
) STRICT;

CREATE TABLE garmin_activity_gear (
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    activity_id INTEGER NOT NULL,
    uuid        TEXT    NOT NULL,
    PRIMARY KEY (user_id, activity_id, uuid)
) STRICT;

ALTER TABLE garmin_state ADD COLUMN gear_at REAL;
