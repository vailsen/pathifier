-- Body fat, muscle and bone mass come with the weighings (same Garmin request as the weight).
-- Fetch the weight history once more so the earlier weighings bring them along; the stored
-- weights stay until the new rows replace them (365 days per request, a few per sync).
DELETE FROM garmin_wellness_state WHERE kind = 'weight';
