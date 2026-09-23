# Pathifier

> All your tracks, one map – selbstgehosteter Webdienst für GPX-Tracks, Garmin-FIT-Aktivitäten und POIs.

Stand: **Phase 4 (Immich)** – Fotos zur Tour in der Galerie und als Kartenlayer; Garmin-Sync aus Phase 3, Organisation (Stile, Ausblenden, Notizen, Smart Folders, Freigaben, Export) aus Phase 2 und – Ordner-Bibliothek mit Watcher/Rescan, Parser für GPX/KML/KMZ/GeoJSON,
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

## Testdaten

Synthetischer Datensatz im `/data`-Layout (deterministisch per Seed):

```bash
uv run python -m tests.synth --out ./data --user admin     # 1000 Tracks, 5000 FIT, 500 POIs
uv run python -m tests.synth --help
```

Enthält neben der Masse gezielt Sonderfälle: Dateien mit mehreren Tracks und Wegpunkten,
geplante Routen ohne Zeitstempel, KML, Locus-Icons, Pendel-Serien, GPX-Exporte von
Garmin-Aktivitäten (Dedup), Pausen, GPS-Höhenrauschen und Syncthing-Artefakte.
