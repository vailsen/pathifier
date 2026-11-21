-- Equipment: the real make/model is the name, Garmin's display name a nickname next to it.
ALTER TABLE garmin_gear ADD COLUMN nickname TEXT;
-- read the list again (names and bike styles are derived differently now)
UPDATE garmin_state SET gear_at = NULL;
UPDATE garmin_gear SET activities_at = NULL;
