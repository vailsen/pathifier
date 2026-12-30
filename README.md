<div align="center">

# Pathifier

**All your tracks, one map.**

All your Garmin activities, GPX tracks and photos on one map at the same time –<br>
with filters for true data junkies, a health dashboard and a route planner. Self-hosted.

[Filters](#filters-down-to-the-sunrise) · [Dashboard](#the-dashboard) · [Groups & segments](#groups-segments-races) · [Map](#heatmap-tiles-radius) · [3D, replay & VR](#3d-replay-and-vr) · [Photos](#your-immich-photos-on-the-map) · [Route planner](#the-route-planner) · [Installation](#installation)

English · [Deutsch](README.de.md)

</div>

![Map with about 1000 tours in the Alps, sidebar and filters on the left](docs/screenshots/map.webp)

## Why Pathifier exists

Garmin Connect, Strava and the like mostly show you your activities one by one: tap one, look at its map, go back, tap the next. That leaves the really interesting questions open:

- Where have I been – and where have I never been?
- Which hikes with more than 1000 m of ascent did I do in autumn, in sunshine?
- What did I ride on the old bike, and what on the new one?
- Am I getting faster on my home loop, or does it just feel that way?

Pathifier puts **everything on one map at the same time** and lets you filter, group and compare it: by year, by any period you choose, and by almost everything your watch records. Thousands of tours respond instantly, because the filtering happens in your browser. The data stays on your own server.

## Filters, down to the sunrise

![Filter panel with length, ascent, time of day and weather; the map shows 172 of 1001 tours](docs/screenshots/filters.webp)

All filters can be combined, and the map reacts right away:

| Filter | What it does |
|---|---|
| **Period** | a slider with histogram, from a single month to all years |
| **Type** | cycling, mountain biking, hiking, running, trail running, walking, skiing, water … |
| **Length & duration** | kilometres and hours, from–to |
| **Ascent & speed** | metres climbed and average speed while moving |
| **Time of day** | by the clock or by the **sun**: sunrise, daytime, sunset, night – calculated for the place and date of each tour |
| **Weather** | sun, clouds, fog, rain, snow, thunderstorm and temperature *during the tour* |
| **Gear** | every bike and every shoe from Garmin Connect, including retired ones |
| **Source** | library, Garmin, planned routes |

Save a good combination as a **smart folder** ("Winter runs below 0 °C"). It fills itself with new tours, and the statistics understand it too.

## The dashboard

![Statistics with totals and kilometres per month by type](docs/screenshots/dashboard.webp)

Kilometres, ascent, hours and training load by month or year, plus records, streaks and a calendar. Click a bar to see the tours behind it. The filters work here as well.

**Fitness on your home loops** works out how many metres you cover per heartbeat, always on the same route. Over the years this shows whether you are getting fitter, without any lab test.

![Intensity distribution, fitness on the home loop with trend line, and calendar](docs/screenshots/analysis.webp)

**Your health data from Garmin** sits right next to it: resting heart rate, HRV, sleep, VO2max, weight and body composition, blood pressure and steps, over 30 days or your entire history. *Recovery after training* shows how your body responds to hard days.

![Health dashboard with resting heart rate, HRV, weight and VO2max over one year](docs/screenshots/health.webp)

## Groups, segments, races

Once you have done the same route three times, Pathifier notices and turns it into a **group**: your commute, your home loop, your favourite trail.

Tap the start and end of a climb on the map and you have your own **segment**, with best time, gap, speed and heart rate for every single tour. Saved as a favourite, it searches all your tours.

![A segment from A to B with elevation profile and times over the years](docs/screenshots/segment.webp)

Or **race** against yourself: tick a few tours and they all start at the same time.

![Race between five runs of the same route with a ranking](docs/screenshots/race.webp)

## Heatmap, tiles, radius

| Heatmap | Explored tiles |
|---|---|
| ![Heatmap around Innsbruck](docs/screenshots/heatmap.webp) | ![Explored tiles with the largest square](docs/screenshots/tiles.webp) |
| Where you go most often, for any filter. | Which areas you already know, your largest square, and the tiles missing for the next one. |

**Radius:** draw a circle, and Pathifier shows how often, when and by what means you passed through it.

![Circle 1 km across: 814 tours on 699 days, broken down by type](docs/screenshots/radius.webp)

## 3D, replay and VR

![Satellite map in 3D with all tours on the terrain](docs/screenshots/map-3d.webp)

**Replay:** the camera flies along your tour, showing elevation, gradient, speed and heart rate. One click turns it into a video, made entirely in your browser.

![Replay of a hike over aerial images with live values and elevation profile](docs/screenshots/replay.webp)

**VR and mixed reality:** your tours as a terrain model. Turn it on your screen, put it on the kitchen table with your phone, or fly through it with a Meta Quest.

![3D terrain model with tours in the Stubaital](docs/screenshots/3d-vr.webp)

## Your Immich photos on the map

![Map of the Dolomites with photos along the tours](docs/screenshots/immich-photos.webp)

Connect your [Immich](https://immich.app), and your photos appear where you took them and in the details of the matching tour. Photos without GPS are placed on the track by the time they were taken. Search for "summit cross" or "snow" to see the pictures together with the tours they come from.

![Tour details with photos, map, elevation profile, weather, gear and heart rate zones](docs/screenshots/tour-details.webp)

## The route planner

You are somewhere you have never been and want a nice loop? Say what you are after:

- **Length and ascent**, for example 20 km with 800 m of climbing
- **Hiking, mountain hiking, running, trail running, cycling, road bike, gravel or MTB**
- **Direction**, or points you want to pass
- **New or known:** only paths you have never taken, or rather the familiar ones
- **Places to eat:** huts, inns, beer gardens and cafés, matched to their opening hours if you like
- Collect **new tiles**

Pathifier suggests several round trips:

![Four suggestions for 20 km and 800 m of ascent around Lenggries](docs/screenshots/planner-suggestions.webp)

Pick one and drag it into shape. You see the elevation profile, the surface and the steepest part at once, along with the duration at **your** pace and how much of it is new to you. Then export it as GPX or as a FIT course for your watch.

![Chosen route with a food stop, elevation profile, surface and 100 percent new paths](docs/screenshots/planner-route.webp)

## And also

- **Library** for GPX, KML, KMZ and GeoJSON with folders, colours, notes and drag & drop, filled by Syncthing if you like
- **Garmin sync** in the background, or import of the complete Garmin export without any connection
- **Several users**, sharing with people and groups, sign-in with local accounts, OpenID Connect or Authelia
- **Satellite, hillshade, contour lines**, hiking and cycling routes as layers, maps from your own server if you want
- **Light and dark**, in **English and German**
- **Made for phones** and installable as an app (PWA)

![Map, filters, route planner and statistics on a phone](docs/screenshots/phone.webp)

## Installation

You need Docker with Compose, on a PC, a NAS or a small server. The images run on Intel/AMD and ARM (e.g. a Raspberry Pi with a 64-bit system).

**1. Create a folder with two files**

```bash
mkdir -p pathifier/data && cd pathifier
curl -fO https://raw.githubusercontent.com/vailsen/pathifier/main/compose.yaml
curl -fo .env https://raw.githubusercontent.com/vailsen/pathifier/main/.env.example
```

**2. Fill in `.env`**

```bash
PATHIFIER_SECRET_KEY=        # paste the output of: openssl rand -base64 48
PATHIFIER_ADMIN_USER=admin
PATHIFIER_ADMIN_PASSWORD=    # at least 10 characters, without $ or #
```

Keep the key: it encrypts the stored Garmin and Immich access.

**3. Start**

```bash
docker compose up -d
```

Open `http://localhost:8080` (or your server's address with port 8080) and sign in.

**4. Add your tours**, one way or all of them:

- **Garmin:** *Account → Garmin Connect*. The first sync downloads about one activity per second.
- **Files:** upload GPX, KML, GeoJSON or a whole ZIP with ⤒ in the sidebar.
- **Garmin export:** import the ZIP that Garmin sends you, see the [manual](docs/MANUAL.md#garmin).

**Photos:** connect your server under *Account → Immich*.

### Route planner (optional)

It runs as a second container and needs about 1 GB of additional RAM:

```bash
docker compose --profile routing up -d
```

Then open **Route planner** in the user menu, enter `http://brouter:17777`, load the regions you need and enable the planner.

### Good to know when running it

- **It does not start?** `docker compose logs pathifier` tells you why. On Linux, `data` must belong to UID 1000: `sudo chown 1000:1000 data`.
- **Update:** `docker compose pull && docker compose up -d`. With the route planner, write `docker compose --profile routing` both times.
- **Build it yourself:** clone the repository and start with `docker compose up -d --build` (needs Buildx).
- **From the internet or as a phone app:** put it behind a reverse proxy with HTTPS and WebSocket support. "My location" and installing the app only work with HTTPS.

All settings, single sign-on and backups are explained in the [manual](docs/MANUAL.md).

## Your data

Tours, health data and the photo index live on your server. Of your Garmin login, only the access tokens are stored, encrypted. Some features ask other services:

| Service | What for | What is sent |
|---|---|---|
| Garmin Connect | sync | only if you connect your account |
| OpenFreeMap, Esri, AWS Terrain, Waymarked Trails | maps, aerial images, terrain | the map section you look at, directly from the browser |
| Open-Meteo | weather of a tour | a location rounded to about 5 km, and the date |
| Photon / Nominatim | place search | your search text and the rough map position |
| Overpass | places to eat | the area searched |
| brouter.de | map data for the planner | which regions you load |

Weather, place search and places to eat can be switched off, and maps and terrain can be served locally.

## Good to know

- The Garmin connection uses an **unofficial interface** and may fail when Garmin changes something. Everything else keeps working.
- Pathifier plans and analyses, but it does not navigate.

## Technology

Python and [NiceGUI](https://nicegui.io), [MapLibre GL JS](https://maplibre.org), three.js, ECharts, SQLite. Routing by [BRouter](https://github.com/abrensch/brouter). Map data © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors.

Want to contribute? See [Manual → Development](docs/MANUAL.md#development).

## License

[MIT](LICENSE). Bundled libraries keep their own licenses, see [`app/static/vendor/VERSIONS`](app/static/vendor/VERSIONS).

---

<sub>The screenshots show invented demo data. [Image credits](docs/screenshots/CREDITS.md). Pathifier is an independent project and is not affiliated with Garmin, Strava, Immich or Meta.</sub>
