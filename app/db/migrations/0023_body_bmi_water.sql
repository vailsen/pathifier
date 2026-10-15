-- BMI and body water join the body composition (same weighings): fetch the weight history
-- once more so earlier weighings bring them along (as 0022 did).
DELETE FROM garmin_wellness_state WHERE kind = 'weight';
