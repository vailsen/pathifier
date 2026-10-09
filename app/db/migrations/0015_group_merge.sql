-- Merging groups by hand: a merged group points to the group it was merged into. The
-- clustering keeps updating each part as before (new tours of a part land in the merged
-- group); readers resolve the parts through merged_members.
ALTER TABLE series ADD COLUMN merged_into INTEGER REFERENCES series(id) ON DELETE SET NULL;
CREATE INDEX series_merged_into ON series (merged_into);

-- members per shown group: the parts' members count for the group they were merged into
CREATE VIEW merged_members AS
    SELECT COALESCE(s.merged_into, s.id) AS series_id, m.item_id
    FROM series_members m JOIN series s ON s.id = m.series_id;
