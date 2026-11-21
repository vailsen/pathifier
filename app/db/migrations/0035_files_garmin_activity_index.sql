-- Garmin activity -> its file: looked up per activity (statistics summaries, equipment,
-- twins). Without the index each lookup scanned all of the user's files (5000 activities:
-- ~11 s for the statistics payload, 0.1 s with it).
CREATE INDEX IF NOT EXISTS files_garmin_activity ON files (owner_id, garmin_activity_id)
    WHERE garmin_activity_id IS NOT NULL;
