-- Photos whose camera wrote only the clock time (no zone): Immich reads it as UTC, Pathifier
-- now as local time (immich.parse_asset). The next Immich sync reads everything once again.
UPDATE immich_state SET last_full_at = NULL;
