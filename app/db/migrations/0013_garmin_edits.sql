-- Garmin's summary of each activity (elapsed time, distance) and the summary at the time we
-- downloaded it: when they differ, the activity was edited in Garmin Connect (e.g. trimmed)
-- and the sync fetches it again (as GPX, which includes the edits - the original FIT does not).
ALTER TABLE garmin_activities ADD COLUMN duration_s REAL;
ALTER TABLE garmin_activities ADD COLUMN distance_m REAL;
ALTER TABLE garmin_activities ADD COLUMN fetched_duration_s REAL;
ALTER TABLE garmin_activities ADD COLUMN fetched_distance_m REAL;
