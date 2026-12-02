-- FIT: a session start that does not fit the recorded times now gives way to them
-- (app/ingest/fit.py, START_SLACK_S). Read every FIT file once more; items keep their ids.
UPDATE files SET status = 'pending' WHERE format = 'fit' AND status = 'ok';
