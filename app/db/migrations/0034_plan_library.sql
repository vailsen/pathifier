-- Saved routes live in the library: each plan writes a GPX copy (folder "Geplante Routen"),
-- the copy carries a link back to its plan (GPX metadata, survives moves and renames).
ALTER TABLE plans ADD COLUMN lib_path TEXT;
