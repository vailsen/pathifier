# Pathifier

> All your tracks, one map – selbstgehosteter Webdienst für GPX-Tracks, Garmin-FIT-Aktivitäten und POIs.

Stand: **Phase 7 (Härtung)** – Anmeldung über Authelia (Forward-Auth oder OpenID Connect), automatische Datenbank-Sicherungen, System-Seite für Admins; Statistik aus Phase 6, 3D-Gelände, Relief, Heatmap und lokale PMTiles-Karten aus Phase 5, Immich-Fotos aus Phase 4, Garmin-Sync aus Phase 3, Organisation (Stile, Ausblenden, Notizen, Smart Folders, Freigaben, Export) aus Phase 2 und – Ordner-Bibliothek mit Watcher/Rescan, Parser für GPX/KML/KMZ/GeoJSON,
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
| `PATHIFIER_GEOCODER` | `photon` | Standard der Ortssuche: `photon`, `nominatim` oder `off` (abgeschaltet); jeder User kann unter Konto → Karte umstellen |
| `PATHIFIER_PHOTON_URL` | `https://photon.komoot.io` | Photon-Server (öffentlich oder selbst gehostet) |
| `PATHIFIER_NOMINATIM_URL` | `https://nominatim.openstreetmap.org` | Nominatim-Server (Ausweichdienst) |
| `PATHIFIER_GEOCODER_CONTACT` | – | Kontakt (E-Mail) für die Nominatim-Nutzungsrichtlinie, wird im User-Agent mitgeschickt |
| `PATHIFIER_BACKUP_INTERVAL` | `86400` | Sekunden zwischen automatischen Datenbank-Sicherungen (`0` = aus), s. [`docs/BACKUP.md`](docs/BACKUP.md) |
| `PATHIFIER_BACKUP_KEEP` | `7` | So viele Sicherungen bleiben erhalten |
| `PATHIFIER_BACKUP_DIR` | `$PATHIFIER_DATA_DIR/backups` | Ziel der Sicherungen |
| `PATHIFIER_AUTH_MODE` | `local` | `local`, `header` (Authelia Forward-Auth) oder `oidc` (OpenID Connect), s. „Anmeldung“ |
| `PATHIFIER_AUTH_LOCAL_LOGIN` | `true` | Lokale Konten zusätzlich zur zentralen Anmeldung erlauben (Notzugang für den Admin) |
| `PATHIFIER_AUTH_AUTOCREATE` | `true` | Bei der ersten zentralen Anmeldung automatisch ein Konto anlegen |
| `PATHIFIER_AUTH_ADMIN_GROUP` | – | Gruppe (Authelia), deren Mitglieder Admins sind; der letzte aktive Admin bleibt immer Admin |
| `PATHIFIER_AUTH_LOGOUT_URL` | – | Wohin „Abmelden“ führt, um auch die Authelia-Sitzung zu beenden, z. B. `https://auth.example.org/logout` |
| `PATHIFIER_TRUSTED_PROXIES` | – | Nur `header`: Adresse(n)/Netze des Reverse Proxys, von denen die Header geglaubt werden (Pflicht) |
| `PATHIFIER_AUTH_HEADER_USER` / `…_GROUPS` | `Remote-User` / `Remote-Groups` | Nur `header`: Namen der Header |
| `PATHIFIER_PUBLIC_URL` | – | Nur `oidc`: öffentliche Adresse, z. B. `https://pathifier.example.org` (für die Redirect-URI) |
| `PATHIFIER_OIDC_ISSUER` / `…_CLIENT_ID` / `…_CLIENT_SECRET` | – | Nur `oidc`: Anbieter und Client |
| `PATHIFIER_OIDC_SCOPES` | `openid profile email groups` | Angefragte Scopes |
| `PATHIFIER_OIDC_TOKEN_AUTH` | `client_secret_basic` | oder `client_secret_post` |
| `PATHIFIER_OIDC_NAME` | `Authelia` | Beschriftung des Anmelde-Buttons |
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

Im Baum lassen sich Dateien und Ordner per Drag & Drop verschieben; mit gedrückter Strg-/⌥-Taste
wird kopiert, in fremde Bibliotheken (Freigabe mit Schreibrecht) und aus ihnen heraus immer. Auf
Touch-Geräten gibt es dafür „Kopieren“ und „Verschieben“ in der Aktionsleiste. Kopien aus
Freigaben (Leserecht genügt) nehmen Notizen, Typ und Stile mit und sind zunächst privat. Die
Sortierung (Dateien nach Name, Datum, Länge oder Anstieg; Ordner nach Name oder Erstelldatum) wählt
jeder Benutzer über das Sortier-Symbol; sie wird gespeichert.

## Garmin

In der Seitenleiste unter „Garmin“ verbinden (E-Mail, Passwort, ggf. MFA-Code). Gespeichert werden nur
die OAuth-Tokens, verschlüsselt mit einem aus `PATHIFIER_SECRET_KEY` abgeleiteten Schlüssel – ändert
sich der Schlüssel, muss neu verbunden werden. Die Aktivitäten landen als FIT unter
`$PATHIFIER_DATA_DIR/users/<benutzer>/garmin/` und sind privat. `garminconnect` ist inoffiziell und
kann bei Änderungen durch Garmin jederzeit brechen; der Rest der App läuft dann unverändert weiter.

Liegt dieselbe Tour auch in der Bibliothek (Start ±3 min, ähnliche Dauer, gleicher Startpunkt),
gewinnt die Bibliotheks-Kopie: Nur sie erscheint auf der Karte und zählt in der Statistik. Die
Garmin-Aktivität bleibt im Garmin-Baum, markiert mit „in der Bibliothek“; im Detaildialog sind beide
verlinkt.

## Immich

Unter **Konto → Immich** Adresse und API-Schlüssel eintragen (in Immich: *Kontoeinstellungen →
API-Schlüssel*, Rechte `user.read`, `asset.read`, `asset.view`, `asset.download`). Der Schlüssel wird
verschlüsselt gespeichert und verlässt den Server nie: Vorschaubilder laufen über einen Proxy
(`/api/immich/…`), das Original erst auf Klick. Pathifier merkt sich pro User nur Zeit, Ort und Art
der Fotos und ordnet sie über den Zeitraum den Touren zu (±10 min). Bei geteilten Touren sieht jeder
seine **eigenen** Fotos aus dem Zeitraum. Getestet gegen einen Fake-Server (`tests/immich_fake.py`,
lokal startbar mit `uv run python -m tests.immich_fake --data ./data`), noch nicht gegen ein echtes Immich.

## Suche

Das Suchfeld oben auf der Karte findet eigene Touren (sofort, im Browser) und Orte aus
OpenStreetMap: Gipfel, Hütten, Orte, Adressen. Standard ist **Photon** (Vorschläge beim Tippen,
bevorzugt in der Nähe des Kartenausschnitts). Unter **Konto → Karte** lässt sich auf
**OpenStreetMap Nominatim** umstellen – dort wird wegen der Nutzungsrichtlinie erst mit Enter
gesucht, höchstens einmal pro Sekunde. Fällt der gewählte Dienst aus, springt beim Suchen mit
Enter der andere ein. Alle Anfragen laufen über den Pathifier-Server (die IP-Adressen der
Nutzer bleiben dort, Ergebnisse werden 24 h gecacht). Wer ganz ohne Drittanbieter auskommen
will, setzt `PATHIFIER_PHOTON_URL` auf einen eigenen Photon-Server.

## Anmeldung über Authelia

Standard sind lokale Konten. Zwei Wege, die doppelte Anmeldung hinter Authelia zu sparen:

**Forward-Auth (`PATHIFIER_AUTH_MODE=header`)** – Nginx Proxy Manager fragt Authelia und reicht
`Remote-User`/`Remote-Groups` an Pathifier weiter. `PATHIFIER_TRUSTED_PROXIES` auf die Adresse
setzen, unter der der Proxy den Container erreicht (z. B. `172.18.0.0/16` im Docker-Netz):
Header von anderen Absendern werden ignoriert. Der Proxy muss die Header aus eingehenden
Anfragen immer überschreiben (Authelia-Standard-Snippet).

**OpenID Connect (`PATHIFIER_AUTH_MODE=oidc`)** – Authelia als OIDC-Provider, Client z. B.:

```yaml
identity_providers:
  oidc:
    clients:
      - client_id: pathifier
        client_secret: '$pbkdf2-sha512$...'      # Hash des PATHIFIER_OIDC_CLIENT_SECRET
        redirect_uris: ['https://pathifier.example.org/auth/oidc/callback']
        scopes: [openid, profile, email, groups]
        require_pkce: true
        pkce_challenge_method: S256
        token_endpoint_auth_method: client_secret_basic
```

In beiden Fällen legt Pathifier beim ersten Login ein Konto an (Benutzername = Authelia-Name,
er wird zum Ordnernamen), verknüpft ein bestehendes lokales Konto gleichen Namens und setzt das
Admin-Recht nach `PATHIFIER_AUTH_ADMIN_GROUP`. Deaktivierte Konten bleiben gesperrt. Solche
Konten haben kein lokales Passwort. Getestet gegen einen Fake-Anbieter und per Header-Probe,
noch nicht gegen ein echtes Authelia.

## Sicherung und System

Pathifier sichert `index.sqlite` täglich konsistent nach `data/backups/` (Details, PBS und
Wiederherstellung: [`docs/BACKUP.md`](docs/BACKUP.md)). Admins finden unter **System** (Menü
oben rechts) laufende und letzte Jobs, den Zustand von Scan, Garmin und Immich pro Benutzer,
unlesbare Dateien und Sync-Konflikte, Warnungen aus dem Protokoll sowie „Jetzt sichern“.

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
