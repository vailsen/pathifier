-- Garmin's summary of every activity, also those without a track (strength training,
-- treadmill, manual entries): they count in the statistics and get a detail view, but never
-- show up on the map. `summary` is the raw list entry (the API is unofficial: keep everything,
-- later evaluations need no new requests); the columns are what the app reads.
ALTER TABLE garmin_activities ADD COLUMN summary TEXT;
ALTER TABLE garmin_activities ADD COLUMN calories REAL;
ALTER TABLE garmin_activities ADD COLUMN avg_hr REAL;
ALTER TABLE garmin_activities ADD COLUMN max_hr REAL;
ALTER TABLE garmin_activities ADD COLUMN training_load REAL;
ALTER TABLE garmin_activities ADD COLUMN te_aerobic REAL;
ALTER TABLE garmin_activities ADD COLUMN te_anaerobic REAL;
ALTER TABLE garmin_activities ADD COLUMN te_label TEXT;
ALTER TABLE garmin_activities ADD COLUMN intensity_moderate REAL;
ALTER TABLE garmin_activities ADD COLUMN intensity_vigorous REAL;
ALTER TABLE garmin_activities ADD COLUMN hr_zones TEXT;  -- JSON [s in zone 1..5]
ALTER TABLE garmin_activities ADD COLUMN sets INTEGER;
ALTER TABLE garmin_activities ADD COLUMN reps INTEGER;
ALTER TABLE garmin_activities ADD COLUMN moving_s REAL;
ALTER TABLE garmin_activities ADD COLUMN ascent_m REAL;
CREATE INDEX garmin_activities_start ON garmin_activities (user_id, start_time);

-- bumped whenever a summary changes (ETag of /api/garmin/activities)
ALTER TABLE garmin_state ADD COLUMN summary_rev INTEGER NOT NULL DEFAULT 0;
-- the next sync reads the whole activity list once, which brings the summaries
UPDATE garmin_state SET full_list_at = NULL;

-- indoor activities get types of their own (colours checked like migration 0007)
INSERT INTO activity_types (key, name, icon, color, chart_order) VALUES
    ('strength', 'Kraft', 'fitness_center', '#5C3A21', 9),
    ('fitness', 'Fitness', 'sports_gymnastics', '#0B2A73', 10);
UPDATE activity_types SET chart_order = 11 WHERE key = 'other';  -- "Sonstiges" stays last
UPDATE revision SET value = value + 1 WHERE id = 1;
