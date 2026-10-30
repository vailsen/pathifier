# Pathifier – Architektur

## 1. Überblick

```
Browser (Desktop/Mobile)
 ├─ NiceGUI-UI (Websocket)       ← nur UI-Zustand, kleine Events
 ├─ MapLibre + ECharts (JS)      ← Filter, Styling, Hover-Sync lokal
 ├─ HTTP /api/*                  ← Geodaten, Thumbnails, Streams (komprimiert, ETag)
 └─ Tiles direkt vom Anbieter    ← oder /tiles/*.pmtiles vom Server (Range-Requests)

Pathifier-Container
 ├─ NiceGUI/FastAPI
 ├─ Hintergrundjobs: Scanner/Watcher, Import-Pool, Garmin-Sync, Serien-Erkennung
 ├─ SQLite (WAL)
 └─ /data (Volume)
```

## 2. Speicherlayout

```
/data/
  index.sqlite                 # Index + Nutzer-Metadaten (Backup-relevant!)
  users/<user>/library/        # Ordnerbaum des Users (Syncthing-fähig)
  users/<user>/garmin/         # <activityId>.fit, nur vom Sync beschrieben
  cache/thumbs/<item_id>-<geomhash>.img  # Karten-Screenshots (Hash der Geometrie: nie veraltet)
  cache/streams/<item_id>.bin  # optional: geparste Detail-Streams
  tiles/basemap.pmtiles        # optional: lokale Vektorkarte (Protomaps-Schema)
  tiles/terrain.pmtiles        # optional: lokales Höhenmodell (terrarium/mapbox)
  tiles/basemap.style.json, tiles/fonts/, tiles/sprites/   # optional: eigener Style, Offline-Assets
```

⚠️ `index.sqlite` ist **nicht** vollständig aus den Dateien rekonstruierbar, weil Notizen, Stile, Typen und Ausblendungen nur dort liegen. Sie muss ins Backup (PBS). Für konsistente Sicherungen `sqlite3 .backup` oder `VACUUM INTO` nutzen, nicht die Datei im laufenden Betrieb kopieren.

## 3. Datenmodell (SQLite, Skizze)

```sql
users(id, username, pw_hash, is_admin, map_source, settings_json, created_at)
groups(id, name)
group_members(group_id, user_id)
shares(owner_id, target_kind, target_ref, grantee_kind, grantee_id, perm)
                                                          -- Datei oder Ordner an User/Gruppe, 'r' | 'rw'

credentials(user_id, service, ciphertext, updated_at)      -- service: 'garmin' | 'immich'
immich_state(user_id, url, account, state, message, last_sync_at, last_full_at, cursor, rev)
immich_assets(id, user_id, asset_id, taken_at, lat, lon, kind, name)   -- Foto-Index, keine Bilder
immich_geofix(id, user_id, batch, asset_id, item_id, taken_at, old_lat, old_lon, new_lat, new_lon, undone_at)
                                              -- in Immich geschriebene Fotoorte (rückgängig machbar)

files(id, owner_id, source, rel_path, sha256, size, mtime,
      format, garmin_activity_id, status, error)          -- source: 'library' | 'garmin'
items(id, file_id, idx_in_file, kind, name, description,  -- kind: 'track' | 'poi'
      type_id, start_time, end_time, duration_s, moving_s,
      distance_m, ascent_m, descent_m, ele_min, ele_max,
      hr_avg, hr_max, speed_avg, power_avg, cadence_avg, calories,
      lon_min, lat_min, lon_max, lat_max,
      geom_overview BLOB,                                  -- vereinfacht, quantisiert
      lon, lat,                                            -- für POIs
      duplicate_of)                                        -- Dedup-Verknüpfung

activity_types(id, name, icon, color)
type_mapping(source, raw_value, type_id)                  -- FIT sport/sub_sport, GPX <type>, Locus

styles(owner_id, target_kind, target_ref, icon, color, pattern)   -- icon = Garmin-Symbol
visibility(user_id, owner_id, target_kind, target_ref, hidden)     -- pro Betrachter
type_overrides(item_id, type_id)
                                                          -- target_kind: 'folder' | 'file' | 'item'
notes(item_id, markdown, updated_by, updated_at)
smart_folders(id, owner_id, name, icon, filter_json, sort_order)
series(id, owner_id, name, hidden)           -- Gruppen ähnlicher Touren (Bibliothek + Garmin)
series_members(series_id, item_id)
segments(id, owner_id, name, a_lat, a_lon, b_lat, b_lon, distance_m, series_id)  -- Favoriten
segment_efforts(segment_id, item_id, sig, effort)  -- Cache der Auswertung (NULL = fährt ihn nicht)
recorded_overrides(item_id, recorded)       -- Nutzerkorrektur „geplant/aufgezeichnet“
-- items.recorded: 1 aufgezeichnet, 0 geplant (Parser: stats.is_recorded); wirksam ist
-- COALESCE(Override, items.recorded) = repo.RECORDED_SQL
jobs(id, kind, owner_id, state, done, total, message, created_at, finished_at)

-- umgesetzt ab Phase 1 zusätzlich:
library_state(owner_id, revision)          -- steigt bei jeder Indexänderung; ETag der Übersicht
folders(owner_id, rel_path, created_at)    -- auch leere Ordner erscheinen im Baum; created_at = älteste
                                           -- Datei beim ersten Sehen, sonst jetzt (Sortierung)
item_tombstones(owner_id, item_id, deleted_rev)  -- per Trigger, auch bei CASCADE; für ?since=
-- files.status: 'pending' | 'ok' | 'error' | 'conflict'; items.updated_rev; items.id AUTOINCREMENT
```

Thumbnails brauchen keine Tabelle: Der Dateiname enthält einen Hash der Übersichtsgeometrie.

**Identität von Library-Dateien:** Hash + Pfad als Heuristik.
- Pfad gleich, Hash neu: Die Datei wurde bearbeitet. Die Metadaten bleiben erhalten, die Items werden neu geparst.
- Hash gleich, Pfad neu: Die Datei wurde verschoben. Die Metadaten ziehen mit.
- Beides neu: Die App behandelt sie als neue Datei. ⚠️ Eigene Stile und Notizen gehen dabei verloren.

⚠️ Ordnerstile und ACLs hängen am Ordnerpfad. Benennt jemand einen Ordner **außerhalb** der App um (z. B. am Handy mit Sync), gehen sie verloren. Umbenennungen in der WebUI aktualisieren die Pfade in der DB mit. Das ist die bewusst akzeptierte Konsequenz von „keine Sidecars“.

**Effektiver Stil:** Kaskade Ordner → Unterordner → Datei → Item (`app/library/styles.py`). Umgesetzt *ohne* Vorberechnung: Die Übersicht wird ohnehin nur einmal pro Revision gebaut, der Baum nur für offene Seiten – die Auflösung mit Ordner-Memoisierung kostet für 7000 Items Millisekunden und kann nie veralten. Eine Stiländerung markiert die betroffenen Items (`updated_rev`), damit Deltas sie mitliefern.

**Ausblenden** ist pro *Betrachter* (`visibility(user_id, owner_id, …)`), nicht pro Besitzer: Wer in einem geteilten Ordner etwas ausblendet, blendet es nur für sich aus. Die spezifischste Angabe gewinnt (Item > Datei > tiefster Ordner); `hidden = 0` blendet innerhalb eines ausgeblendeten Ordners wieder ein.

**Garmin-Freigaben:** `garmin_shares(owner_id, item_id, grantee_kind, grantee_id)` (Migration 0024) gibt einzelne Garmin-Aktivitäten nur lesend frei; in `access` als `Share(kind="garmin", item_id=…)`, die nie einen Bibliothekspfad deckt (`covers` → False). Karte über `direct_items` in `visible_scope_sql`, `Resolver(direct=…)` (der Besitzer-Ordner blendet sie nicht aus), im Baum unter „Geteilt“ als Knoten `s|g:<item>` (`NodeTarget` `link` mit `share_root`).

**Freigaben:** `shares(owner_id, target_kind, target_ref, grantee_kind, grantee_id, perm)` gibt einzelne Dateien (per Datei-ID – folgt Verschiebungen) oder Ordner (per Pfad, inkl. Unterordner) an Benutzer oder Gruppen mit `r` oder `rw`; nur der Besitzer teilt. Der Abschnitt „Geteilt“ zeigt eingehende *und* ausgehende Freigaben für alle gleich. Stile, Notizen und Typen gehören zum Element und sind für alle Betrachter gleich; ändern darf sie, wer `rw` hat. Umbenennen/Verschieben von Ordnern in der WebUI zieht Stile, Sichtbarkeit, Freigaben und die `folders`-Zeile (Erstelldatum) mit (`relocate_folder_refs`); **Kopieren** (`ops.copy` + `organise.copy_metadata`, auch aus Freigaben mit Leserecht in eigene oder `rw`-Ordner) nimmt Notizen, Typ-Overrides und Stile mit (Items per `idx_in_file`), aber keine Freigaben und kein Ausblenden – die Kopie ist privat; Zeilen zu gelöschten Dateien/Items/Usern/Gruppen räumen Trigger ab.

**Revision:** eine globale Revision (Tabelle `revision`), weil die Karte eines Betrachters Items mehrerer Besitzer mischt. Die Übersicht trägt zusätzlich ein `scope`-Token (Hash der sichtbaren Freigaben): Ändert es sich, lädt der Client komplett neu – so verschwinden auch Items entzogener Freigaben, für die es keine Tombstones gibt.

## 4. Import-Pipeline

1. Datei erkannt (Watcher, Rescan, Upload, ZIP, Garmin-Sync)
2. Hash berechnen → Identität klären (s. o.)
3. Parsen im Process-Pool: `gpxpy` / `fitdecode` / KML
4. Pro Item:
   - Stats berechnen (Höhenmeter mit Glättung, Bewegungszeit mit Geschwindigkeitsschwelle)
   - Geometrie vereinfachen (Douglas-Peucker, ~5–10 m) und quantisieren (1e-5°)
   - Typ über `type_mapping` bestimmen
5. Dedup-Prüfung gegen die andere Quelle
6. Dedup GPX↔FIT und Serien-Erkennung (Worker-Prozess, nach jedem Scan mit Änderungen)
7. Übersichts-ETag des Users invalidieren

## 5. HTTP-API (Auszug)

| Methode | Pfad | Zweck |
|---|---|---|
| GET | `/api/overview` | Alle Items des Users als kompaktes Spaltenformat (`fields` + Zeilen), Tracks als Encoded Polyline (1e-5°) statt GeoJSON-Koordinaten (~⅓ der Größe); der Browser baut daraus GeoJSON. Brotli/gzip einmal pro Revision vorberechnet, ETag/304, Delta per `?since=<revision>` inkl. `deleted`-IDs |
| GET | `/api/items/{id}` | Volle Geometrie + Streams (Höhe, Puls, Speed, Kadenz, Leistung) für den Detaildialog |
| POST | `/api/items/{id}/thumbnail` | Clientseitig erzeugten Screenshot hochladen |
| GET | `/api/items/{id}/thumbnail` | Gecachter Screenshot |
| GET | `/api/geocode?q=&lon=&lat=&submit=` | Ortssuche (Photon, Ausweich Nominatim), serverseitig gecacht |
| GET | `/api/immich/photos` | Fotos mit Ort aus den Zeiträumen sichtbarer Touren: `[id, lon, lat, item]` (ETag) |
| GET | `/api/immich/thumb/{id}`, `/preview/{id}` | Proxy auf Immich-Thumbnail (~250 px) bzw. Vorschau (~1440 px); `id` ist die lokale ID aus dem eigenen Index. Der Schlüssel bleibt serverseitig |
| GET | `/api/immich/original/{id}` | Original, gestreamt, immer als Download |
| GET | `/api/immich/video/{id}` | Video (nur `kind = 'video'`) über Immichs `/video/playback`, gestreamt mit Range (206, Spulen); der Player lädt nichts vor (`preload="none"`) |
| GET | `/api/export/file/{file_id}` | Datei, wie sie auf der Platte liegt |
| GET | `/api/export/folder?owner=&path=` | Ordner als ZIP mit Struktur |
| GET | `/tiles/{name}.pmtiles` | Lokale Extrakte, HTTP-Range-Requests |

Die Zugriffsprüfung (Owner/ACL) erfolgt in **jeder** Route serverseitig.

## 6. Frontend

- **`pathifier_map.js`** (Übersicht): lädt `/api/overview`, cacht in IndexedDB und hält eine GeoJSON-Source.
  - Layer: Tracks je Muster (durchgezogen/gestrichelt/gepunktet), POIs (Symbol-Layer mit Sprite), Heatmap, Immich-Fotos, Relief
  - Filter: eine kombinierte `setFilter`-Expression
  - Python → JS nur über kleine Befehle (`select`, `refresh`, `setFilterState`, `reloadPhotos`); 3D, Relief und Heatmap schaltet der Browser selbst (Einstellungen in `localStorage`)
- **`pathifier_style.js`** (von beiden Karten importiert): baut den Style aus der Kartenkonfiguration des Users (`app/maps.py`: Online-Style-URL, lokales Protomaps-PMTiles mit `@protomaps/basemaps` oder eigener Style), registriert das `pmtiles://`-Protokoll (nur bei lokaler Karte nachgeladen), fügt das Höhenmodell als zwei `raster-dem`-Quellen hinzu (eine für Terrain, eine für Relief) und schaltet 3D (Terrain, Neigung, Drehung, Himmel) bzw. 2D (flach, genordet).
- **`pathifier_data.js`** (von Karte und Dashboard importiert): `OverviewStore` (IndexedDB-Kopie + Delta-Requests auf `/api/overview`), das Filterprädikat `matchesFilter` (dasselbe Format wie Smart Folders) und Formatierer. Karte und Statistik zählen damit garantiert dasselbe.
- **`pathifier_stats.js`** (Seite `/stats`): rechnet alles im Browser aus den Übersichtsdaten – Kennzahlen, gestapelte Balken pro Jahr/Monat nach Typ (ECharts, mit Tabellenansicht), Kalender-Heatmap (SVG, einfarbige Grün-Rampe nach km-Quintilen des Jahres), Rekorde, Tabelle pro Typ. Kein eigener Stats-Endpoint: das spart Upload, und die Filter reagieren ohne Server.
- **Typfarben** (`activity_types.color`, `chart_order`): eine geprüfte kategoriale Palette (Farbfehlsichtigkeit, Mindestabstand benachbarter Farben in der festen Reihenfolge), kein Violett. Drei helle Farben liegen unter 3:1 Kontrast zum Weiß – deshalb stehen Werte immer auch als Text/Tabelle da, und Filter-Chips zeigen die Farbe nur als Swatch.
- **Heatmap:** Punkte alle 200 m entlang der gerade gefilterten Touren (pro Tour gecacht), `heatmap`-Layer bis Zoom ~12, darüber leuchtende Linien derselben Touren. Neu berechnet nur bei Filteränderungen im Heatmap-Modus.
- **`pathifier_detail.js`** (Dialog): Karte + ECharts in einem Modul, Hover-Sync in beide Richtungen, Zoom-Bereich im Diagramm hebt das Segment hervor. Die Detailkarte selbst läuft mit `preserveDrawingBuffer: true` und liefert beim ersten Öffnen den Screenshot (480×320, WebP) – eine zweite Instanz hätte doppelte Tile-Loads bedeutet. ECharts wird erst beim Öffnen des Dialogs nachgeladen.
- **Datums-Slider + Histogramm:** als JS-Komponente, entprellt, wirkt direkt auf die Karte.
- **Responsive:**
  - Desktop: Sidebar links (Baum), Filterleiste oben, Dialog als großes Modal
  - Mobile: Karte im Vollbild, Baum und Filter als Bottom-Sheet, Dialog im Vollbild mit gestapelten Abschnitten, touch-taugliche Slider

## 6a. Performance (Messung Phase 1)

Synthetischer Worst Case (Random-Walk-Tracks vereinfachen schlechter als echte GPS-Tracks):
6000 Tracks + 1000 POIs, 10-Mbit-Drosselung, Headless-Chromium mit Software-WebGL.

| Messpunkt | Ergebnis | Ziel |
|---|---|---|
| Erstimport 4656 Dateien (1,1 GB), 4 Worker | 31 s, UI bleibt bedienbar | Hintergrund |
| Übersicht roh / Brotli, Aufbau + Kompression | 6,4 MB / 3,8 MB, 0,65 s einmal je Revision | – |
| Erster Aufruf ohne Cache bis Karte fertig | 6,6 s (Übersicht nach 4,8 s übertragen) | < 5 s |
| Folgeaufruf (IndexedDB + 304) | 2,4 s, 70 kB | Browser-Cache |
| Filteränderung (Karte + Liste, 7000 Items) | 5 ms | < 100 ms |

Der Kaltstart liegt knapp über dem Ziel. Hebel: `PATHIFIER_OVERVIEW_TOLERANCE_M=15` (−20 %, ≈ 2,9 MB),
echte Tracks (deutlich glatter), echte GPU statt Software-Rendering.

## 6b. Garmin

- **Schnittstelle** `app/integrations/garmin.py`: `GarminBackend` → `LoginSession` (Passwort + optional MFA) und `GarminClient` (Aktivitäten listen, Original-FIT laden, Tokens exportieren). Echte Implementierung über `garminconnect` (`return_on_mfa=True`; der MFA-Zwischenzustand hängt an der Instanz und bleibt nur im Speicher, max. 10 min). Tests laufen gegen ein Fake-Backend.
- **Tokens** verschlüsselt in `credentials` (Fernet, Schlüssel aus `PATHIFIER_SECRET_KEY` abgeleitet), nach jedem Sync aktualisiert zurückgeschrieben. Das Passwort wird nie gespeichert.
- **Sync** (`GarminService`): Erstsync liest die ganze Liste, inkrementell bis zur ersten Seite ohne Neues – außer bei einem vom Nutzer gestarteten Sync (`request_sync(full=True)`) und einmal am Tag (`garmin_state.full_list_at`, `FULL_LIST_EVERY_S`): dann die ganze Liste, damit umbenannte/umtypisierte/bearbeitete ältere Aktivitäten ankommen (`_apply_titles` zählt die Änderungen für die Statuszeile). Downloads gedrosselt (`PATHIFIER_GARMIN_DOWNLOAD_DELAY_MS`), älteste zuerst, atomar nach `users/<u>/garmin/<activityId>.fit`. Aktivitäten ohne FIT (manuelle Einträge) werden gemerkt und nicht bei jedem Sync neu versucht. Alle 25 Downloads wird indexiert, damit sich die Karte füllt. Fehler landen in `garmin_state`, nie im Rest der App. Periodisch alle `PATHIFIER_GARMIN_SYNC_INTERVAL` Sekunden.
- **Index:** Der Scanner behandelt den Garmin-Ordner als zweite Quelle (`files.source = 'garmin'`); Titel und Typ kommen aus `garmin_activities` (Garmin Connect), Summenwerte aus der FIT-Session.
- **Nachbearbeitung** (im Worker-Prozess, nach jedem Scan mit Änderungen): Dedup GPX↔FIT (Start ±3 min, Dauer ±15 %, Startpunkt < 300 m; die Library-Kopie bekommt `duplicate_of` → Garmin-Item und gewinnt: In `/api/overview` trägt das *Garmin*-Item `dup` und fällt aus Karte, Statistik, Heatmap und Fotoebene; neue/entfernte Verknüpfungen erhöhen `updated_rev` auf beiden Seiten) und Serien/Gruppen (aufgezeichnete Touren aus Bibliothek und Garmin, Garmin-Zwillinge nur über ihre Library-Kopie; Start/Ende < 300 m, auch vertauscht; Länge ±15 %; mittlere Formabweichung < 250 m; ≥ 3 Touren; IDs, Namen und Ausblenden bleiben bei Neuberechnung erhalten).
- **Garmin-Export-Import** (`app/integrations/garmin_import.py`, über `GarminService.import_export`, gleiche Sperre wie der Sync): entpacken (auch verschachtelte ZIPs) in `data/tmp/`, FITs im Worker-Pool prüfen (nur Aktivitäten mit GPS), als `<activityId>.fit` bzw. `import-<start>.fit` in den Garmin-Speicher kopieren, Titel/Typen aus `*summarizedActivities*.json` nach `garmin_activities` (downloaded = 1). Der Sync benennt Dateien, deren Name keine bekannte Aktivitäts-ID ist, bei gleicher Startzeit (± 1 min) um, statt herunterzuladen (`_adopt_imported`).
- **Fotosuche** (`/api/immich/search`, `app/api/immich.py`): Immichs `POST /api/search/smart` (CLIP) mit dem Schlüssel des Users, eine Seite (`page`, höchstens `SEARCH_PAGES`) der besten `SEARCH_SIZE` Assets → lokale IDs → Touren über dieselbe Zeit-Zuordnung wie die Foto-Ebene (±`MARGIN_S`, sichtbare, aufgezeichnete Touren ohne Garmin-Zwilling, Fotos mit Ort nur nahe der Tour) → `{tours, photos, total, unlocated, more}`; `photos` enthält jeden Treffer mit Ort (auch ohne Tour; ohne GPS auf die Strecke gesetzt). `size` erlaubt eine kleine erste Seite (der Browser holt erst 10, dann die volle Seite). Fotos ohne GPS, deren Tour-Zeiten noch nicht im Cache liegen (`cache/timed/<sha256>-<idx>.npy`, `timed_points` im Prozess-Pool), stehen in `pending`; `GET /api/immich/search/place?ids=` setzt sie nachträglich. Der Browser zeigt alles per Fokus, filtert nach dem Foto-Modus („Fotos“: nur Fotos der gefilterten Touren, „Alle Fotos“: Zeitraum), „Mehr“ hängt die nächste Seite an.
- **Wetter** (`app/integrations/weather.py` + `weather_sync.py`, Dienst `WeatherService`, stündlich): aufgezeichnete Touren ohne passendes `item_weather` (Schlüssel `place_key` = gerundeter Ort ~5 km + Stunden; ändern sich Zeit/Ort, wird neu geholt), neueste zuerst, gruppiert nach Ort und Tagen (eine Anfrage pro Gruppe), höchstens `REQUESTS_PER_RUN`, 1 s Pause. Archiv (`PATHIFIER_WEATHER_URL`) bzw. für die letzten ~6 Tage der Forecast-Dienst; `summarize` macht aus den Stunden der Tour Kategorie/Temperaturen/Niederschlag/Wind. Speichern hebt `items.updated_rev` → die Übersicht (`wx`, FORMAT_VERSION 7) liefert es als Delta; `library.changed` am Ende des Laufs. Fehler/429 beenden den Lauf ohne etwas zu markieren.
- **Zusammenfassungen** (`app/integrations/garmin_summary.py`, Migration 0026): Die Aktivitätsliste, die der Sync ohnehin liest, trägt Garmins Zusammenfassung jeder Aktivität – keine zusätzliche Anfrage. Der rohe Eintrag liegt in `garmin_activities.summary` (die API ist inoffiziell; spätere Auswertungen brauchen so keine neuen Anfragen), die gelesenen Werte als Spalten (Kalorien, Puls, Belastung, Trainingseffekt + Label, Intensitätsminuten, Zeit in HF-Zonen, Sätze/Wdh.). `summary_rev` steigt nur bei Änderungen (ETag von `/api/garmin/activities` zusammen mit der globalen Revision). Fehlt die Zusammenfassung (vor dem Speichern synchronisiert, ältere Daten), liest der Sync das FIT der Aktivität einmal (`app/ingest/fit.py: fit_summary` – Session-Summen, Trainingseffekt, `time_in_zone`/`time_in_hr_zone`, aktive Sätze; Merker `fit_read`, Migration 0027); Listenwerte gewinnen. `rows` findet das Item auch über die Startzeit (Dateien aus dem Export, die nicht nach der Aktivitäts-ID heißen). **Aktivitäten ohne Strecke** (Krafttraining, Laufband, manuelle Einträge; `HAS_TRACK_SQL`: kein Item per Aktivitäts-ID und keins mit gleicher Startzeit ± 2 min, auch keine Bibliothekskopie) erscheinen im Garmin-Baum (`ga:<id>`, `nomap`), in der Statistik (`noTrack` in `pathifier_stats.js`, Art `activity` ohne Geometrie – `matchesFilter` lässt sie zu) und in einer eigenen Detailansicht (`app/ui/activity_detail.py`), nie auf der Karte. Neue Typen Kraft/Fitness (geprüfte Farben, Sonstiges bleibt zuletzt).
- **Belastung** (Statistik, `pathifier_load.js`, Tests `tests/js/load_test.mjs`): aus den Zusammenfassungen im Browser – gleicher Filter wie das Dashboard (ohne Zeitraum für den Verlauf davor), ausgeblendete Items bleiben draußen. Wert = Garmins `activityTrainingLoad`, sonst Edwards-TRIMP aus der Zeit in den Zonen, sonst Banister-TRIMP aus Ø-Puls und Dauer (`hrProfile`: Max ≈ 98. Perzentil der beobachteten Maxima, Ruhe 60 bzw. Median des Garmin-Ruhepulses); fehlende Werte der Zusammenfassung ergänzt `garmin_summary.rows` aus dem indizierten FIT. Ohne Zeitraum beginnt die Achse bei der ersten Aktivität mit Wert; ohne Werte ein Hinweis statt leerer Fläche. Garmin-Aktivitäten ohne Strecke öffnen beim Anklicken direkt ihre Details. Ansichten Typ/Effekt (Garmins Label → locker/intensiv aerob/anaerob, Kraft über den Typ; ohne Label aus den TE-Werten)/Zonen/Kalorien, pro Woche (Montag) oder Monat; akut 7 Tage vs. chronisch 28 Tage/4 (Linie „Ø 4 Wochen“, Verhältnis mit den üblichen Bändern 0,8/1,3/1,5). Punch-Card Wochentag × Stunde über alle gefilterten Aktivitäten. Farben für Effekt und Zonen geprüft wie die Typpalette.
- **Kombinierte Auswertungen** (Statistik): *Hausrunden* über `/api/stats/loops` (`app/library/loops.py`: eigene, nicht ausgeblendete Gruppen, je Tour Meter pro Herzschlag = (Strecke/Bewegungszeit in m/min) / Ø-Puls, Garmin-Aktivität + Bibliothekskopie als ein Punkt, höchstens 6 Gruppen ab `MIN_TOURS`; Trend per kleinster Quadrate, erst ab 2 Monaten Spanne). *Intensitätsverteilung* (`polarisation`/`polarClass`), *Draußen/drinnen* (Einträge mit vs. ohne Strecke) und *Regelmäßigkeit* (`consistency`: Wochen ab Montag, die laufende Woche bricht eine Serie nicht) rein im Browser. *Erholung* im Gesundheits-Widget `recovery` (`recovery` in `pathifier_load.js`): Tage nach Belastung (Terzile der eigenen Trainingstage, sonst 50/120) gegen den Median der 14 Tage davor am Morgen danach (HRV %, Ruhepuls bpm, Schlaf-Score), dazu je Effekt und Tage bis die HRV wieder ≥ 97 % der Basis ist.
- **Gesundheitswerte** (`app/integrations/garmin_wellness.py`, am Ende jedes Garmin-Syncs): Range-Endpunkte von `garminconnect` (Schritte, Schlaf, VO2max, HRV je 28 Tage – HRV erst ab `HRV_SINCE` 2022, Ruhepuls 180, Gewicht/Blutdruck 365); keine Quelle mit einer Anfrage pro Tag (der Tagesdurchschnittspuls fiel deshalb weg, Migration 0018 – Garmin antwortet für Tage ohne Daten mit einem Fehler, der die Geschichte blockierte). Pro Quelle merkt `garmin_wellness_state` den geholten Bereich; jeder Sync holt erst die letzten Tage (älteste zuerst, keine Lücke bei Abbruch), dann ältere Abschnitte, reihum mit höchstens `CALLS_PER_SYNC` Anfragen. Noch unvollständige Verläufe meldet `/api/garmin/wellness` als `pending` ({Metrik: erster geholter Tag}; Widget-Hinweis, Menü der Statistik `app/ui/stats_sidebar.py`); `wellness_rev` steigt auch, wenn der Verlauf weiter zurückreicht. Werte in `garmin_wellness` (Benutzer, Metrik, Tag); `garmin_state.wellness_rev` steigt nur bei echten Änderungen und ist das ETag von `/api/garmin/wellness` (eine Liste pro Metrik ab `start`). Fehler einer Quelle überspringen sie bis zum nächsten Sync, Drosselung beendet nur diesen Teil; nur abgelaufene Anmeldung schlägt durch. Widgets: `pathifier_wellness.js` + reine Hilfen `pathifier_welldata.js`; ausgeblendete Widgets in `prefs.hidden_widgets`, gleitender Mittelwert (`movingAverage`, nachlaufend, über die ganze Geschichte gerechnet und dann wie die Werte zu Wochen-/Monatsmitteln gebündelt) in `prefs.wellness_smooth`.
- **Abschnitte** (`app/library/segments.py`, im Worker-Pool): Kandidaten per Bounding-Box und vereinfachter Linie, dann aus der vollen Datei die schnellste Passage erst nahe A (40 m), dann nahe B, höchstens 1,6× so lang wie A → B auf der Referenz. Kennzahlen: Zeit, Distanz, Anstieg, Ø Puls/Leistung. Gespeicherte Abschnitte merken sich das Ergebnis pro Tour (`segment_efforts`, Signatur aus Datei-Hash, Index und `EFFORT_VERSION`): erneutes Öffnen liest nur geänderte oder neue Touren. Detail- und Gruppenkarte zeigen gespeicherte Abschnitte, die die gezeigten Touren von A nach B fahren, als helles Band (`pathifier_known.js`); Klick wertet ihn aus.
- **Geplant/aufgezeichnet:** `<rte>` und FIT-Courses sind geplant; sonst entscheiden Zeitstempel (≥ 50 % der Punkte, ≥ 60 s) und die Gleichmäßigkeit der Geschwindigkeit (Variationskoeffizient < 3 % = vom Planer ausgefüllt). Geplante Touren schicken in `/api/overview` keine Zeiten (`plan`), nehmen nicht an Dedup, Gruppen, Fotos und Statistik teil.
- **Duplikate** (`app/library/duplicates.py`): nur innerhalb der eigenen Bibliothek und nur für den Besitzer sichtbar (die Hinweise nennen Pfade außerhalb von Freigaben).
- **Kartenebenen** (`pathifier_style.js`): Reihenfolge Basiskarte-Flächen | Satellit | Relief | Höhenlinien | Basiskarten-Beschriftung | eigene Layer. Höhenlinien erzeugt `maplibre-contour` (vendored) im Browser aus derselben DEM-Quelle, lokal direkt aus `terrain.pmtiles`.
- **Privatsphäre:** Garmin-Daten gehören nur dem Besitzer – Freigaben greifen ausschließlich auf Library-Dateien, auch bei Freigabe der ganzen Bibliothek; Ausnahmen sind in freigegebene Ordner verknüpfte und direkt freigegebene Aktivitäten (`garmin_shares`), beide nur lesend. Andere sehen die Library-Kopie wie jede andere Datei; von ihrem Garmin-Zwilling erfahren sie nichts (der Detaildialog verlinkt die Zwillinge nur für den Besitzer).
- **Export:** „In Library übernehmen“ wandelt FIT → GPX (mit Puls/Kadenz/Leistung). `/api/export/course/{id}` liefert jeden Track als FIT-Course (für den Ordner `NewFiles` am Gerät oder den Import in Garmin Connect).

## 6c. Immich

- **Verbindung** pro User: Adresse + API-Schlüssel (verschlüsselt in `credentials`), Test über `GET /api/users/me`. Ein anderer Server verwirft den Index.
- **Fotoorte korrigieren** (`app/integrations/immich_geofix.py`, Karte `app/ui/immich_geofix.py`): `dry_run` synchronisiert erst (`sync(wait=True)`), dann `select` (rein, getestet): eigene aufgezeichnete Touren ohne Garmin-Zwilling, Fotos zwischen Start und Ende (ohne Rand), pro Tour ≥ `MIN_SHARED` Fotos auf exakt einem Ort nahe der Tour (`NEAR_DEG`), gleich wie dicht nacheinander aufgenommen (Pause, Serie); neue Position über die gecachten Tour-Zeiten (`app/integrations/track_points.py`), nur Verschiebungen < `MIN_MOVE_M` (1 m, schon korrigiert) fallen weg. `apply` schreibt pro Foto `PUT /api/assets/{id}` {latitude, longitude} – nur wenn `GET /api/assets/{id}` noch den alten Ort liefert –, protokolliert in `immich_geofix`, aktualisiert `immich_assets` und `immich_state.rev`; `undo` setzt einen Lauf (`batch`) zurück, wieder nur, wo Immich noch den geschriebenen Ort hat. Fehlt das Recht `asset.update` (403), bricht der Lauf ab.
- **Index** (`ImmichService`, `immich_assets`): `POST /api/search/metadata` seitenweise, inkl. Papierkorb (`withDeleted`), damit gelöschte Fotos herausfallen. Inkrementell über `updatedAfter` (größtes gesehenes `updatedAt`), einmal täglich voll (erkennt endgültig Gelöschtes). Ausgelassen: Papierkorb, `visibility` hidden (Bewegtteil von Live-Fotos) und locked. Die Revision in `immich_state.rev` steigt nur bei echten Änderungen (ETag des Layers).
- **Zuordnung:** Foto gehört zur Tour, wenn `taken_at` zwischen Start − 10 min und Ende + 10 min liegt. Es zählen immer die Fotos des **Betrachters**, auch bei geteilten Touren.
- **Detaildialog:** Thumbnail-Streifen (Lazy Loading, erst 40), Marker auf der Detailkarte (erst nach dem Kartenscreenshot gezeichnet), Viewer mit Vorschaugröße; Original nur auf Klick.
- **Kartenlayer:** optional (Chip „Fotos“, pro Browser gemerkt), geclustert. Sichtbar ist ein Foto, wenn eine seiner Touren den aktuellen Filter passiert – gerechnet im Browser. Clusterzahlen werden als Bild gezeichnet (der Fallback-Stil hat keine Glyphen).
- **Proxy-Sicherheit:** nur IDs aus dem eigenen Index, nur Bildtypen (JPEG/WebP/PNG/AVIF) für Thumbnails, `nosniff`, Originale immer mit `Content-Disposition: attachment`.

## 6c½. Suche

- **Eigene Touren** filtert das Suchfeld der Karte im Browser aus den geladenen Übersichtsdaten (bis 5 Treffer, neueste zuerst).
- **Orte** über `/api/geocode` (`app/integrations/geocode.py`): Photon (Standard) beim Tippen, entprellt 350 ms, ab 3 Zeichen, mit dem Kartenmittelpunkt als Bias; Nominatim nur auf Enter (keine Autovervollständigung laut Nutzungsrichtlinie), serverweit höchstens 1 Anfrage/s, identifizierender User-Agent. Auf Enter springt bei Ausfall der jeweils andere Dienst ein. Cache: 1000 Anfragen, 24 h, Bias auf ganze Grad gerundet.
- Wahl pro User in `users.settings_json` (`geocoder`), Server-Standard `PATHIFIER_GEOCODER` (`off` schaltet die Ortssuche für alle ab). Namen aus der Suche werden nur als Text gerendert.

## 6d. Karten und Höhenmodell

- **Quelle pro User** (`users.map_source`): `online` (Style von `PATHIFIER_MAP_STYLE_URL`, der Browser lädt beim Anbieter) oder `local` (nur wählbar, wenn `tiles/basemap.pmtiles` existiert).
- **Dunkler Modus** (`prefs.theme`: hell/dunkel/wie das Gerät, Konto → Darstellung): `map_config` liefert in `basemap.dark` die dunkle Variante (online `PATHIFIER_MAP_STYLE_DARK_URL`, lokal Protomaps-Flavor „dark“ bzw. `tiles/basemap.dark.style.json`); welche der Browser nimmt, entscheidet der eigene Kartenstil (`prefs.map_theme` → `config.theme`: „Wie die App“ / hell / dunkel, Konto → Karte).
- **Höhenmodell:** bei `local` mit `tiles/terrain.pmtiles` vom Server, sonst `PATHIFIER_DEM_URL` (Standard: AWS Terrain Tiles, terrarium, bis z15; der Browser lädt direkt). Ohne beides keine 3D-/Relief-Schalter.
- **`/tiles/{pfad}`**: nur angemeldet, nur `.pmtiles`, `basemap.style.json`, `fonts/**.pbf`, `sprites/**.{json,png}` innerhalb des Tiles-Ordners. Range-Requests über Starlettes `FileResponse` (206-Antworten werden nie gzip-komprimiert), `Cache-Control: private, max-age=86400` plus ETag.
- **Upload-Budget:** Die lokale Karte kostet Server-Upload (Vektorkacheln ~20–60 KB); die Online-Karte keinen. Deshalb ist online der Standard.

## 7. Auth

- `PATHIFIER_AUTH_MODE`: `local` (Standard), `header` oder `oidc`. Alle Wege enden in einem lokalen `User`; Sessions über NiceGUI `app.storage.user` (`{user_id, session_version, via}`).
- **Forward-Auth** (`app/auth/forward.py`): ASGI-Middleware liest `Remote-User`/`Remote-Groups` nur von Anfragen, deren Absender in `PATHIFIER_TRUSTED_PROXIES` liegt, und legt die Identität in eine Kontextvariable. `session.current_user()` folgt ihr bei jeder HTTP-Anfrage (Wechsel des Benutzers = neue Session); Websocket-Events nutzen die Session des letzten Seitenaufrufs.
- **OIDC** (`app/auth/oidc.py`, Routen `/auth/oidc/login` und `/auth/oidc/callback`): Authorization Code mit PKCE (S256), `state` und `nonce` in der Browser-Session, max. 10 min. Das ID-Token kommt direkt vom Token-Endpoint über TLS; geprüft werden `iss`, `aud`/`azp`, `exp`, `nonce`, `sub` (OIDC Core 3.1.3.7: TLS statt Signaturprüfung). Gruppen aus dem ID-Token oder vom Userinfo-Endpoint (nur bei gleichem `sub`).
- **Konten** (`app/auth/sso.py`): Suche per `external_id` (`<issuer>|<sub>`), sonst per Benutzername (lokales Konto wird verknüpft); anlegen mit unbenutzbarem Passwort (`!`), wenn `PATHIFIER_AUTH_AUTOCREATE`. Admin-Recht folgt `PATHIFIER_AUTH_ADMIN_GROUP`, außer beim letzten aktiven Admin. Deaktivierte Konten bleiben gesperrt.
- **Passwort vergessen** (lokale Konten, ohne E-Mail): `/reset` mit Wiederherstellungscode (`users.recovery_hash`, Argon2, ~100 Bit, einmalig; angelegt unter „Konto“ nur mit dem aktuellen Passwort, damit eine gekaperte Sitzung nicht reicht) oder mit einem Einmal-Link des Admins (`password_resets`: SHA-256 des Tokens, 24 h; neuer Link oder gesetztes Passwort entwertet alte). Falscher Name und falscher Code sind nicht unterscheidbar. Nicht für SSO-Konten. Danach `set_password` (beendet alle Sitzungen).
- **Benutzer löschen** (`app/user_removal.py`): wartet auf laufende Garmin-/Immich-Abgleiche und Scans des Benutzers (`_quiet`, max. 2 min), löscht die Zeile (Kaskaden) und dann `users/<name>/` (Symlinks werden nicht verfolgt, nicht Löschbares landet im Log) sowie Caches: `thumbs/<item>-*`, `immich-mini/<user>/`, `timed/<sha>-<idx>` nur ohne andere Besitzer derselben Datei. Vorher prüft `check_deletable` den letzten Admin, damit nie Daten ohne Konto-Löschung verschwinden.
- Lokale Anmeldung bleibt (abschaltbar mit `PATHIFIER_AUTH_LOCAL_LOGIN=false`) als Notzugang. Admin-Bootstrap über `PATHIFIER_ADMIN_USER` / `PATHIFIER_ADMIN_PASSWORD` beim ersten Start.

## 7a. Betrieb: Sicherung, Jobs, System-Seite

- **Sicherung** (`app/backup.py`): SQLite-Online-Backup-API nach `backups/index-<zeit>.sqlite`, `PRAGMA quick_check` auf der Kopie, Journal `DELETE` (eine Datei), Rotation nach `PATHIFIER_BACKUP_KEEP`. Periodisch (`PATHIFIER_BACKUP_INTERVAL`), per Button und per CLI (`python -m app.backup`). Details: `docs/BACKUP.md`.
- **Jobs** (`app/jobs.py`): Scan, Garmin-Sync, Immich-Abgleich und Sicherung melden sich in einem Register im Speicher (laufend + letzte 300). Ein Ring-Puffer am Root-Logger hält die letzten 300 Warnungen/Fehler.
- **`/admin/system`** (nur Admins, aktualisiert sich alle 5 s): Kennzahlen (Dateiprobleme, DB- und WAL-Größe, letzte Sicherung), Jobs, Dienste pro Benutzer (Dateien, Probleme, letzter Scan, Garmin, Immich, „Neu einlesen“), unlesbare Dateien und Sync-Konflikte, Protokoll-Warnungen.

## 8. Deployment

- Ein Image (Python-Slim + Wheels), Healthcheck-Endpoint `/healthz`.
- `compose.yaml`: Volume `/data`, Env-Datei mit `PATHIFIER_SECRET_KEY` und Admin-Bootstrap.
- Läuft im Proxmox-LXC mit Docker, extern über Nginx Proxy Manager + Authelia.
- ⚠️ Websocket-Support im NPM-Proxy-Host aktivieren, sonst funktioniert NiceGUI nicht.
- NiceGUI-`reconnect_timeout` 20 s: kurzes App-Wechseln am Handy lädt die Seite nicht neu.
- ⚠️ Liegt die Library auf einem NFS-Mount vom NAS, auf UID/GID-Mapping zwischen Container, LXC und NFS achten.
