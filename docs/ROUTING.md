# Pathifier – Routenplaner (Umsetzungsplan)

> Planen wie bei komoot, aber mit dem, was komoot nicht kann: **Vorgabe von Länge, Höhenmetern
> und Richtung**, Planung **mit den eigenen Daten** (Neues entdecken oder Bewährtes fahren,
> fehlende Kacheln einsammeln) und **Dauer aus dem eigenen Tempo**.

Status: **R0–R4 umgesetzt** (Branch `feat/routing-r0`), R5 teilweise (siehe §11). Abweichungen vom
ursprünglichen Plan stehen unten unter „Stand der Umsetzung“. Dieser Plan war die Vorlage für die Umsetzung. Punkte mit
**⚠ prüfen** sind Annahmen, die vor bzw. während der Umsetzung verifiziert werden müssen. Fällt eine
davon um, ist die genannte Ausweichlösung zu nehmen und dieser Plan anzupassen.

---

## 1. Umfang

### Drin
- Eigener **Planungs-Workflow** (eigene Seite, nicht im Haupt-UI): Start, Ziel und Zwischenpunkte setzen,
  **Zwischenpunkt einfügen durch Klick auf die Route**, Punkte ziehen (Neuberechnung nach dem Loslassen),
  Rundtour schließen, Rückgängig/Wiederholen.
- **Rundtour-Generator**: Länge, Höhenmeter, Richtung bzw. Richtungspunkte, Neu ↔ Bekannt, Kacheln.
  Liefert 3–5 Alternativen, die danach normal bearbeitbar sind.
- **Alle Profile**: Wandern, Bergwandern, Laufen, Trailrunning, Rad (Trekking), Rennrad, Gravel, MTB.
- **Persönliche Auswertung** jeder Route: % neu/bekannt, neue Kacheln, Dauer aus eigenem Tempo,
  Belag- und Wegtypen, Höhenprofil mit Steigung.
- **Gespeicherte Routen** („Meine Routen“), getrennt von der Bibliothek, jederzeit wieder bearbeitbar.
- **Export**: GPX und FIT-Course. Upload als Strecke zu Garmin Connect nur, falls ein kurzer Spike zeigt,
  dass es geht (§9). Sonst entfällt er ersatzlos.
- Am **Handy gleichwertig** bedienbar.
- **Optional**: Der Admin schaltet die Funktion frei (BRouter-Adresse plus Regionen). Ohne Freischaltung
  ist davon in der UI nichts zu sehen.

### Nicht drin (bewusst)
- **Navigation** / Abbiegehinweise / Live-Position während der Fahrt (out of spec).
- Live-Neuberechnung während des Ziehens (erst nach dem Loslassen).
- Eigene Routing-Engine. Die Engine ist BRouter, der Mehrwert entsteht in der Schicht darüber.
- Teilen von Routen mit Gruppen (später, s. §13).

---

## 2. Architektur im Überblick

```
Browser (Planer-Seite /plan)
  pathifier_planner.js  ── MapLibre (pathifier_style.js) + ECharts-Höhenprofil
  │   Wegpunkte, Undo/Redo, Hover-Sync, Einfügen/Ziehen: alles im Browser
  │
  │  HTTP (fetch, Brotli)          nie über den NiceGUI-Websocket (Regel 1)
  ▼
Pathifier (FastAPI /api/route/*, /api/plans/*)
  app/routing/
    service.py     RoutingService: Konfiguration, Health, Leg-Cache, Drosselung
    brouter.py     BRouterClient (httpx), Antwort → Geometrie + Kennzahlen + Way-Tags
    profiles.py    Profil-Registry, .brf-Vorlagen + Parameter → Custom-Profil-Upload
    segments.py    Regionen: rd5-Kacheln laden/aktualisieren (shared volume)
    generator.py   Rundtour-Suche (Kandidaten → routen → bewerten → verfeinern)
    known.py       Raster bekannter Strecken pro User (Häufigkeit)
    tiles.py       Kachel-Logik in Python (Port von pathifier_explore.js)
    plans.py       CRUD gespeicherter Routen, GPX schreiben
    pace.py        Dauerschätzung aus eigenem Tempo
    garmin_course.py  Upload als Garmin-Strecke
  │
  │  HTTP (intern, nicht vom Browser erreichbar)
  ▼
BRouter-Container (compose-Profil "routing")
  /segments4  ← shared volume, Pathifier schreibt die rd5-Dateien hinein
```

**Warum BRouter:** fertige Outdoor-Profile als Skripte (Belag, `tracktype`, `mtb:scale`, `sac_scale`,
Radrouten-Relationen lcn/rcn/ncn werden beim Erzeugen der rd5 auf die Wege geschrieben), Höhen bereits
in den Daten, wenig RAM, fertige Datenpakete, Custom-Profile per Anfrage, gewichtete No-Go-Bereiche.

**Harte Regeln, die hier besonders greifen:**
- Regel 1/8: Routen-Geometrien gehen per HTTP, quantisiert und komprimiert, nie über den Websocket.
- Regel 2: Einfügen, Ziehen, Hover und Undo laufen im Browser. Ein Server-Aufruf **pro losgelassenem
  Punkt**, nicht pro Mausbewegung.
- Regel 3: Generator, Known-Raster und GPX-Parsing laufen im Pool, als Hintergrundjob mit `jobs.track`.
- Regel 4: Wegpunkte, Profil und Parameter (vom User gepflegt) liegen in SQLite. Die berechnete Linie
  liegt als GPX im Dateisystem (`/data/users/<u>/plans/`, app-geschrieben wie `garmin/`).
- Regel 7: Die rd5-Daten kommen von brouter.de, nicht von OSM-Tile-Servern. Laden höchstens wöchentlich,
  nur die gewählten Kacheln, eine Datei nach der anderen.
- Regel 9: Die Planer-Seite ist von Anfang an für Touch und schmale Viewports gebaut (§6.4).

---

## 3. Admin und Freischaltung

### 3.1 Admin per `.env`
Den Bootstrap gibt es schon: `PATHIFIER_ADMIN_USER` + `PATHIFIER_ADMIN_PASSWORD` legen den Admin an,
wenn die User-Tabelle leer ist (`app/auth/bootstrap.py`). **Neu:**
- `PATHIFIER_ADMIN_USER` gilt auch, wenn es schon User gibt: Existiert ein Konto mit diesem Namen und ist
  es kein Admin, wird es beim Start zum Admin befördert (Log-Eintrag). Ein Passwort wird dabei **nicht**
  gesetzt oder geändert.
- Andere Admins werden dadurch nie herabgestuft.
- Die SSO-Gruppenlogik (`app/auth/sso.py`, `PATHIFIER_AUTH_ADMIN_GROUP`) darf den Env-Admin **nicht**
  herabstufen (wie schon „letzter Admin bleibt“).
- Tests in `tests/test_auth.py` / `tests/test_sso.py`.

### 3.2 Admin-Seite „Routenplaner“
Neue Seite `/admin/routing` (`app/ui/pages/admin_routing.py`, Eintrag im Admin-Menü neben System und Benutzer).

1. **BRouter-Adresse** (z. B. `http://brouter:17777`, frei eingebbar, auch eine IP).
   Knopf „Verbindung prüfen“ → Testanfrage (§4.3), Ergebnis mit Version und Antwortzeit.
2. **Regionen**: Karte mit dem 5°×5°-Raster der rd5-Kacheln (feiner geht BRouter nicht).
   - Antippen schaltet eine Kachel an oder aus. Voreinstellungen als Knöpfe: *DACH*, *Deutschland*,
     *Österreich*, *Schweiz*, *Alpen*.
   - Je Kachel: Größe (HEAD `Content-Length`, gecacht), Status *geladen (Stand …)* / *wird geladen x %* /
     *Fehler* / *nicht gewählt*.
   - Summe der Größe und freier Platz im Segment-Verzeichnis.
   - „Jetzt aktualisieren“ plus automatische Prüfung **wöchentlich** (HEAD `Last-Modified`/`ETag`,
     nur Geändertes neu laden).
   - Abwählen löscht die Datei (mit Bestätigung).
3. **Freischalten**-Schalter: erst möglich, wenn die Verbindung steht und mindestens eine Kachel geladen
   ist. Danach ist die Funktion **für alle User** sichtbar.
4. Optional: Grenzen (max. Generator-Läufe gleichzeitig, max. Routenlänge).

Statuszeile zusätzlich auf `/admin/system` (Dienst „Routenplaner“, wie Garmin/Immich in `admin_status.py`).

**Ablage der Einstellungen:** SQLite (`routing_config`, einzeilige Tabelle, §8). Das ist eine **bewusste
Ausnahme** von „Konfiguration nur über Env“, wie bei der Immich-Adresse: Laufzeit-Einstellung über die UI.
Env gibt es nur für Pfade und Vorgaben:

| Variable | Default | Zweck |
|---|---|---|
| `PATHIFIER_ROUTING_SEGMENTS_DIR` | `/data/routing/segments` | rd5-Ablage (shared volume mit BRouter) |
| `PATHIFIER_ROUTING_PROFILES_DIR` | `/data/routing/profiles` | erzeugte Profile (shared volume mit BRouter) |
| `PATHIFIER_BROUTER_URL` | leer | nur Vorbelegung des Felds in der Admin-Seite |
| `PATHIFIER_ROUTING_SEGMENTS_URL` | `https://brouter.de/brouter/segments4/` | Quelle der rd5 |

**BRouter auf einem anderen Host** (nur eine IP, kein gemeinsames Volume): Ist das Segment-Verzeichnis
nicht beschreibbar, zeigt die Regionen-Karte nur an, welche Kacheln BRouter beantwortet (Probe-Anfrage
je Kachel), mit dem Hinweis „Segmente werden auf dem BRouter-Host verwaltet“.

### 3.3 Feature-Gate
`RoutingService.enabled()` = freigeschaltet **und** Adresse gesetzt. Davon hängen ab: Navigationseintrag
„Planen“, Knopf auf der Übersichtskarte, Kontextmenü „Route von hier planen“, Ordner „Geplante Routen“ in der Bibliothek (früher Reiter „Routen“), alle
`/api/route/*`-Endpoints (sonst 404). Bereits gespeicherte Routen bleiben bei abgeschalteter Funktion
**sichtbar und exportierbar**, nur nicht bearbeitbar.

---

## 4. BRouter-Anbindung

### 4.1 Container
- `docker/brouter/Dockerfile`: `eclipse-temurin:21-jre-alpine` plus BRouter-Release-ZIP 1.7.10
  (Version und SHA-256 gepinnt). Start (✔ R0):
  `java -Xmx${BROUTER_XMX} -Xms128m -DmaxRunningTime=60 -DuseRFCMimeType=false -cp brouter.jar
  btools.server.RouteServer /segments4 /profiles2 /customprofiles 17777 ${BROUTER_THREADS}`.
  Vorgaben `BROUTER_XMX=1g`, `BROUTER_THREADS=4` (LXC mit 4 Kernen / 4 GB; `-Xmx2g` war für 2 GB RAM
  zu viel). Der Entrypoint kopiert bei jedem Start BRouters Standardprofile **und `lookups.dat`** (muss
  zur jar-Version passen) nach `/profiles2` und läuft danach als `PUID:PGID` (= User von Pathifier,
  1000), damit beide Container dieselben Dateien schreiben bzw. lesen können.
- `compose.yaml`: Dienst `brouter` im compose-Profil `routing` (`docker compose --profile routing up`),
  nur im internen Netz, **kein** veröffentlichter Port. Zwei gemeinsame Volumes, die Pathifier beschreibt
  und BRouter liest: `./data/routing/segments:/segments4` (Kartendaten) und
  `./data/routing/profiles:/profiles2` (die Profile, §4.5).
- README: Abschnitt „Routenplaner aktivieren“.

### 4.2 Client (`app/routing/brouter.py`)
- `GET /brouter?lonlats=lon,lat|lon,lat|…&profile=<id>&alternativeidx=0&format=geojson`
  plus bei Bedarf `nogos`, `polylines`, `polygons` (gewichtete Sperren, §7.4).
- Aus der GeoJSON-Antwort: Koordinaten `[lon, lat, ele]`, Properties `track-length`, `filtered ascend`,
  `total-time`, `cost`, `messages` (Tabelle pro Abschnitt mit `WayTags` → Belag/Wegtyp/Radroute).
  ✔ R0 (1.7.10): Kopfzeile `Longitude, Latitude, Elevation, Distance, CostPerKm, ElevCost, TurnCost,
  NodeCost, InitialCost, WayTags, NodeTags, Time, Energy`; Lon/Lat als Ganzzahl in 1e-6°, jede Zeile
  *beendet* einen Abschnitt mit gleichen Way-Tags (`highway=track surface=gravel …`). Zusätzlich
  `plain-ascend`, `total-energy`, `times` (Zeit je Punkt) und `creator` (`BRouter-1.7.10`).
- ✔ R0, Fehlerbilder: Punkt außerhalb der geladenen Daten → 400 `datafile E30_N45.rd5 not found`;
  unbekanntes Profil → 500 mit leerem Body. **Punkte weit weg von Wegen lehnt BRouter nicht ab**, er
  hängt sie an den nächsten Weg (auch km entfernt). Der Client liefert deshalb `snap_m` (Abstand
  gewünschter Punkt ↔ Routenanfang/-ende); ab einer Schwelle zeigt die UI „Kein Weg in der Nähe“ (R1).
- Fehler sauber abbilden: *Punkt nicht routbar / außerhalb der geladenen Daten* → `RouteError("unmapped",
  index)`, *kein Weg* → `RouteError("no_route")`, Timeout/Verbindung → `RouteError("unavailable")`.
  Die UI zeigt diese Fälle verständlich an (§6.2).
- httpx mit Timeout, globaler Semaphor (Anzahl wie BRouter-Threads), damit der Generator den Dienst nicht
  flutet.
- Test-Backend `tests/brouter_fake.py` (`httpx.MockTransport`): erzeugt plausible Linien zwischen den
  Punkten (leicht gezackt, Länge ≈ 1,3 × Luftlinie), Höhe aus einer synthetischen Geländefunktion,
  Way-Tags nach Lage, Fehlerfälle per Koordinaten-Konvention. **Alle** Routing-Tests laufen dagegen.

### 4.3 Health
Testanfrage zwischen zwei Punkten in der ersten geladenen Kachel (Kachelmitte ± 0,01°).
Ergebnis und Antwortzeit landen im Status (Admin-Seite, System-Seite).

### 4.4 Segmente (`app/routing/segments.py`)
- Dateinamen nach BRouter-Schema `E10_N45.rd5` (linke untere Ecke, 5°-Raster; West/Süd als `W`/`S`).
- Download nach `<name>.rd5.part`, danach atomares `rename`. Eine Datei nach der anderen,
  Fortschritt über `jobs.track`.
- ✔ R0: Der laufende BRouter rechnet mit einer frisch geladenen **und** mit einer per `rename`
  ersetzten rd5 sofort, ohne Neustart. Kein Hinweis nötig.
- Kachelliste mit Größe und Datum: eine Anfrage an das Verzeichnis-Listing von brouter.de (gecacht,
  1 Tag); die wöchentliche Prüfung nutzt `HEAD` (`Last-Modified`/`ETag`) je gewählter Kachel.
- Stand je Datei (`Last-Modified`, Größe, geladen am) in `routing_segments` (§8).

### 4.5 Profile (`app/routing/profiles.py`, `app/routing/profiles/*.brf`)
**✔ R0, geändert:** BRouter übernimmt Variablen, die im Profil mit `%name%` markiert sind, direkt aus
der Anfrage (`profile:<name>=<value>`, z. B. `profile:SAC_scale_limit=2`). Parameter brauchen deshalb
**keine erzeugten Profil-Dateien**: Ein Planer-Profil ist ein BRouter-Profil plus feste und
einstellbare Variablen (`profiles.request_params`). Das gilt auch für BRouter auf einem anderen Host.
Dateien braucht es nur noch für Profile, die BRouter nicht mitliefert (Community-Profile, R1):

- **Normalfall (BRouter aus unserer compose):** Pathifier schreibt solche Profile direkt in das
  gemeinsame Profil-Verzeichnis (`PATHIFIER_ROUTING_PROFILES_DIR`, atomar) und nutzt sie per Name.
  Nichts wird hochgeladen, nichts verschwindet.
- **Nur bei BRouter auf einem anderen Host:** Upload per `POST /brouter/profile` (Antwort: `profileid`).
  BRouter legt solche hochgeladenen Profile in einem Zwischenordner ab und räumt sie nach einiger Zeit
  wieder weg (das ist für öffentliche Server gedacht). Meldet BRouter „Profil unbekannt“, lädt Pathifier
  es einfach erneut hoch und wiederholt die Anfrage.
- **Die besten verfügbaren Profile verwenden:** für Gravel, MTB, Rennrad und Wandern die bewährten
  Community-Profile (z. B. die von bikerouter.de/brouter-web genutzten), sonst BRouters Standardprofile
  (`trekking`, `fastbike-lowtraffic`, `hiking-mountain`, …). Herkunft und Lizenz im Dateikopf vermerken.
  Erlaubt eine Lizenz das Mitliefern im Repo nicht, lädt Pathifier das Profil bei der Freischaltung von
  der Originalquelle.
- Kartendaten sind für alle gleich: OSM-Daten aus den rd5 von brouter.de (wöchentlich aktuell).

| Schlüssel | UI-Name | Basis | FIT-Sport | Typ (Tempo/Farbe) |
|---|---|---|---|---|
| `hike` | Wandern | hiking-mountain, `SAC_scale_limit=2` (BRouter hat kein `hiking.brf`) | hiking | Wandern |
| `mountain` | Bergwandern | hiking-mountain, ≤ T4 | hiking | Bergwandern/Wandern |
| `run` | Laufen | hiking, befestigt bevorzugt | running | Laufen |
| `trail` | Trailrunning | hiking, Pfade bevorzugt | running/trail | Trailrunning/Laufen |
| `bike` | Rad | trekking | cycling | Radfahren |
| `road` | Rennrad | fastbike-lowtraffic | cycling/road | Rennrad |
| `gravel` | Gravel | trekking, Schotter bevorzugt | cycling/gravel | Gravel |
| `mtb` | MTB | `mtb:scale`-basiert | cycling/mountain | MTB |

**Parameter pro Profil** (in der UI als wenige verständliche Schalter, intern als `%…%`-Variablen):
Hauptstraßen meiden, Radwege/-routen bevorzugen (Rad, Rennrad, Gravel), Belag (nur fest … alles),
max. Schwierigkeit (`sac_scale` bzw. `mtb:scale`), Höhenmeter *meiden / neutral / suchen*
(Uphill-Kosten). Die Wahl wird pro User und Profil gemerkt (`prefs`).

Die Zuordnung Profil → Aktivitätstyp liegt in der Registry und muss mit `app/ingest/types.py`
zusammenpassen. Danach richten sich Tempo-Einheit (`prefs.pace`), Farbe und FIT-Sport.

---

## 5. Routen-API

Alle Endpoints prüfen Login und `enabled()`. Antworten sind Brotli/gzip (vorhandene Middleware).

| Methode | Pfad | Zweck |
|---|---|---|
| POST | `/api/route/legs` | Teilstrecken berechnen: `{profile, options, legs: [[a, b, straight?], …]}` → je Leg Geometrie + Kennzahlen |
| POST | `/api/route/generate` | Rundtour-Suche starten → `{job}` |
| GET | `/api/route/generate/{job}` | Fortschritt / Ergebnisse (Polling ~500 ms, nur eigene Jobs) |
| DELETE | `/api/route/generate/{job}` | abbrechen |
| GET | `/api/route/profiles` | Profile + Parameter + gemerkte Wahl |
| GET | `/api/route/stops?bbox=w,s,e,n` | Einkehrmöglichkeiten im Gebiet (OSM via Overpass, §7.6) |
| GET | `/api/plans` | eigene Routen (Liste, Kennzahlen) |
| GET | `/api/plans/overview` | vereinfachte Linien für die Übersichtskarte (ETag = Routen-Revision) |
| GET | `/api/plans/{id}` | Route zum Bearbeiten: Wegpunkte, Profil, Parameter, Legs |
| GET | `/api/plans/{id}/gpx` · `/course` | Export GPX / FIT-Course |
| POST | `/api/plans/{id}/garmin` | als Strecke zu Garmin Connect (§9) |

Speichern, Umbenennen und Löschen dürfen als NiceGUI-Handler laufen (kleine Daten). Die Geometrie
schickt der Browser beim Speichern **nicht** mit: Der Server setzt sie aus dem Leg-Cache bzw. neu
berechneten Legs zusammen (kein Vertrauen in Client-Geometrie, kein Upload).

**Leg-Format** (schlank, Regel 8): Koordinaten quantisiert (1e-5°, Höhe 0,1 m), delta-kodiert als
Integer-Arrays. Dazu `dist_m`, `ascent_m`, `descent_m`, `time_s` (BRouter), und Abschnitte als
`[[start_idx, surface_class, way_class, cycle_route?], …]`. Kodierung und Dekodierung beidseitig getestet
(`tests/test_routing_codec.py`, `tests/js/plan_test.mjs` mit gemeinsamen Testvektoren).

**Leg-Cache** (Server, LRU im Speicher, z. B. 5000 Einträge): Schlüssel = (Profil-Hash, a, b auf 1e-6
gerundet, Sperren-Hash, rd5-Stand). Ziehen eines Punkts berechnet nur die zwei angrenzenden Legs.

**Höhenmeter**: Aufstieg und Abstieg werden mit **derselben Funktion wie bei aufgezeichneten Touren**
(`app/ingest/stats.py`) aus den BRouter-Höhen berechnet, damit Plan und eigene Touren vergleichbar sind.
⚠ prüfen: BRouter-Höhen (SRTM) gegen das DEM der App an ein paar Alpen-Touren vergleichen. Bei großer
Abweichung optional Höhen aus dem App-DEM nachsampeln.

---

## 6. Planer-UI

### 6.1 Einstiege
- Navigation: Eintrag **„Planen“** (Drawer von `frame(nav=True)`), Seite `/plan` (neu) bzw. `/plan/{id}`.
- Übersichtskarte: Werkzeugknopf „Route planen“, Kontextmenü (Rechtsklick/langes Drücken) **„Route von
  hier planen“** und **„Route hierher planen“** (`/plan?start=lon,lat` bzw. `?end=`), Ortssuche:
  „Route hierher“.
- Detaildialog einer Tour: **„Als Vorlage planen“** (Start/Ziel der Tour, Profil aus dem Typ).
- Reiter **„Routen“** in der Seitenleiste (neben Bibliothek/Garmin, §6.6).

Die Seite ist ein eigener Arbeitsbereich mit Vollbild-Karte. „Fertig“/„Schließen“ führt zurück; bei
ungespeicherten Änderungen wird nachgefragt (auch `beforeunload` und Zurück am Handy über `pf-back`,
siehe `BACK_JS`).

Aufteilung (wie bei VR): `app/ui/pages/plan.py` (nur die Seite), `app/ui/planner.py` (Hilfen, Laden/
Speichern), Komponente `app/static/js/pathifier_planner.js`, reine Logik in
`app/static/js/pathifier_plangeo.js` (Tests `tests/js/plan_test.mjs`).

### 6.2 Karteninteraktion (Kern, muss sich gut anfühlen)

**Punkte setzen**
- Leere Route: erster Klick/Tipp = **Start**, zweiter = **Ziel**. Weitere Klicks hängen ein neues Ziel
  an (das alte wird Zwischenpunkt). Das ist komoots Verhalten und das intuitivste.
- Kontextmenü auf der Karte: *Start hier · Ziel hier · Zwischenpunkt hier · Rundtour von hier*.
- Schalter **Rundtour**: Ziel = Start (ein gemeinsamer Marker).

**Zwischenpunkt einfügen**
- Klick/Tipp auf die Routenlinie → kleines Popup **„Zwischenpunkt einfügen“** (Desktop zusätzlich:
  Linie direkt greifen und ziehen erzeugt den Punkt sofort).
- Eingefügt wird **im richtigen Leg**: `insertIndex(legs, lngLat)` in `pathifier_plangeo.js` ermittelt
  das Leg über den nächstgelegenen Linienpunkt (Getroffen-Toleranz in Pixeln, am Handy größer).
- Der neue Punkt ist sofort ziehbar. Nach dem Loslassen werden die zwei betroffenen Legs neu berechnet.
  Bis die Antwort da ist, zeigen sie eine gestrichelte Luftlinie, der Rest bleibt stehen.

**Marker**
- Start (grüne Flagge), Ziel (Zielflagge), Zwischenpunkte (nummerierte Kreise), Material-Glyphen.
- Ziehen aller Marker (Desktop und Touch, Touch mit etwas Versatz über dem Finger und Lupe/Fadenkreuz).
- Klick auf einen Marker → Menü: *Entfernen · Als Start · Als Ziel · Luftlinie bis zum nächsten Punkt*
  (Leg ohne Routing, für Abschnitte abseits der Daten) · *Name*.
- Punkte, die BRouter nicht anbinden kann: Marker rot, Leg als rote Luftlinie, Hinweis
  „Kein Weg in der Nähe“ bzw. „Außerhalb der geladenen Regionen“.

**Bearbeiten**
- **Rückgängig/Wiederholen** (Knöpfe; Desktop Strg+Z/Strg+Umschalt+Z) über den Zustand der Wegpunkte
  (`UndoStack` in `pathifier_plangeo.js`). Berechnete Legs kommen dabei aus dem Leg-Cache des Browsers.
- Entf löscht den gewählten Punkt, Esc schließt Popups/Menüs.
- **Richtung umkehren**, **Route leeren**.
- Profilwechsel berechnet alle Legs neu (sichtbarer Fortschritt).

**Hintergrund-Ebenen** (Ebenenmenü über `setupOverlays`/`applyLayers`/`layerMenu`, eigene Layer mit
Präfix `track…`):
- **Meine Touren** (dünn, aus `/api/overview`, das per ETag gecacht ist), **Häufigkeit** (Heatmap),
  **Kacheln** (Ebenen aus `pathifier_explore.js`, fehlende Kacheln hervorgehoben), Wegmarkierungen
  (Waymarked Trails, vorhanden), Luftbild/3D wie gehabt.
- **Meine Routen** (andere gespeicherte Pläne, ausgegraut).

### 6.3 Seitenpanel (Desktop links, einklappbar)
1. **Profil**: Chips mit Icons (Wandern … MTB), darunter „Einstellungen“ (Parameter aus §4.5).
2. **Wegpunkte**: Liste Start → Ziel, umsortierbar per Ziehen, Name oder Ort (Reverse-Geocoding nur beim
   Speichern bzw. auf Wunsch, über `geocode.py` mit Drosselung), Entfernen.
3. **Rundtour vorschlagen** (§7), aufklappbar.
4. **Kennzahlen**: Länge, ↑/↓, **Dauer (eigenes Tempo)**, höchster Punkt, max. Steigung, **% neu**,
   **neue Kacheln**, Belag-Anteile als Balken (Asphalt / fest / Schotter / Pfad / unbekannt),
   Anteil auf Radrouten.
5. **Speichern** (Name, Notiz, Farbe), **Export** (GPX, FIT-Course, Garmin).

**Höhenprofil** unten über die volle Breite, einklappbar: ECharts, nach Steigungsklassen gefärbt
(`gradeProfile`/`GRADES` aus `pathifier_sim.js`, eine Serie pro Klasse wie im Abschnittsprofil),
darunter ein Belag-Band, Wegpunkte als Markierungen. Hover Profil ↔ Karte rein im Browser
(Cursor-Punkt auf der Karte, `nearestSample`). x-Achse in km. Tooltip: Höhe, Steigung, Belag.

### 6.4 Handy (gleichwertig)
- Karte im Vollbild, **Bottom-Sheet** mit Reitern *Route · Vorschlag · Profil*.
  Die Wischlogik des Filter-Sheets (`bindSheetSwipe`, `SHEET_CLOSE_PX`, `sheetHeight`) wird dafür in ein
  gemeinsames Modul `pathifier_sheet.js` herausgelöst und von beiden genutzt.
- Eingeklappt zeigt das Sheet eine Zeile mit Länge, ↑ und Dauer plus Profil-Icon. Das Höhenprofil liegt
  im Sheet (Reiter Route).
- Tippen auf die Karte setzt Punkte wie oben. Damit Verschieben/Zoomen nicht versehentlich Punkte setzt:
  nur ein *kurzer* Tipp ohne Bewegung zählt. Langes Drücken öffnet das Kontextmenü.
- Treffer-Toleranzen für Linie und Marker ≥ 24 px. Marker beim Ziehen über dem Finger.
- „Mein Standort“ als Start (Geolocation des Browsers, nur auf Knopfdruck).
- Zurück-Taste: Popup → Sheet → Vorschlagsergebnisse → Seite verlassen (mit Nachfrage bei Änderungen),
  über `back()` (siehe `BACK_JS`).

### 6.5 Design
Wie der Rest: hell, Akzent aus `theme.py`, Farben nur über `--pf-*`-Tokens (Dunkelmodus folgt), keine
Violett-Töne. Die Routenlinie in Akzentfarbe mit Casing, Alternativen des Generators in gedämpften,
farbfehlsichtigkeitsgeprüften Tönen. Text nie in Linienfarbe.

### 6.6 „Meine Routen“
- Reiter **Routen** in der Seitenleiste von `/`: Liste (Suche, Sortierung nach Datum/Länge/Name, Profil-Icon,
  Länge, ↑, Stern für Favoriten wie bei Gruppen über `_shortlist`).
  Klick → Route auf der Übersichtskarte zeigen. Knöpfe: *Bearbeiten* (öffnet `/plan/{id}`), *Export*,
  *Löschen*.
- Übersichtskarte: Ebene **„Geplante Routen“** im Ebenenmenü, eigene Quelle aus `/api/plans/overview`.
  Hohl gezeichnet wie geplante GPX-Routen, Layer mit Präfix `track`. Klick → Popup mit *Bearbeiten*.
- Routen sind **keine Items**: nicht in Statistik, Kacheln, Gruppen, Dedup oder Filter-Histogramm.
  Wer eine Route in der Bibliothek haben will: *Export → „Als GPX in die Bibliothek“* (Ordnerwahl, eine
  Kopie, danach unabhängig, normales geplantes GPX).

---

## 7. Rundtour-Generator (`app/routing/generator.py`)

### 7.1 Eingaben (UI-Panel „Rundtour vorschlagen“)
- **Start** (aktueller Startpunkt, „Mein Standort“ oder Klick). Optional ein **Ziel** ≠ Start: dann A→B
  mit Wunschlänge („Umweg auf ~X km“).
- **Länge**: Regler (log, 3–300 km je nach Profil) oder Zahl. Alternativ „Dauer“ (über das eigene Tempo
  in eine Länge umgerechnet).
- **Höhenmeter**: *egal · wenig · mittel · viel · genau* (Zahl). „Wenig/mittel/viel“ sind relativ zur
  Länge (hm/km je Profil).
- **Richtung**: Kompass-Chips (N, NO, … oder egal) **oder Richtungspunkte** („über hier“, bis 3 Stück, auf
  der Karte setzen; Reihenfolge ergibt sich aus dem Winkel um den Start).
- **Neu ↔ Bekannt**: Regler mit fünf Stufen (*nur Bekanntes … nur Neues*, Mitte = egal).
- **Kacheln**: *aus · neue Kacheln mitnehmen · Quadrat erweitern*.
- Profil und Parameter wie im Planer.

### 7.2 Ablauf
Hintergrundjob (`jobs.track`, pro User höchstens einer, global ≤ N), Fortschritt per Polling,
abbrechbar. Budget z. B. ≤ 60 BRouter-Anfragen, 4 parallel → Ziel 5–20 s.

1. **Richtungs-Sondierung** (wenn Richtung „egal“ oder Höhenmeter vorgegeben): 8 grobe Schleifen in
   die Himmelsrichtungen. Ergibt pro Richtung den Umwegfaktor (Routenlänge / Kreisumfang) und die
   Höhenmeter pro km. Damit werden Radius und Richtung der Kandidaten kalibriert. Gelände-Info kommt aus
   BRouter selbst, kein eigenes DEM nötig.
2. **Kandidaten**: 2–4 Zwischenpunkte auf einer Ellipse durch den Start, Mittelpunkt in Zielrichtung,
   Radius aus Länge ÷ (2π · Umwegfaktor). Variiert werden Drehung (innerhalb des Richtungssektors),
   Streckung und Punktzahl. Richtungspunkte werden als feste Zwischenpunkte eingefügt.
   Bei **Bekannt**: Kandidaten-Zwischenpunkte auf häufig gefahrene Zellen im passenden Ring schnappen.
   Bei **Kacheln**: fehlende Kacheln (bzw. `next_square`) im Ring als Zwischenpunkte, nach Winkel sortiert.
3. **Routen** jedes Kandidaten (eine BRouter-Anfrage mit allen Punkten).
4. **Bewerten** (gewichtete Summe, Gewichte in einer Konstante, im Test festgehalten):
   - Längenabweichung (stark), Höhenmeterabweichung (wenn vorgegeben),
   - **Hin-und-zurück-Strafe**: Anteil der Strecke, der dieselben Rasterzellen zweimal durchläuft,
     Sackgassen-Stummel,
   - Profilqualität: BRouter-`cost` pro km (niedrig = angenehm fürs Profil),
   - **Neu/Bekannt**: Anteil der Strecke in bekannten Zellen (§7.3), je nach Regler belohnt oder bestraft,
   - **Kacheln**: Zahl neu betretener Kacheln bzw. Fortschritt zum nächsten Quadrat,
   - Richtung: Abweichung des Schwerpunkts vom Richtungssektor.
5. **Verfeinern** (2–3 Runden): Radius mit Soll/Ist skalieren, die besten Kandidaten lokal variieren
   (Zwischenpunkte entlang/quer verschieben).
6. **Ergebnis**: 3–5 *unterschiedliche* Alternativen (Überlappung untereinander < 50 %), je mit Kennzahlen
   und Abweichung („41,8 km statt 40, 520 hm statt 600 – mehr gibt die Gegend nicht her“).
   **Ehrlichkeit vor Treffergenauigkeit:** Ist ein Ziel nicht erreichbar, sagt die UI das.
7. Antippen einer Alternative übernimmt deren **Zwischenpunkte** in den Planer. Die Route ist ab da
   normal bearbeitbar. „Neu würfeln“ startet mit anderem Seed. Die Eingaben werden mit der Route
   gespeichert (`generator_json`).

**Testbarkeit**: Der Generator bekommt den Router als Funktion injiziert. Getestet wird gegen
`brouter_fake.py` (synthetisches Gelände): Länge im Toleranzband, Richtung eingehalten, „Neues“ meidet
das bekannte Raster messbar, „Kacheln“ betritt neue Kacheln, deterministisch bei festem Seed,
Abbruch und Budget werden eingehalten.

**Erwartung** (so auch in der UI kommunizieren): Länge ±5–10 %. Höhenmeter nur so genau, wie das Gelände
es zulässt. Richtung zuverlässig.

### 7.3 Raster bekannter Strecken (`app/routing/known.py`)
- Pro User ein Raster aus **voll aufgelösten** eigenen Touren (nicht der vereinfachten
  Übersichtsgeometrie): Bibliothek + Garmin, nur aufgezeichnete (`repo.RECORDED_SQL`), Garmin-Items mit
  Zwilling ausgelassen (Zwillings-Regel), gleiche Startzeit nur einmal.
- Zelle ≈ 25 m (Mercator-Meter, Zellgröße mit 1/cos φ skaliert), Wert = Zahl verschiedener Touren
  (Häufigkeit). Beim Abfragen 1 Zelle Toleranz (GPS-Streuung).
- Ablage: `cache/known/<user>.npz` (sortierte int64-Schlüssel + uint16-Zähler), inkrementell pro
  Datei-Hash. Neuaufbau im Pool als Hintergrundjob, angestoßen nach Scans mit Änderungen. Der erste
  Aufbau kann bei Tausenden Touren Minuten dauern: Fortschritt anzeigen, bis dahin ohne Neu/Bekannt
  planen.
- In `user_removal.remove_user` mit aufräumen (liegt das Cache-Verzeichnis außerhalb des User-Ordners).
- Funktionen: `fraction_known(coords)`, `frequent_cells(bbox, min_count)`, `hot_polylines(bbox, n)`
  (für §7.4).

### 7.4 Steuerung über BRouter-Sperren (Phase 4)
- **Neues bevorzugen** zusätzlich direkt im Routing: die häufigsten bekannten Abschnitte im Suchbereich
  als **gewichtete** `polylines`-Sperren (Kosten-Aufschlag, keine harte Sperre).
  ✔ R0: `polylines=lon,lat,lon,lat,…[,gewicht]|…` (ungerade Zahlenanzahl = letzte Zahl ist das
  Gewicht). Ohne Gewicht bzw. mit sehr großem Gewicht wird die Linie gemieden, mit kleinem Gewicht
  (z. B. 5) steigen nur die Kosten (Route bleibt, wenn es keine gute Alternative gibt). URLs bis
  ~57 KB (3000 Sperren) wurden problemlos angenommen; eine POST-Variante ist nicht nötig.
- **Bekanntes bevorzugen**: BRouter kennt keine Bonus-Wege. Steuerung über Zwischenpunkte auf häufigen
  Zellen (§7.2 Schritt 2) plus Bewertung. Das ist eine bewusste Grenze. Echte Kantenbevorzugung
  (Map-Matching + andere Engine) ist nicht Teil dieses Plans.
- Im manuellen Planer als Schalter „Bekannte Wege meiden“ (nutzt dieselben Sperren).

### 7.5 Kacheln (`app/routing/tiles.py`)
Python-Port von `tileXY`, `lineTiles`, `maxSquare`, `nextSquare` aus `pathifier_explore.js`
(`EXPLORE_ZOOM = 14`). **Gemeinsame Testvektoren** für beide Seiten (wie `tour_shade`/`tourShade` in
`tests/test_colors.py`), damit Server und Browser dieselben Kacheln zählen. Die besuchten Kacheln des
Users entstehen aus dem Known-Raster bzw. denselben Touren.

### 7.6 Einkehr (`app/integrations/overpass.py`, `app/routing/stops.py`)
Wunsch „Einkehr“ im Vorschlag: aus · 1–5 Pausen. Der Browser holt die Gasthäuser, Restaurants,
Cafés, Biergärten, Kneipen, Hütten und Besen-/Straußwirtschaften (Name) im Gebiet der Suche über
`/api/route/stops` – der Server fragt Overpass (nur das Gebiet, gedrosselt, Cache je Kachel
0,05°, nach 7 Tagen neu, `PATHIFIER_OVERPASS_URL` leer = aus). Dieselben Orte gibt es als
Kartenebene „Einkehr“ (Ebenenmenü, ab Zoom 11,5), Popup mit Öffnungszeiten, Website (OSM) und
Google-Maps-Suche. Regel (Python + JS, gemeinsame Vektoren
`tests/fixtures/stops_rule.json`): ≤ 150 m neben der Route, nicht direkt nach dem Start (≥ 2 km
bzw. 10 %), kurz vor dem Ziel ist in Ordnung; Pausen mit Abstand (drei Wirtschaften in einem Ort
= eine Pause). Die Formsuche (`searchShapes`, auch ohne Höhenmodell) legt Formen durch erreichbare
Orte („Pins“); der Server verschiebt oder kürzt Pins nie und wertet fehlende Pausen (`W["stops"]`).
Öffnungszeiten werden nur angezeigt (unter dem Ort, Popup), nicht gegen die Tourzeit geprüft.

---

## 8. Datenmodell (Migrationen ab `0031`)

```sql
-- 0031_routing.sql
CREATE TABLE routing_config (              -- genau eine Zeile (id = 1)
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    enabled     INTEGER NOT NULL DEFAULT 0,
    brouter_url TEXT,
    tiles_json  TEXT    NOT NULL DEFAULT '[]',   -- gewählte rd5-Namen
    max_jobs    INTEGER NOT NULL DEFAULT 2,
    updated_at  INTEGER
) STRICT;

CREATE TABLE routing_segments (
    name          TEXT PRIMARY KEY,               -- "E10_N45"
    size          INTEGER,
    last_modified TEXT,
    etag          TEXT,
    loaded_at     INTEGER,
    error         TEXT
) STRICT;

CREATE TABLE plans (
    id             INTEGER PRIMARY KEY,
    owner_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name           TEXT    NOT NULL,
    profile        TEXT    NOT NULL,
    options_json   TEXT    NOT NULL DEFAULT '{}',  -- Profil-Parameter
    waypoints_json TEXT    NOT NULL,               -- [{lon, lat, kind, name?, straight?}]
    loop           INTEGER NOT NULL DEFAULT 0,
    generator_json TEXT,                           -- Vorgaben eines Vorschlags
    length_m       REAL, ascent_m REAL, descent_m REAL, duration_s REAL,
    min_lon REAL, min_lat REAL, max_lon REAL, max_lat REAL,
    color          TEXT,
    notes          TEXT,
    favorite       INTEGER NOT NULL DEFAULT 0,
    garmin_course_id  INTEGER,
    garmin_synced_at  INTEGER,
    created_at     INTEGER NOT NULL,
    updated_at     INTEGER NOT NULL
) STRICT;
CREATE INDEX plans_owner ON plans(owner_id);
```

- Geometrie: `/data/users/<u>/plans/<id>.gpx` (Track mit Höhen, Wegpunkte als `<wpt>`, `<type>` = Profil),
  atomar geschrieben. Wird von `user_removal` über den User-Ordner automatisch mit gelöscht.
  Backup (`app/backup.py`) prüfen und bei Bedarf ergänzen.
- `plans` ist keine `files`/`items`-Quelle (der `CHECK (source IN ('library','garmin'))` bleibt).
  Das hält die vielen Stellen mit Quellen-Logik unberührt.
- Routen-Revision für das ETag von `/api/plans/overview`: Zähler in `app_meta` (`plans_rev:<user>`).
- Gemerkte Profilwahl und Parameter: `prefs` (`users.settings_json`, Schlüssel `plan`).

---

## 9. Export

- **GPX**: die gespeicherte Datei (Track + Wegpunkte), Name = Routenname.
- **FIT-Course**: vorhandener Encoder `app/ingest/fitwrite.encode_course` mit dem FIT-Sport aus der
  Profil-Registry. Endpoint analog `/api/export/course/{item_id}`.
- **Als GPX in die Bibliothek**: Kopie in einen gewählten Ordner, danach Scan. Die Kopie ist ein normales
  geplantes GPX und hat keine Verbindung mehr zur Route.
- **Für Garmin-Geräte:** FIT-Course ist das native Format (direkt per USB in `Garmin/NewFiles` oder
  über Garmin Express). GPX lässt sich in Garmin Connect als Strecke importieren und versteht jede
  andere App. Beides wird angeboten, FIT als erste Wahl.
- **Garmin Connect → Strecken** (`app/routing/garmin_course.py`) – **nur wenn der Spike klappt,
  sonst ersatzlos gestrichen** (höchstens ein halber Tag Aufwand, Entscheidung in R5):
  - `garminconnect` 0.3.16 hat **keine** Course-Funktion (nur Activity- und Workout-Upload). Daher
    eigener Aufruf über den authentifizierten Client (`connectapi`/garth).
  - ⚠ prüfen (Spike, mit echtem Konto durch den User, die Entwicklungsumgebung erreicht Garmin nicht):
    Kandidat A: GPX/FIT an `/course-service/course/import` → Entwurf → `POST /course-service/course`
    (mit `activityTypePk`, Name) → `courseId`. Kandidat B: FIT-Course an den Upload-Service.
    Aktualisieren: `PUT /course-service/course/{id}` oder Löschen + neu anlegen.
  - Gespeichert werden `garmin_course_id` und der Zeitpunkt. Erneuter Export fragt *Aktualisieren /
    neu anlegen*.
  - `FakeClient.upload_course`/`delete_course` in `tests/test_garmin.py`, alle Tests dagegen.
  - **Robust fehlschlagen** (wie der Sync): verständliche Meldung plus Angebot „FIT-Course herunterladen“.
    Bis der Spike bestätigt ist, ist der Knopf mit „experimentell“ markiert.
  - Hinweis in der UI: Aufs Gerät kommt die Strecke über die Garmin-Connect-App (Senden an Gerät).
    ⚠ prüfen, ob das per API geht.

---

## 10. Dauer aus dem eigenen Tempo (`app/routing/pace.py`)

- Je Aktivitätstyp aus den eigenen aufgezeichneten Touren: **Bewegungstempo nach Steigungsklasse**
  (−15 … +15 % in 2,5-%-Schritten, Median, nur Klassen mit genug Daten). Quelle: Detail-Streams, im Pool,
  gecacht wie das Known-Raster, Neuaufbau nach Scans.
- Fehlende Klassen werden aus Nachbarn bzw. einem Modell gefüllt: Rad aus BRouters `total-time`,
  Wandern/Laufen nach DIN 33466 bzw. Naismith, skaliert auf das eigene Flach-Tempo.
- Anzeige: „≈ 2:40 h (dein Tempo beim Gravel)“, mit Tooltip zur Grundlage (n Touren).
  Ohne eigene Daten: „≈ 2:55 h (Schätzung)“.
- Tempo-Einheit nach `prefs.pace`.

---

## 11. Phasen

Jede Phase ist für sich nutzbar und wird mit Tests, Doku (SPEC/ARCHITECTURE) und CLAUDE.md-Stolpersteinen
abgeschlossen.

### Phase R0 – Fundament und Admin
- `PATHIFIER_ADMIN_USER` befördert ein bestehendes Konto, SSO stuft es nicht herab (§3.1).
- BRouter-Dockerfile, compose-Profil `routing`, README.
- `app/routing/brouter.py` + `tests/brouter_fake.py`, `segments.py`, `profiles.py` (erst `bike`/`hike`).
- Migration 0031, `RoutingService` mit `enabled()`, Health.
- Admin-Seite `/admin/routing`: Adresse, Verbindungstest, Regionen-Karte mit Presets, Download mit
  Fortschritt, wöchentliche Prüfung, Freischalten. Status auf `/admin/system`.
- **Spikes** (Ergebnisse in diesen Plan zurückschreiben): rd5 ohne Neustart? `messages`-Spalten?
  Gewichtete `polylines`? URL-Länge? Herkunft/Lizenz der gewählten Profile?
- ✔ **Erledigt** (Spike-Ergebnisse stehen bei §4.1, §4.2, §4.4, §4.5, §7.4): rd5 ohne Neustart ja,
  Spalten bekannt, gewichtete `polylines` wirken, URL-Länge unkritisch. R0 nutzt nur BRouters eigene
  Profile (`trekking`, `hiking-mountain`; BRouter ist MIT-lizenziert). Herkunft/Lizenz der
  Community-Profile ist beim Hinzufügen in R1 zu prüfen.

### Phase R1 – Manueller Planer
- `/api/route/legs` inkl. Codec und Leg-Cache.
- Seite `/plan`, `pathifier_planner.js` + `pathifier_plangeo.js` (+ `plan_test.mjs`): Punkte setzen,
  Einfügen auf der Linie, Ziehen, Marker-Menü, Luftlinien-Leg, Undo/Redo, Rundtour-Schalter, Umkehren.
- Alle acht Profile + Parameter-Schalter.
- Höhenprofil mit Steigungsfarben + Belag-Band, Hover-Sync.
- Speichern/Laden/Löschen (`plans`, GPX-Datei), Ordner „Geplante Routen“ in der Bibliothek (früher Reiter „Routen“), Ebene „Geplante Routen“, Einstiege
  (Navigation, Kontextmenü, Detaildialog „Als Vorlage planen“).
- Export GPX, FIT-Course, „Als GPX in die Bibliothek“.
- Handy: Bottom-Sheet (`pathifier_sheet.js` herausgelöst), Touch-Toleranzen, Zurück-Taste.
- UI-Tests (`user`-Fixture, `.mark(…)`): Seite nur mit `enabled()`, Speichern/Laden, Liste, Export.
  Playwright-Smoke-Test für Klick-Einfügen und Ziehen (Desktop + Handy-Viewport).

### Phase R2 – Persönliche Auswertung
- `known.py` (Raster, Job, Cache), `tiles.py` (+ gemeinsame Testvektoren mit JS).
- Kennzahlen „% neu“, „neue Kacheln“ im Planer. Ebenen „Häufigkeit“ und „Kacheln“ im Planer.
- `pace.py`: Dauer aus eigenem Tempo.

### Phase R3 – Rundtour-Generator
- `generator.py` mit Sondierung, Kandidaten, Bewertung, Verfeinerung, Alternativen.
- `/api/route/generate` (Job, Polling, Abbruch, Budget, Limits).
- Panel „Rundtour vorschlagen“ (Desktop + Sheet-Reiter „Vorschlag“), Alternativen auf der Karte +
  Karten, Übernehmen, „Neu würfeln“, ehrliche Abweichungsanzeige.
- A→B mit Wunschlänge.

### Phase R4 – Steuerung
- Neu/Bekannt-Regler wirksam (Bewertung + gewichtete Sperren, §7.4), Schalter „Bekannte Wege meiden“
  im manuellen Planer.
- Bekanntes bevorzugen über Zwischenpunkte auf häufigen Zellen.
- Kachel-Modi „neue Kacheln mitnehmen“ und „Quadrat erweitern“.

### Phase R5 – Feintuning und Garmin
- Profil-Parameter pro User verfeinern (gemerkte Wahl, Vorschau der Wirkung).
- Garmin-Strecken-Upload: kurzer Spike (§9). Klappt er nicht, entfällt der Upload; GPX/FIT-Export bleibt.

---

## 11a. Stand der Umsetzung und Abweichungen

- **R0** wie geplant. Profil-Parameter gehen als `profile:<var>=<zahl>` in die Anfrage statt als erzeugte
  Profil-Dateien (§4.5); BRouter nimmt dort nur Zahlen.
- **R1** wie geplant, mit diesen Vereinfachungen:
  - Wegpunkte im Panel per „nach oben“-Knopf umsortieren statt Ziehen in der Liste.
  - Das Handy-Sheet ist im Planer eigenständig (Kopfzeile antippen öffnet/schließt). `pathifier_sheet.js`
    wurde **nicht** aus der Kartenseite herausgelöst, um die eingespielte Filter-Sheet-Logik nicht anzufassen.
  - Speichern läuft über `POST/PUT /api/plans` (HTTP statt NiceGUI-Handler). Der Server routet die Legs
    selbst (Leg-Cache), Client-Geometrie wird nicht übernommen.
  - Reverse-Geocoding der Wegpunktnamen entfällt; Namen setzt man per Marker-Menü.
  - Unter dem Planer liegt die Übersichtskarte im Plan-Modus (`planMode` von `pathifier_map.js`): eigene
    Touren mit dem vollen Filter (Typ, Zeitraum, Länge …), Heatmap („Häufigkeit“), entdeckte Kacheln,
    Ebenen, Ortssuche und Standort kommen von dort. Keine Popups/Auswahl/Fotos/Umkreis/3D im Planer;
    eigene Ebenen-Einstellungen (`pf-map-<key>-plan`), die Ansicht der Übersicht bleibt unberührt.
    Zusätzlich zeigt der Planer die *neuen* Kacheln der Route.
  - Rundtour-Vorschlag: Höhenmeter als Zahl (leer = egal) statt wenig/mittel/viel.
  - „Als Vorlage planen“ nimmt Start, Ziel und 6 Punkte entlang der Tour (Rundtour, wenn Start ≈ Ziel).
  - Geplante Routen auf der Übersichtskarte erscheinen, solange der Ordner „Geplante Routen“ in der Bibliothek (früher Reiter „Routen“) offen ist (kein
    eigener Eintrag im Ebenenmenü).
- **R2**: Das Known-Raster und die Kacheln entstehen aus der gespeicherten **Übersichtsgeometrie**
  (Douglas-Peucker 10 m) statt aus den Originaldateien: gleiche Zellen im Rahmen der GPS-Streuung, aber
  Sekunden statt Minuten und kein Datei-Parsing. Es liegt im Speicher (pro User, bis sich die
  Bibliotheksrevision ändert), kein `.npz` auf der Platte. Das eigene Tempo ist ein Modell aus den
  Tour-Zusammenfassungen (`t = (d + k_auf·↑ + k_ab·↓) / v`, `k` nach DIN 33466 zu Fuß bzw. 10 m/hm am Rad,
  `v` = Median der eigenen Touren, ab 3 Touren) statt Tempo je Steigungsklasse aus den Streams.
- **R3/R4** wie geplant: Sondierung, Ellipsen-Kandidaten, Bewertung, Verfeinerung, 3–5 verschiedene
  Alternativen, ehrliche Hinweise, A→B mit Wunschlänge. „Neu“ steuert BRouter über gewichtete
  `polylines` der eigenen Touren (Gewicht 8 bzw. 30), „Bekannt“ zieht Zwischenpunkte auf häufig gefahrene
  Zellen. Gegen BRouter 1.7.10 geprüft: 40 km → 40,1 km in 10 s, 30 km Richtung Süd → 30,5 km.
- **R5**: Profilwahl und Parameter werden pro User gemerkt (`prefs.plan`). **Offen:** Garmin-Strecken-Upload
  (Spike braucht ein echtes Konto, §9) und die „Vorschau der Wirkung“ von Parametern.

## 12. Risiken und offene Prüfpunkte

| Thema | Risiko | Ausweichlösung |
|---|---|---|
| Garmin-Course-Endpoints | inoffiziell, unbekannt, können brechen | Upload entfällt, GPX/FIT-Export reicht |
| rd5-Nachladen | ✔ geprüft: neue und ersetzte Dateien gelten sofort | – |
| Profile bei BRouter auf anderem Host | hochgeladene Profile räumt BRouter weg | automatisch neu hochladen und wiederholen |
| Gewichtete Sperren | ✔ geprüft: Gewicht wirkt, URL bis ~57 KB ok | Steuerung nur über Bewertung |
| Höhendaten | SRTM in BRouter weicht vom App-DEM ab | Höhen aus App-DEM nachsampeln |
| Generator-Qualität | Stummel, Hin-und-zurück, Gegenden ohne Höhenmeter | Bewertung + ehrliche Anzeige, mehrere Alternativen |
| Last | Generator flutet BRouter | Semaphor, Budget, `max_jobs` |
| Known-Raster | erster Aufbau dauert | Hintergrundjob, Planer funktioniert ohne |
| Profil-Lizenzen | Mitliefern im Repo evtl. nicht erlaubt | bei der Freischaltung von der Quelle laden |

---

## 13. Später (nicht Teil dieses Plans)
- Routen mit Gruppen teilen (nur lesend, wie Ordner-Freigaben).
- Ordner/Tags für Routen.
- Routen als Vorlage für Simulation/VR (Streams aus der GPX-Datei).
- POIs (eigene, Garmin) als Zwischenpunkte vorschlagen, Wetter-Vorschau für den Plan.
- Echte Kantenbevorzugung für bekannte Strecken (Map-Matching, andere Engine).
