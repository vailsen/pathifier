# Pathifier – Manual

Configuration, operation and every feature in detail. For an overview see the [README](../README.md).

[Configuration](#configuration) · [Docker](#docker) · [Sign-in](#sign-in) · [Library](#library) · [Garmin](#garmin) · [Immich](#immich) · [Map](#map) · [Statistics](#statistics) · [Groups and segments](#groups-and-segments) · [Replay](#replay) · [3D and VR](#3d-model-and-vr) · [Development](#development)

## Configuration

Everything is set with environment variables (`.env` with Docker Compose). After changing `.env`, run `docker compose up -d`; a plain `restart` does not read it again.

### Basics

| Variable | Default | Purpose |
|---|---|---|
| `PATHIFIER_SECRET_KEY` | – (required, at least 32 characters) | Root key for sessions and stored tokens. Do not change it later: Garmin and Immich would have to be connected again. |
| `PATHIFIER_ADMIN_USER` / `PATHIFIER_ADMIN_PASSWORD` | – | Creates the admin on the **first** start (empty user table). Remove afterwards. |
| `PATHIFIER_TAG` | `latest` | Docker only: which image to run – `latest` (newest release), a version such as `1.0.0`, or `edge` (every change on `main`) |
| `PATHIFIER_LANGUAGE` | `auto` | Interface language for users who have not picked one: `auto` (the browser's), `en` or `de` |
| `PATHIFIER_DATA_DIR` | `./data` (container: `/data`) | SQLite index, user folders, caches |
| `PATHIFIER_TIMEZONE` | `TZ`, else `Europe/Berlin` | Time zone for dates and times the server shows (tree, details, sync times). Map and charts use the browser's. |
| `PATHIFIER_HOST` / `PATHIFIER_PORT` | `0.0.0.0` / `8080` | Bind address |
| `NICEGUI_STORAGE_PATH` | `.nicegui` (container: `/data/.nicegui`) | Session storage |
| `PATHIFIER_RECONNECT_TIMEOUT` | `21600` | Seconds the server keeps a page after the connection is lost (phone locked, app in the background) |
| `PATHIFIER_WATCH` | `true` | File system watcher (inotify). It does not work on NFS; the rescan covers that. |
| `PATHIFIER_RESCAN_INTERVAL` | `300` | Seconds between rescans (`0` = off) |
| `PATHIFIER_WORKERS` | `min(4, CPUs)` | Processes for parsing |
| `PATHIFIER_MAX_UPLOAD_MB` | `200` | Largest uploaded file or ZIP |
| `PATHIFIER_OVERVIEW_TOLERANCE_M` | `10` | Simplification of the overview geometry in metres. Larger means less data. Applies to newly read files. |
| `PATHIFIER_BACKUP_INTERVAL` | `86400` | Seconds between database backups (`0` = off), see [BACKUP.md](BACKUP.md) |
| `PATHIFIER_BACKUP_KEEP` | `7` | Number of backups to keep |
| `PATHIFIER_BACKUP_DIR` | `$PATHIFIER_DATA_DIR/backups` | Where backups go |

### Garmin, Immich, weather

| Variable | Default | Purpose |
|---|---|---|
| `PATHIFIER_GARMIN_SYNC_INTERVAL` | `21600` | Seconds between automatic Garmin syncs (`0` = only by hand) |
| `PATHIFIER_GARMIN_DOWNLOAD_DELAY_MS` | `1000` | Pause between two activity downloads (respects Garmin's rate limit) |
| `PATHIFIER_GARMIN_IMPORT_MAX_MB` | `8192` | Largest file when uploading a Garmin export |
| `PATHIFIER_IMMICH_URL` | – | Suggested Immich address; every user can enter their own |
| `PATHIFIER_IMMICH_PUBLIC_URL` | – | Address used by "Open in Immich" in the browser, if it differs from the one the server uses (e.g. LAN). Users can override it in their account. |
| `PATHIFIER_IMMICH_SYNC_INTERVAL` | `900` | Seconds between photo index syncs (`0` = only by hand) |
| `PATHIFIER_WEATHER_URL` | Open-Meteo archive | Historical weather per tour; empty = no weather, and nothing is sent |
| `PATHIFIER_WEATHER_RECENT_URL` | Open-Meteo forecast | For tours of the last few days (the archive lags about 5 days) |
| `PATHIFIER_WEATHER_INTERVAL` | `3600` | Seconds between weather runs (`0` = never) |

### Maps and search

| Variable | Default | Purpose |
|---|---|---|
| `PATHIFIER_MAP_STYLE_URL` | OpenFreeMap "liberty" | MapLibre style of the base map, loaded by the browser from the provider |
| `PATHIFIER_MAP_STYLE_DARK_URL` | OpenFreeMap "dark" (with the default style only) | Base map in dark mode; without a value the map stays light |
| `PATHIFIER_SATELLITE_URL` | Esri World Imagery | Aerial images (`{z}/{x}/{y}` or `{z}/{y}/{x}`); empty = none, unless local |
| `PATHIFIER_SATELLITE_ATTRIBUTION` | Esri's | Attribution of the aerial images (empty with your own URL) |
| `PATHIFIER_SATELLITE_MAXZOOM` | `19` | Highest zoom level of the aerial images |
| `PATHIFIER_DEM_URL` | AWS Terrain Tiles | Elevation tiles for 3D and hillshade (`{z}/{x}/{y}`); empty = local only |
| `PATHIFIER_DEM_ENCODING` | `terrarium` | Encoding of these tiles (`terrarium` or `mapbox`) |
| `PATHIFIER_DEM_MAXZOOM` | `15` | Highest zoom level of these tiles |
| `PATHIFIER_ROUTES_URL` | Waymarked Trails | Signposted routes (`{kind}` = hiking/cycling/mtb, `{z}/{x}/{y}`); empty = off |
| `PATHIFIER_GEOCODER` | `photon` | Default place search: `photon`, `nominatim` or `off`; users can switch under *Account → Map* |
| `PATHIFIER_PHOTON_URL` | `https://photon.komoot.io` | Photon server, public or your own |
| `PATHIFIER_NOMINATIM_URL` | `https://nominatim.openstreetmap.org` | Nominatim server |
| `PATHIFIER_GEOCODER_CONTACT` | – | Contact address for Nominatim's usage policy, sent in the User-Agent |
| `PATHIFIER_OVERPASS_URL` | overpass-api.de | OpenStreetMap query for places to eat; only the area is sent; empty = off |

### Sign-in

| Variable | Default | Purpose |
|---|---|---|
| `PATHIFIER_AUTH_MODE` | `local` | `local`, `header` (Authelia forward auth) or `oidc` (OpenID Connect) |
| `PATHIFIER_AUTH_LOCAL_LOGIN` | `true` | Also allow local accounts (a way in for the admin if single sign-on fails) |
| `PATHIFIER_AUTH_AUTOCREATE` | `true` | Create an account on the first central sign-in |
| `PATHIFIER_AUTH_ADMIN_GROUP` | – | Members of this group are admins; the last active admin always stays one |
| `PATHIFIER_AUTH_LOGOUT_URL` | – | Where "Sign out" leads, to end the Authelia session too |
| `PATHIFIER_TRUSTED_PROXIES` | – | `header` only, required: addresses or networks of the reverse proxy whose headers are believed |
| `PATHIFIER_AUTH_HEADER_USER` / `…_GROUPS` | `Remote-User` / `Remote-Groups` | `header` only: names of the headers |
| `PATHIFIER_PUBLIC_URL` | – | `oidc` only: public address, for the redirect URI |
| `PATHIFIER_OIDC_ISSUER` / `…_CLIENT_ID` / `…_CLIENT_SECRET` | – | `oidc` only: provider and client |
| `PATHIFIER_OIDC_SCOPES` | `openid profile email groups` | Requested scopes |
| `PATHIFIER_OIDC_TOKEN_AUTH` | `client_secret_basic` | or `client_secret_post` |
| `PATHIFIER_OIDC_NAME` | `Authelia` | Label of the sign-in button |

### Route planner

| Variable | Default | Purpose |
|---|---|---|
| `PATHIFIER_BROUTER_URL` | – | Prefills the address on the admin page |
| `PATHIFIER_ROUTING_SEGMENTS_DIR` | `/data/routing/segments` | Map data (rd5), shared with BRouter |
| `PATHIFIER_ROUTING_PROFILES_DIR` | `/data/routing/profiles` | Profiles, shared with BRouter |
| `PATHIFIER_ROUTING_SEGMENTS_URL` | `https://brouter.de/brouter/segments4/` | Source of the map data |
| `PATHIFIER_ROUTING_CHECK_INTERVAL` | `604800` | Seconds between checks for newer map data (`0` = off) |

## Docker

```bash
cp .env.example .env               # enter key and admin
docker compose up -d
```

- The container runs as UID/GID 1000. If `./data` belongs to someone else, adjust the build arguments `UID`/`GID` or `user:` in `compose.yaml` (important with NFS).
- Building the image yourself: `docker compose up -d --build` in a clone of the repository (the build arguments need this).
- Health check: `GET /healthz`.
- Behind a reverse proxy, turn on **WebSocket support** (Nginx Proxy Manager: "Websockets Support").

**Install as an app (PWA):** in Chrome or Edge choose "Install app", on the iPhone "Add to Home Screen" in Safari. This needs HTTPS. The service worker stores nothing: map and data always come fresh from the server. When you return to the app, it continues where you left it, for up to 6 hours (`PATHIFIER_RECONNECT_TIMEOUT`). On phones, **Back** first closes whatever is open; only a second Back within 2 seconds leaves the app.

### Turning on the route planner

The planner uses [BRouter](https://github.com/abrensch/brouter), which runs as a second container, reachable only inside the Docker network:

```bash
docker compose --profile routing up -d
```

Then, as admin, open **Route planner** in the user menu:

1. Enter the address `http://brouter:17777` and check the connection.
2. Choose regions on the map or with a preset. The map data comes from brouter.de in tiles of 5° × 5° (Germany, Austria and Switzerland: about 900 MB) and is checked for updates weekly.
3. Enable the planner for everyone.

BRouter needs about 1 GB of RAM (`BROUTER_XMX` in `compose.yaml`; set `BROUTER_THREADS` to roughly your number of cores). `PUID`/`PGID` must match the user of the Pathifier container, because both use `./data/routing`.

### Backups

Pathifier saves `index.sqlite` to `data/backups/` every day. Restoring and backing up the rest is described in [BACKUP.md](BACKUP.md). The admin page **System** shows running and recent jobs, the state of scans, Garmin and Immich per user, unreadable files, warnings, and a button to back up now.

## Sign-in

Local accounts are the default. Two ways avoid signing in twice behind Authelia:

**Forward auth (`PATHIFIER_AUTH_MODE=header`):** the reverse proxy asks Authelia and passes `Remote-User` and `Remote-Groups` on to Pathifier. Set `PATHIFIER_TRUSTED_PROXIES` to the address from which the proxy reaches the container (e.g. `172.18.0.0/16`); headers from anyone else are ignored. The proxy must always overwrite these headers in incoming requests, as Authelia's standard snippet does.

**OpenID Connect (`PATHIFIER_AUTH_MODE=oidc`):** with Authelia as the provider, for example:

```yaml
identity_providers:
  oidc:
    clients:
      - client_id: pathifier
        client_secret: '$pbkdf2-sha512$...'      # hash of PATHIFIER_OIDC_CLIENT_SECRET
        redirect_uris: ['https://pathifier.example.org/auth/oidc/callback']
        scopes: [openid, profile, email, groups]
        require_pkce: true
        pkce_challenge_method: S256
        token_endpoint_auth_method: client_secret_basic
```

Either way, Pathifier creates an account on the first sign-in (the user name becomes the folder name), links an existing local account of the same name, and grants admin rights according to `PATHIFIER_AUTH_ADMIN_GROUP`. Deactivated accounts stay locked.

**Forgotten password** (local accounts): create a recovery code beforehand under *Account → Recovery code*; it is shown once and works once. Without one, an admin can create a reset link in the user administration, valid for 24 hours. Pathifier sends no e-mail.

**Deleting a user** removes them **with all their data**: library folder, Garmin data, Immich index (the photos in Immich stay), notes, shares and caches. If the folder is synchronised with Syncthing, the files disappear from the other devices too.

## Language

Pathifier speaks English and German. It follows your browser until you choose one under *Account → Appearance*. Your choice applies on all your devices.

## Library

Each user's library lies in `$PATHIFIER_DATA_DIR/users/<user>/library/`: folders, nested as you like, with GPX, KML, KMZ and GeoJSON. Fill it by upload (also a ZIP with folders), with Syncthing, or directly in the file system. Pathifier notices changes on its own. Syncthing's working files are ignored; `*.sync-conflict-*` files are reported as conflicts.

- **Drag and drop** moves files and folders, with Ctrl/⌥ it copies. Between libraries of different users it always copies. On touch devices use *Copy* and *Move* in the action bar.
- **Style, name, visibility, notes** are kept per folder, file and tour. A hidden folder hides everything in it.
- **Files with several elements** open up in the tree. Single elements can be deleted or moved into a file of their own; notes and styles stay.
- **Sharing:** folders can be shared with people and groups, read-only or with write access. Copies taken from a share are private at first.
- **POIs:** right-click the map (phone: long press) to save one, or save a place you searched for. POIs have Garmin symbols and can be duplicated.
- **Only show this** (⌖) puts a tour, a group or a selection alone on the map; *Show all* or Esc brings everything back, including the previous map view.

**Planned or recorded:** Pathifier tells recordings from planned routes (GPX `<rte>`, FIT courses, tracks without real times). Planned routes are drawn hollow, are italic in the tree, have their own filter and do not count in the statistics. If it guesses wrong, correct it in the details.

**Duplicates** in your own library, such as the same tour from watch and phone, are marked red in the tree, with a note where the other one is.

## Garmin

Connect under *Account → Garmin Connect* (e-mail, password, MFA code if needed). Only the OAuth tokens are stored, encrypted; never the password. Activities are saved as FIT files in `users/<user>/garmin/` and are private. The connection uses the unofficial `garminconnect` library and can break when Garmin changes something; the rest of the app keeps running.

- **Changes in Garmin Connect** (title, type, trimmed activities) arrive with the sync. A sync you start yourself reads the whole activity list, the automatic one does so once a day. *Reload from Garmin* refreshes a single activity right away. A type you set in Pathifier takes precedence.
- **Trimmed activities:** Garmin never changes the original FIT, so Pathifier loads the edited version as GPX and keeps the FIT as `<id>.fit.orig`.
- **Link into folders:** drag Garmin activities onto a library folder. This creates a link, not a copy. If the folder is shared, others see the linked activities read-only; everything else from Garmin stays private.
- **The same tour in the library and at Garmin:** the library copy wins and counts once. *Replace the library copy with a link* tidies up older copies.
- **Activities without a track** (strength, treadmill, yoga) appear in the tree and the statistics, but not on the map.
- **Gear:** bikes and shoes from Garmin Connect, including retired ones, appear in the details and as a filter.

**Import a Garmin export** (works without a connection): request your data at Garmin under *Account → Data Management → Export Your Data* and upload the ZIP as it is. Put very large exports into `users/<user>/garmin-import/` on the server and choose *From the import folder*. Pathifier takes activities with GPS including title and type, and skips what it already has.

## Immich

Enter address and API key under *Account → Immich*. The key needs `user.read`, `asset.read`, `asset.view` and `asset.download`. It is stored encrypted and never leaves the server; previews go through a proxy. Pathifier keeps only time, place and kind of each photo and matches them to tours by time (±10 minutes). On shared tours, everyone sees their **own** photos.

- **Photos of the tours** shows the photos of the tours currently visible, **all photos** every photo with a location, filtered only by period.
- A click opens the viewer with all photos of that day. Videos are streamed only when played.
- **Search in photos:** type "snow" or "summit cross" into the map search and choose the photo search. It uses Immich's smart search, so machine learning must be running there. Results come sorted by similarity, 100 at a time. Immich's standard model understands English best.
- **Correct photo locations** is for camera photos without GPS to which you gave one location in bulk. Pathifier moves them to where you were at the time they were taken. It **writes to Immich**, but only after a dry run with previews and a confirmation, and every run can be undone. The key additionally needs `asset.update`. If the camera's clock was wrong, the new places will be too; the sketch in the dry run shows this.

## Map

**Tools** at the right edge: my location (needs HTTPS; stays in the browser), map layers, lines/heatmap/tiles, photos, radius, 3D.

- **Layers:** map, satellite or plain background; on top hillshade, contour lines, signposted hiking, cycling and MTB routes, and places to eat.
- **Filters** can be combined and take effect immediately, because they run in the browser. They also apply to the statistics and can be saved as **smart folders**. Tours without a value (no elevation, no weather) drop out as soon as you filter by it.
- **Time of day** works by the clock or by the position of the sun at the place and date of the tour. You choose whether a tour must be under way at some point in the window, lie fully inside it, or cover it throughout.
- **Explored tiles:** a grid of zoom level 14 (about 1.6 km in Central Europe), as in VeloViewer, Squadrats or StatsHunters. The orange frame is your largest complete square, orange tiles are missing for the next one.
- **Radius:** draw a circle and see which tours pass through it, when and by what means.
- **Search** finds your own tours and places from OpenStreetMap. Requests go through the Pathifier server, so users' IP addresses stay there.

### Weather

Recorded tours get their weather from [Open-Meteo](https://open-meteo.com) in the background: condition, temperature, precipitation and wind during the hours of the tour. Only a location rounded to about 5 km and the dates are sent, never tracks or names. The first run can take a while with a large collection.

### Local maps

Instead of the online map, users can choose a local one under *Account → Map*, once the admin has put PMTiles files into `$PATHIFIER_DATA_DIR/tiles/`:

| File | Content |
|---|---|
| `basemap.pmtiles` | Vector map in the Protomaps schema, e.g. `pmtiles extract https://build.protomaps.com/<date>.pmtiles basemap.pmtiles --bbox=5.5,45.5,17.5,55.2` |
| `terrain.pmtiles` | optional: elevation model (terrarium/mapbox) for 3D, hillshade and contour lines |
| `satellite.pmtiles` | optional: aerial images |
| `basemap.style.json` | optional: your own MapLibre style; sources may use `pmtiles:///tiles/basemap.pmtiles` |
| `fonts/`, `sprites/` | optional: fonts and sprites for labels offline |

Esri's terms of use apply to the default aerial images. Alternatives can be set with `PATHIFIER_SATELLITE_URL`.

## Statistics

**Tours:** totals, charts per week, month, quarter or year by type, a calendar, records, and training load. A click on a bar lists the tours behind it. Everything is calculated in the browser.

- **Training load** by type, effect, heart rate zones or calories, with acute (7 days) against chronic load (28 days). Garmin's value is used if there is one, otherwise an estimate from heart rate.
- **Fitness on your home loops:** metres per heartbeat on the same loop, with a trend line.
- **Intensity distribution:** share of easy, moderate and hard training.
- **Consistency:** active weeks, streaks, longest break.

**Health** (with Garmin): resting heart rate, HRV, weight and body composition, VO2max, sleep score, blood pressure and steps, over 30 days or the entire history, optionally with a moving average. HRV appears only if your watch records it. **Recovery after training** shows how HRV, resting heart rate and sleep react the morning after hard and easy days. Older values are fetched sync by sync, with at most 150 requests each. Health values are private and cannot be shared.

## Groups and segments

At least three recorded tours on the same route in the same direction form a **group** automatically, across library and Garmin. The group shows them on a map, in a chart and in a table.

- **Merge** variants of the same route; new tours of either variant end up in the merged group.
- **Segments:** choose *Select segment* and tap start (A) and end (B). Pathifier shows time, gap to the best time, speed, heart rate and power for every tour. Saved as a favourite, a segment searches *all* your tours that ride it from A to B.
- **Race:** tick tours in the table and let them start at the same time, over the whole route or just the segment.

## Replay

**▶** in the details flies along the tour, over aerial images and in 3D if an elevation model is available. Speed, tilt, distance and exaggeration can be adjusted. ● records the part between the two red flags as an MP4 (1920 × 1080, upright on phones 1080 × 1920). The video is created in your browser and nothing is uploaded; keep the tab in the foreground meanwhile.

## 3D model and VR

The cube opens the filtered tours of the current map view (at most 60) as a terrain model.

- **On screen:** drag to rotate, scroll to zoom, click a tour to select it.
- **Meta Quest** (Quest browser, WebXR): in VR or on your table in mixed reality. The left stick flies where you look, the right one turns and zooms, the grip grabs the model, with both hands you resize and tilt it. A panel on the controller shows all buttons.
- **Android phone** (Chrome): *On the table*, move the phone slowly until the green ring appears, then tap.

## Development

```bash
uv sync
export PATHIFIER_SECRET_KEY=$(python -c "import secrets; print(secrets.token_urlsafe(48))")
export PATHIFIER_ADMIN_USER=admin PATHIFIER_ADMIN_PASSWORD='a-long-password'
uv run python -m app.main          # http://localhost:8080, data in ./data
uv run pytest                      # needs Node for the JavaScript tests
uv run ruff check . && uv run ruff format .
```

Test data (1000 tracks, 5000 activities, 500 POIs, and tricky cases):

```bash
uv run python -m tests.synth --out ./data --user admin
uv run python -m tests.tiles_fake --out ./data/tiles --bbox 10.3,51.7,11.0,52.0   # local test map
uv run python -m tests.immich_fake --data ./data                                  # Immich stand-in
```

**Translations:** the German texts in the code are the keys. English lives in `app/lang/en.py` (server) and `app/static/js/pathifier_lang_en.js` (browser); `tests/test_i18n.py` reports texts without a translation. How it works is described at the top of `app/i18n.py`.

[Architecture](ARCHITECTURE.md), [routing](ROUTING.md) and [roadmap](ROADMAP.md) are in German.
