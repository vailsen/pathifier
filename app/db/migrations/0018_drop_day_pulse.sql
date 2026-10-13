-- The day's average pulse ("Normalpuls") is no longer fetched: one request per day, Garmin
-- answers days without data with an error (which stalled the history), and it mostly mirrors
-- how much one trained. Its values and fetch state go; the next payload has a new ETag.
DELETE FROM garmin_wellness WHERE metric IN ('hr_avg', 'hr_min', 'hr_max');
DELETE FROM garmin_wellness_state WHERE kind = 'hr';
UPDATE garmin_state SET wellness_rev = wellness_rev + 1;
