-- Values Garmin's activity list lacked (not read yet, manual entries aside) come from the
-- activity's own FIT file once: session totals, training effect, zones, strength sets.
ALTER TABLE garmin_activities ADD COLUMN fit_read INTEGER NOT NULL DEFAULT 0;
