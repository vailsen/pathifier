-- Address of the user's Immich for links in the browser ("In Immich öffnen"), e.g. the public
-- reverse-proxy address, while the server keeps talking to `url` (often a fast LAN address).
ALTER TABLE immich_state ADD COLUMN public_url TEXT;
