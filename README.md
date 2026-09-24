# Pathifier

> All your tracks, one map – selbstgehosteter Webdienst für GPX-Tracks, Garmin-FIT-Aktivitäten und POIs.

Stand: **Phase 6 (Dashboard)** – Statistik mit Jahres-/Monatswerten nach Typ, Kalender und Rekorden; 3D-Gelände, Relief, Heatmap und lokale PMTiles-Karten aus Phase 5, Immich-Fotos aus Phase 4, Garmin-Sync aus Phase 3, Organisation (Stile, Ausblenden, Notizen, Smart Folders, Freigaben, Export) aus Phase 2 und – Ordner-Bibliothek mit Watcher/Rescan, Parser für GPX/KML/KMZ/GeoJSON,
Übersichtskarte mit Live-Filtern, Baum mit Dateioperationen, Detaildialog mit verknüpften Diagrammen.
Details: [`docs/SPEC.md`](docs/SPEC.md), [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md), [`docs/ROADMAP.md`](docs/ROADMAP.md).

## Entwicklung

```bash
uv sync
export PATHIFIER_SECRET_KEY=$(python -c "import secrets; print(secrets.token_urlsafe(48))")
export PATHIFIER_ADMIN_USER=admin PATHIFIER_ADMIN_PASSWORD='ein-langes-passwort'
uv run python -m app.main          # http://localhost:8080, Daten in ./data
uv run pytest
uv run ruff check . && uv run ruff format .
```

## Konfiguration

| Variable | Default | Zweck |
|---|---|---|
| `PATHIFIER_SECRET_KEY` | – (Pflicht, ≥ 32 Zeichen) | Wurzelschlüssel für Sessions und später Token-Verschlüsselung. Nach Inbetriebnahme nicht mehr ändern. |
| `PATHIFIER_ADMIN_USER` / `PATHIFIER_ADMIN_PASSWORD` | – | Legt beim **ersten** Start (leere Benutzertabelle) den Admin an. Danach entfernen. |
| `PATHIFIER_DATA_DIR` | `./data` (Container: `/data`) | SQLite-Index, Benutzerordner, Caches |
| `PATHIFIER_HOST` / `PATHIFIER_PORT` | `0.0.0.0` / `8080` | Bind-Adresse |
| `NICEGUI_STORAGE_PATH` | `.nicegui` (Container: `/data/.nicegui`) | Session-Speicher von NiceGUI |
| `PATHIFIER_MAP_STYLE_URL` | OpenFreeMap „liberty“ | MapLibre-Style der Basiskarte (lädt der Browser direkt beim Anbieter) |
| `PATHIFIER_WATCH` | `true` | Dateisystem-Watcher (inotify). Auf NFS wirkungslos, dort greift der Rescan. |
| `PATHIFIER_RESCAN_INTERVAL` | `300` | Sekunden zwischen Polling-Rescans (`0` = aus) |
| `PATHIFIER_WORKERS` | `min(4, CPUs)` | Prozesse fürs Parsen |
| `PATHIFIER_MAX_UPLOAD_MB` | `200` | Maximale Größe pro hochgeladener Datei/ZIP |
| `PATHIFIER_GARMIN_SYNC_INTERVAL` | `21600` | Sekunden zwischen automatischen Garmin-Syncs (`0` = nur manuell) |
| `PATHIFIER_GARMIN_DOWNLOAD_DELAY_MS` | `1000` | Pause zwischen zwei Aktivitäts-Downloads (schont Garmins Rate-Limit) |
| `PATHIFIER_IMMICH_URL` | – | Vorschlag für die Immich-Adresse im Konto (jeder User kann eine eigene angeben) |
| `PATHIFIER_IMMICH_SYNC_INTERVAL` | `900` | Sekunden zwischen Abgleichen des Foto-Index (`0` = nur manuell) |
| `PATHIFIER_DEM_URL` | AWS Terrain Tiles | Höhenmodell-Kacheln für 3D und Relief (`{z}/{x}/{y}`, lädt der Browser direkt); leer = nur lokal |
| `PATHIFIER_DEM_ENCODING` | `terrarium` | Kodierung dieser Kacheln (`terrarium` oder `mapbox`) |
| `PATHIFIER_DEM_MAXZOOM` | `15` | Höchste Zoomstufe dieser Kacheln |
| `PATHIFIER_OVERVIEW_TOLERANCE_M` | `10` | Vereinfachung der Übersichtsgeometrie. Größer = kleinere Übersicht. Wirkt auf neu eingelesene Dateien. |

## Docker

```bash
cp .env.example .env               # Schlüssel und Admin eintragen
docker compose up --build
```

Healthcheck: `GET /healthz`. Im Nginx Proxy Manager Websocket-Support aktivieren.
Der Container läuft als UID/GID 1000 (Build-Args `UID`/`GID` oder `user:` in `compose.yaml`
an den Besitzer von `./data` anpassen, wichtig bei NFS).

## Bibliothek

Pro Benutzer liegt die Bibliothek unter `$PATHIFIER_DATA_DIR/users/<benutzer>/library/` – beliebig
verschachtelte Ordner mit GPX, KML, KMZ und GeoJSON. Befüllen per Upload/ZIP in der WebUI, per
Syncthing oder direkt im Dateisystem; Änderungen erkennt der Watcher bzw. der Rescan.
Syncthing-Artefakte (`.stfolder`, `.syncthing.*.tmp`, …) werden ignoriert, `*.sync-conflict-*`
erscheinen als Konflikt in der Seitenleiste.

## Garmin

In der Seitenleiste unter „Garmin“ verbinden (E-Mail, Passwort, ggf. MFA-Code). Gespeichert werden nur
die OAuth-Tokens, verschlüsselt mit einem aus `PATHIFIER_SECRET_KEY` abgeleiteten Schlüssel – ändert
sich der Schlüssel, muss neu verbunden werden. Die Aktivitäten landen als FIT unter
`$PATHIFIER_DATA_DIR/users/<benutzer>/garmin/` und sind privat. `garminconnect` ist inoffiziell und
kann bei Änderungen durch Garmin jederzeit brechen; der Rest der App läuft dann unverändert weiter.

## Immich

Unter **Konto → Immich** Adresse und API-Schlüssel eintragen (in Immich: *Kontoeinstellungen →
API-Schlüssel*, Rechte `user.read`, `asset.read`, `asset.view`, `asset.download`). Der Schlüssel wird
verschlüsselt gespeichert und verlässt den Server nie: Vorschaubilder laufen über einen Proxy
(`/api/immich/…`), das Original erst auf Klick. Pathifier merkt sich pro User nur Zeit, Ort und Art
der Fotos und ordnet sie über den Zeitraum den Touren zu (±10 min). Bei geteilten Touren sieht jeder
seine **eigenen** Fotos aus dem Zeitraum. Getestet gegen einen Fake-Server (`tests/immich_fake.py`,
lokal startbar mit `uv run python -m tests.immich_fake --data ./data`), noch nicht gegen ein echtes Immich.

## Statistik

Oben rechts **Statistik** (`/stats`): Touren, Kilometer, Höhenmeter und Zeit für den gewählten Filter,
km/hm/Touren/Stunden pro Jahr oder Monat nach Typ (auch als Tabelle), ein Kalender mit aktiven Tagen
und Rekorde (längste Tour, meiste Höhenmeter, schnellste Tour, aktivster Monat, längste Serie).
Gefiltert wird mit derselben Logik wie auf der Karte; „Kartenfilter“ übernimmt den zuletzt auf der
Karte eingestellten Filter, Smart Folders lassen sich direkt anwenden. Berechnet wird im Browser aus
den ohnehin geladenen Kartendaten – die Seite kostet kaum Server-Upload.

## Karten: 3D, Relief, Heatmap, lokale PMTiles

Rechts auf der Karte: **3D** (Gelände mit Überhöhung 1–3×, Tracks liegen auf dem Gelände; kippen mit
rechter Maustaste bzw. zwei Fingern), **Relief** (Schummerung) und **Heatmap** (über alle gerade
gefilterten Touren). Die Detailkarte hat 3D und Relief ebenfalls. Alles läuft im Browser; die
Einstellungen merkt sich der Browser.

Unter **Konto → Karte** wählt jeder User zwischen der Online-Karte (Standard, Kacheln direkt vom
Anbieter) und einer **lokalen Karte**. Dafür legt der Admin PMTiles-Extrakte nach
`$PATHIFIER_DATA_DIR/tiles/`:

| Datei | Inhalt |
|---|---|
| `basemap.pmtiles` | Vektorkarte im Protomaps-Schema, z. B. `pmtiles extract https://build.protomaps.com/<datum>.pmtiles basemap.pmtiles --bbox=5.5,45.5,17.5,55.2` (DACH) |
| `terrain.pmtiles` | optional: Höhenmodell (terrarium/mapbox-PNG oder -WebP) für 3D/Relief ohne Drittanbieter; die Kodierung steht in den Metadaten (`encoding`) |
| `basemap.style.json` | optional: eigener MapLibre-Style statt des generierten Protomaps-„light“; Quellen dürfen `pmtiles:///tiles/basemap.pmtiles` verwenden |
| `fonts/`, `sprites/` | optional: Schriften und Sprites für Beschriftungen offline (sonst von protomaps.github.io) |

Der Server liefert die Dateien mit HTTP-Range-Requests aus (`/tiles/…`, nur angemeldet). Tiles werden
nie massenhaft von OSM geladen. Ausprobieren ohne echten Extrakt:
`uv run python -m tests.tiles_fake --out ./data/tiles --bbox 10.3,51.7,11.0,52.0` (synthetische
Karte; mit `--aws-dem` echtes Gelände für die Box).

## Testdaten

Synthetischer Datensatz im `/data`-Layout (deterministisch per Seed):

```bash
uv run python -m tests.synth --out ./data --user admin     # 1000 Tracks, 5000 FIT, 500 POIs
uv run python -m tests.synth --help
```

Enthält neben der Masse gezielt Sonderfälle: Dateien mit mehreren Tracks und Wegpunkten,
geplante Routen ohne Zeitstempel, KML, Locus-Icons, Pendel-Serien, GPX-Exporte von
Garmin-Aktivitäten (Dedup), Pausen, GPS-Höhenrauschen und Syncthing-Artefakte.
