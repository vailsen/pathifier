-- When the sync last read Garmin's whole activity list (not only up to the first page without
-- news): renamed, re-typed or edited older activities are only seen that way.
ALTER TABLE garmin_state ADD COLUMN full_list_at REAL;
