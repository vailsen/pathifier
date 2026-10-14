# CLAUDE.md – Pathifier

> "All your tracks, one map" – selbstgehosteter Webdienst, der GPX-Tracks, Garmin-FIT-Aktivitäten und POIs auf einer gemeinsamen Karte darstellt, filtert und auswertet.

Detaillierte Dokumente:
- `docs/SPEC.md` – Funktionsumfang (was)
- `docs/ARCHITECTURE.md` – Datenmodell, Speicherlayout, Schnittstellen (wie)
- `docs/ROADMAP.md` – Phasen, MVP-Schnitt, offene Fragen

## Stack

| Bereich | Wahl |
|---|---|
| Sprache | Python 3.12, Paketverwaltung mit `uv` |
| UI/Server | NiceGUI (FastAPI darunter, eigene HTTP-Routen unter `/api`) |
| Karte | MapLibre GL JS als eigene NiceGUI-Vue-Komponente (vendored unter `app/static/vendor/`) |
| Diagramme | ECharts, **clientseitig im selben JS-Modul** wie die Detailkarte |
| Datenbank | SQLite (WAL-Modus), einziger Ort für Index **und** Nutzer-Metadaten |
| Parsing | `lxml` (gehärteter Parser) für GPX/KML/KMZ – schnell und verlustfreies GPX-Rückschreiben; GeoJSON via `json`; FIT via `fitdecode` bzw. `garmin-fit-sdk` (Phase 3) |
| Geometrie | `shapely`, Douglas-Peucker-Vereinfachung beim Import |
| Integrationen | `garminconnect` (inoffiziell!), Immich-REST via `httpx` |
| Auth/Krypto | `argon2-cffi` (Passwörter), `cryptography.Fernet` (Tokens) |
| Dateiüberwachung | `watchfiles` + periodischer Polling-Rescan |
| Deployment | Docker-Image, Compose, im Proxmox-LXC hinter Nginx Proxy Manager + Authelia |

## Harte Regeln (nicht verletzen)

1. **Große Geodaten nie über den NiceGUI-Websocket.** Übersichts-GeoJSON, Detail-Streams und Thumbnails laufen über normale FastAPI-Endpoints (Brotli/gzip, ETag).
2. **Kartenfilter und Chart↔Karte-Verknüpfung laufen im Browser (JS).** Datums-Slider, Filter und Hover-Sync dürfen keinen Server-Roundtrip pro Event auslösen. Python setzt nur Zustand.
3. **CPU-lastiges nicht im Event-Loop:** Parsing, Vereinfachung und Hashing laufen in `run.cpu_bound` bzw. einem Process-Pool, Imports als Hintergrundjob mit Fortschritt.
4. **Library-Dateisystem ist die Wahrheit für Geometrien**, SQLite für alles, was der User zusätzlich pflegt (Notizen, Stile, Ausblenden, Typen). Keine JSON-Sidecars.
5. **Garmin-Daten liegen getrennt** (`/data/users/<u>/garmin/`) und werden nur vom Sync geschrieben, nie vom User.
6. **Tokens (Garmin, Immich) nur verschlüsselt** in SQLite. Den Key liefert die Env-Variable `PATHIFIER_SECRET_KEY`. Das Garmin-Passwort wird nie gespeichert, nur die OAuth-Tokens.
7. **Keine OSM-Tiles bulk vom Server laden** (verstößt gegen die OSM Tile Usage Policy). Die lokale Kartenoption läuft ausschließlich über PMTiles-Extrakte.
8. **Upload-Budget:** Der Server hat ~10 Mbit Upload. Jede Antwort an den Client ist schlank zu halten (Quantisierung, Kompression, Caching, Thumbnails statt Originale).
9. **Responsive:** Jede Ansicht muss auf Desktop-Browser **und** Smartphone bedienbar sein (Touch, schmale Viewports).

## Design

- Hell, freundlich, modern. **Kein** Dark-Theme als Default, **keine** KI-typischen Lila-/Violett-Töne.
- Warmer heller Neutralton als Hintergrund, **ein** Outdoor-Akzent (Waldgrün oder Signal-Orange, noch festzulegen), Schrift Inter, viel Weißraum.
- Die Karte ist das Hauptelement. Baum, Filter und Details liegen als einklappbare Panels darüber, auf Mobile als Bottom-Sheet bzw. Drawer.
- Theme zentral in `app/ui/theme.py` (`ui.colors()`, Quasar-Overrides).

## Repo-Layout (Ziel)

```
app/
  main.py            # NiceGUI-Start, Routen registrieren
  config.py          # Settings aus Env
  db/                # Verbindung, Migrationen (nummerierte .sql), Queries
  auth/              # lokale User, Session, Provider-Abstraktion (später OIDC/Header)
  library/           # Scanner, Watcher, CRUD, ZIP-Import/Export, GPX-Rückschreiben
  ingest/            # Parser (gpx, fit, kml), Stats, Vereinfachung, Dedup, Serien
  integrations/      # garmin.py, immich.py
  api/               # FastAPI-Routen (/api/...)
  ui/                # Seiten, Komponenten, theme.py
  static/js/         # pathifier_map.js, pathifier_detail.js (MapLibre + ECharts)
tests/
docs/
Dockerfile
compose.yaml
```

## Konventionen

- `ruff` (Lint + Format), Typ-Hints überall, `pytest`.
- UI-Texte deutsch, Code und Bezeichner englisch.
- DB-Migrationen: `app/db/migrations/NNNN_beschreibung.sql`, beim Start in Reihenfolge angewendet.
- Konfiguration nur über Env-Variablen (`PATHIFIER_*`), Defaults in `config.py`.
- Testdaten: kleine GPX/FIT/KML-Fixtures in `tests/fixtures/`. Für Performance-Tests den synthetischen Generator `tests/synth/` nutzen (1000 Tracks + 5000 Aktivitäten + POIs).
- UI-Tests laufen mit NiceGUIs simuliertem `user`-Fixture (`main_file = app/main.py`); Elemente, die Tests ansprechen, per `.mark("…")` markieren.

## Befehle

```bash
uv sync                          # Abhängigkeiten
uv run python -m app.main        # Dev-Server (braucht PATHIFIER_SECRET_KEY, s. README)
uv run pytest                    # Tests
uv run ruff check . && uv run ruff format .
docker compose up --build        # lokal als Container
uv run python -m tests.synth --out ./data   # synthetische Testdaten (1000/5000/500)
```

## Bekannte Stolpersteine

- **NFS:** inotify greift auf NFS-Mounts nicht. Deshalb ist der Polling-Rescan Pflicht und kein bloßer Fallback.
- **Syncthing:** `.stfolder`, `.stignore`, `.syncthing.*.tmp` ignorieren. `*.sync-conflict-*` nicht importieren, sondern in der UI als Konflikt melden.
- **MapLibre `line-dasharray`** ist nicht zuverlässig data-driven. Deshalb gibt es einen Layer pro Linienmuster mit Filter.
- **POI-Symbole** sind Garmin-`<sym>`-Namen (`app/ingest/symbols.py`). Garmins Grafiken sind proprietär – gezeichnet wird mit Material-Glyphen.
- **Notizen** kommen in geteilten Ordnern von anderen Personen: nur über `ui.markdown` (sanitized) rendern, nie `ui.html`.
- **NiceGUI-Komponenten:** Der JS-Dateiname wird zum JS-Bezeichner – keine Bindestriche (`pathifier_map.js`).
- **MapLibre-Ausdrücke:** `zoom` nur ganz außen in `interpolate`/`step` – keine `["+", <zoom-interpolate>, n]`-Konstrukte.
- **Scans:** `LibraryService.scan()` bündelt parallele Anfragen; wer aufruft, wartet, bis ein Scan *nach* seinem Aufruf fertig ist. Die Revision steigt nur bei echten Änderungen (sie ist das ETag der Übersicht).
- **`garminconnect`** ist inoffiziell und kann durch Garmin-Änderungen oder MFA jederzeit brechen. Der Sync muss robust fehlschlagen und darf den Rest der App nie blockieren.
- **Garmin Courses-Upload** ist noch ungeprüft (ein anderer Endpoint als Activity-Upload). Bis dahin gibt es den FIT-Course-Export (`/api/export/course/{id}`).
- **Garmin-Login:** MFA-Zwischenzustand hängt an der `Garmin`-Instanz (nur im Speicher). Neue Garmin-Funktionen immer gegen das Fake-Backend in `tests/test_garmin.py` testen; echtes Garmin ist aus der Entwicklungsumgebung nicht erreichbar.
- **Garmin-Daten sind privat:** Freigaben (`shares`) erfassen `files.source = 'garmin'` nur über `garmin_links` in einen freigegebenen Ordner – dann nur lesend. Zugriff auf Items immer über `access.item_permission` (nie `permission_for` mit dem Garmin-Pfad: eine Freigabe der ganzen Bibliothek `''` deckt jeden Pfad), Karte/Listen über `visible_scope_sql`. Fremde verknüpfte Aktivitäten: `shared_links` + `Resolver(..., viewer=…)` (ausgeblendet, wenn alle freigegebenen Ordner es sind), in `/api/overview` mit `src = 'library'`; `view_scope` nimmt die Links ins Scope-Token (Entknüpfen → Vollneuladen, es gibt dafür keinen Tombstone).
- **Immich:** Die Proxy-Routen dienen nur lokale IDs aus dem Index des *anfragenden* Users und nur Bildtypen; nie Asset-UUIDs oder den Schlüssel an den Browser geben. Neue Immich-Funktionen gegen `tests/immich_fake.py` (`httpx.MockTransport`) testen.
- **Karten-Style** entsteht nur in `app/static/js/pathifier_style.js` aus der Kartenkonfiguration (`app/maps.py`); beide Karten nutzen es. Neue Style-Quellen dort ergänzen, nicht in den Komponenten.
- **3D/Terrain:** Hillshade und Terrain brauchen getrennte `raster-dem`-Quellen (`dem`, `dem-relief`). Der Karten-Screenshot wird immer aus der flachen 2D-Karte erzeugt.
- **Filterlogik** gibt es genau einmal: `matchesFilter` in `app/static/js/pathifier_data.js` (Karte + Statistik). Änderungen dort und in `tests/js/data_test.mjs`.
- **Typfarben** sind eine validierte Palette (Migration 0007 + `app/ingest/types.py`, synchron halten). Neue Farben nur nach Prüfung auf Farbfehlsichtigkeit und Kontrast; kein Violett. Text nie in Typfarbe, Farbe nur als Swatch/Linie.
- **Forward-Auth-Header** (`Remote-User`) nur von `PATHIFIER_TRUSTED_PROXIES` glauben – die Middleware in `app/auth/forward.py` ist die einzige Stelle, die sie liest. Nie woanders Request-Header als Identität verwenden.
- **Zeitzone:** Server-seitige Datums-/Zeitanzeige (Baum, Details, Garmin-Titel, Sync-Zeitpunkte, System-Seite) immer über `config.local_tz()` (`PATHIFIER_TIMEZONE` → `TZ` → Europe/Berlin; `tzdata` als Abhängigkeit, das Slim-Image hat keine Zonendaten) – nie `astimezone()` ohne Zone oder `time.localtime` (im Container UTC). Gespeicherte Zeiten bleiben UTC/Unix; Karte und Diagramme formatieren im Browser.
- **Hintergrundarbeit** meldet sich über `jobs.track(...)` (`app/jobs.py`), sonst taucht sie auf der System-Seite nicht auf.
- **Ortssuche:** Nominatim nie beim Tippen abfragen (Nutzungsrichtlinie) und nur über den Geocoder in `app/integrations/geocode.py` (Drosselung, User-Agent, Cache). Tests über `geocode._transport`.
- **Fixture-Reihenfolge in UI-Tests:** Fixtures, die Services patchen, *vor* dem `user`-Fixture aufführen – `user` startet die App und damit die Services.
- **Keine GPX-Kopien aus Garmin:** „In Library übernehmen“ ist entfernt – Verknüpfen ist der einzige Weg. Für Altbestände: `organise.library_copy` + `GarminPanel.replace_copy_dialog` (Kopie löschen, in deren Ordner verknüpfen; nur Ein-Track-Dateien, eigene Daten). Löschen einer Bibliotheks-Kopie berührt die Garmin-Aktivität nie (Test `test_deleting_a_library_copy_keeps_the_garmin_activity`). „In Garmin Connect öffnen“: `detail._garmin_url` (nur Besitzer, `files.garmin_activity_id`).
- **Garmin-Zwillinge:** `items.duplicate_of` sitzt auf der Library-Kopie und zeigt aufs Garmin-Item. Die Library-Kopie gewinnt; `dup` in `/api/overview` markiert das *Garmin*-Item. Neue Abfragen, die Touren zählen/zeigen, Garmin-Items mit Zwilling auslassen (`EXISTS (… d.duplicate_of = i.id)`).
- **Drag & Drop im Baum:** Slot-Template emittiert `node_drop` {source, target, copy}. Ablegen = verschieben, Strg/⌥ = kopieren, über Besitzergrenzen immer kopieren. Touch-Geräte nutzen die Dialoge.
- **Baum-Sortierung:** Sortierwerte stehen in `_Builder.metrics`, nicht in den Node-Dicts (die gehen über den Websocket). Items einer Mehrfach-Datei behalten die Dateireihenfolge.
- **Geplant vs. aufgezeichnet:** wirksamer Wert immer über `repo.RECORDED_SQL` (Override schlägt Parser). Neue Auswertungen, die Zeiten nutzen (Statistik, Gruppen, Fotos, Dedup), planen geplante Routen aus.
- **Kartenebenen** nur über `setupOverlays`/`applyLayers`/`layerMenu` in `pathifier_style.js`; eigene Symbol-Layer mit Präfix `pois`/`photos`/`track`, sonst hält der Anker sie für Basiskarten-Beschriftung.
- **Dialoge aus Listen öffnen**, die neu gerendert werden (Seitenleiste, Aktionsleiste): Dialog unter `ui.context.client.layout` anlegen, sonst löscht das nächste `clear()` ihn mit.
- **Gruppen und Abschnitte sind privat** (enthalten Garmin-Daten); Duplikat-Hinweise nur für den Besitzer.
- **Garmin-Speicher** bleibt app-geschrieben: Sync und Export-Import (`garmin_import.py`) schreiben dorthin, der User nie. Dateiname = Aktivitäts-ID (`<id>.fit`), sonst `import-<start>.fit`; der Sync gleicht über die Startzeit ab.
- **NiceGUI-Events mit Bindestrich** (`$emit("save-place")`) heißen serverseitig camelCase (`savePlace`): `.on("save-place")` funktioniert, im Test aber `trigger("savePlace")`.
- **Tour-Farbabstufung** gibt es zweimal: `tourShade` (`pathifier_data.js`) und `tour_shade` (`app/library/colors.py`); `tests/test_colors.py` vergleicht beide.
- **Screenshot via `canvas.toDataURL()`** braucht `preserveDrawingBuffer: true` auf der Screenshot-Karteninstanz.
- **POI-Bilder** (`poi-<glyph>-<farbe>`) vor `setData` in `rebuild()` anlegen: Bilder, die erst über `styleimagemissing` kommen, fehlen bei der ersten Platzierung (POI unsichtbar und nicht klickbar). POI-Namen liegen in einer eigenen Quelle `poi-names` (fehlende Glyphen sollen `items` nicht stören).
- **Abgeleitete Daten** (Gruppen, Abschnitte) haben eine Version (`DERIVED_VERSION` in `postprocess.py`, `app_meta`); erhöhen erzwingt eine einmalige Neuberechnung beim nächsten Scan.
- **Routen-Overlays** (Waymarked Trails) sind Raster-Kacheln, die der Browser direkt lädt (`ROUTE_KINDS` in `pathifier_style.js`, `routes` in `maps.map_config`). Nie über den Server spiegeln oder vorab herunterladen (Nutzungsbedingungen wie bei OSM-Tiles).
- **Anzeige-Einstellungen der Übersichtskarte** (Ebenen, Filter-Schalter) und ausgeblendete Bereiche (`hidden_sources`: library/garmin) liegen pro User in `users.settings_json` (`app/prefs.py`), nicht im `localStorage`. Bereichs-Ausblenden wirkt nur im Browser (`isOff`) und lässt die Item-Sichtbarkeit unangetastet.
- **Schnellaktionen im Baum:** Node-Feld `acts` (h/s/r/d) aus `_quick_actions`; der Handler prüft die Rechte erneut.
- **Vue-Slot-Templates** (`add_slot`) sehen keine Browser-Globals (`document`, `window`, `setTimeout`): über das Event gehen (`e.target.ownerDocument`, `.defaultView`), sonst wirft der Handler und es wird nichts emittiert. Objektliterale in Ausdrücken klammern (`({…})[k]`); JSON nie in Attribute einbetten.
- **Elemente aus Mehrfach-Dateien löschen:** `ops.remove_gpx_item` + `organise.item_removed` (rückt `idx_in_file` der späteren Items nach, damit ihre IDs samt Notizen/Stilen bleiben) – mehrere pro Datei immer von hinten nach vorne.
- **Garmin-Titel/-Typ** stehen in `garmin_activities` (gefüllt aus der Aktivitätsliste – ältere Aktivitäten nur beim vollen Lesen: Nutzer-Sync `request_sync(full=True)` oder täglich über `full_list_at`) und kommen per `refresh_garmin_titles` aufs Item – nach jedem Sync/Import/Neuladen über `GarminService._apply_titles` (auch ohne geänderte Datei; Postprocess läuft nur bei Dateiänderungen). „Von Garmin neu laden“ holt die aktuelle Zusammenfassung per `client.get_activity` (`activity_from_detail`: Typ in `activityTypeDTO`, Werte in `summaryDTO`); fehlt ein GPX, werden Titel/Typ trotzdem übernommen.
- **Garmin-Bearbeitungen:** Garmins Original-FIT ändert sich nie; bearbeitete Aktivitäten (Zusammenfassung ≠ `fetched_*` in `garmin_activities`) lädt der Sync als GPX (`<id>.gpx`, FIT → `<id>.fit.orig`). Der `files`-Eintrag wird dabei unter `LibraryService.exclusive()` umbenannt, damit das Item seine ID behält.
- **Drawer-Breite** wird im Browser über `mounted_app.elements[id].props.width` gezogen (kein Websocket-Verkehr pro Bewegung); nur der Endwert geht per `emitEvent("pf-drawer-width")` an den Server (`prefs.drawer_width`).
- **Foto-Marker** (`pth-<id>`, Cluster `pcl-<a>-<b>-<anzahl>` aus `clusterProperties`) entstehen in `styleimagemissing` als Platzhalter, die Mini-Vorschau (`/api/immich/mini/{id}`) folgt per `updateImage`. Weil MapLibre so nachgelieferte Bilder bei der laufenden Platzierung auslässt, wird die Quelle `photos` danach einmal neu gesetzt (gebündelt). Höchstens ~400 Foto-Bilder bleiben in der Karte.
- **Foto-Betrachter** (`app/ui/photos.py`, `open_viewer`): Vorschau bzw. Video (`ui.video`, `preload="none"`, Quelle `/api/immich/video/{id}` mit Range-Durchreichung), darunter Vorschaubild-Leiste (`viewer-thumb-<i>`, aktuelles per `scrollIntoView` mittig). Karten-Popup eines Fotos: „Ansehen“/Bild → Event `photo` (Fotos des Tages), „Tour öffnen“ → `open`.
- **Foto-Marker** zeichnet `app/static/js/pathifier_photos.js` (`ensurePhotoImage`) für Übersicht und Detailkarte; das Hover im Foto-Streifen geht als DOM-Event `pf-photo-hover` an die Detailkarte (kein Server-Roundtrip).
- **PWA** (`app/pwa.py`): Manifest/Service Worker an der Wurzel, Head-Tags für alle Seiten (auch Login). Der Service Worker cached bewusst nichts. `reconnect_timeout` ist lang (300 s), der Keep-alive per `_keep_pings_short` kurz – NiceGUI koppelt beide sonst.
- **Tempo-Einheit** (km/h vs. min/km) pro Aktivitätstyp in `prefs.pace_types`; Tabellen sortieren dann nach Sekunden pro km.
- **„Alle Fotos“** (`/api/immich/photos/all`; `applyFilter` ruft `updatePhotos` immer – es blendet die Ebene auch aus, wenn beide Foto-Modi aus sind, nur der eigene Immich-Index, ETag über die Immich-Revision) und „Fotos“ (nur Touren-Fotos) schließen sich gegenseitig aus und teilen die Quelle `photos`; bei „Alle Fotos“ filtert nur der Zeitraum.
- **Zeitraum-Regler:** `q-range` ist per `:key` an den Ausschnitt (`view`) gebunden – Quasar behält sonst beim Ändern von `min`/`max` die alten Griffpositionen. Mit „Alle Fotos“ umfasst die Monatsachse auch die Fotos; der Leer-Hinweis hängt an `hasItems`, nicht an sichtbaren Touren.
- **Immich-Adressen:** `immich_state.url` ist nur für den Server (oft LAN), Links im Browser („In Immich öffnen“) immer über `ImmichStatus.link_url` (eigene `public_url` → `PATHIFIER_IMMICH_PUBLIC_URL` → `url`).
- **Statische Dateien:** JS-Module unter `/static/js/` werden über die Import-Map auf `?v=<Inhalts-Hash>` umgeschrieben (`theme.versioned`, `register_importmap_override`), CSS-Links ebenso; zusätzlich `no-cache` (`app/cache_headers.py`). Grund: Proxy-Caches (NPM „Cache Assets“) und Browser hielten alte Hilfsmodule neben neuen Komponenten (NiceGUI-Komponenten-URLs ändern sich mit der mtime, `/static` nicht). Neue Module in `app/static/js/` werden automatisch erfasst; in JS weiter mit absolutem Pfad `/static/js/…` importieren.
- **Filter-Sheet (Handy):** Ziehen ändert die Höhe (`bindSheetSwipe`, Touch-Listener mit `passive: false`, `style.height`, gemerkt in `sheetHeight`): nach unten überall (nicht auf Slidern `.q-slider` und nicht, solange darin etwas gescrollt ist), nach oben nur an Griff/Kopf; bleibt in jeder Höhe, erst unter `SHEET_CLOSE_PX` schnappt es weg; geschlossen vergisst es die Höhe (Watcher `panelOpen`), neu geöffnet volle Höhe; Antippen der Suche klappt es zu (`onSearchFocus`). Beim Wechsel auf breit die Höhe entfernen. Pull-to-Refresh ist auf der Kartenseite per `overscroll-behavior-y: none` aus. Fotodichte im Zeitraum-Histogramm (`histogram[].p`) nur bei „Alle Fotos“.
- **Gruppen zusammenführen:** `series.merged_into` zeigt auf die Gruppe, in die eine Gruppe zusammengeführt wurde; die Teile bleiben eigene Serien (Clustering wie bisher, neue Touren landen so automatisch in der Gruppe). Mitglieder immer über die View `merged_members` lesen (nicht `series_members`), Listen nur `merged_into IS NULL`. `detect_series` löscht eine Gruppe mit Teilen nicht, sondern leert sie nur. (`group_members` ist die Tabelle der Benutzergruppen!)
- **Tempo-Voreinstellung:** zu Fuß min/km (`PACE_DEFAULT`), Wahl pro Typ in `prefs` unter `pace` ({typ: bool}); die alte Liste `pace_types` zählt nur noch als eingeschaltet.
- **Aufstiegs-Filter** (`ascMin`/`ascMax`) wie Dauer: in `matchesFilter`, im MapLibre-Filter (`asc`, −1 = ohne Höhendaten) und in Smart Folders.
- **Zusammenführen** behält den Namen der Gruppe, von der es ausgeht (`merge_series(keep, other)`: `other` wird Teil von `keep`).
- **Einblenden** von Touren (Gruppe „Alle Touren einblenden“, Garmin „Alle einblenden“) über `groups.show_items`: erst die eigene Einstellung entfernen, ist die Tour dann noch über Datei/Ordner verborgen, explizit einblenden.
- **Garmin-Verknüpfungen** (`garmin_links`, Migration 0016): Garmin-Aktivität erscheint als Knoten `l:<item>:<ordner>` (`NodeTarget.kind == "link"`), in Freigaben als `s|l:…` (nur lesend, nicht ziehbar, Entknüpfen nur durch den Besitzer). Sichtbarkeit: sichtbar, solange sie an *einer* Stelle sichtbar ist – `Resolver(..., links)` blendet eine verknüpfte Aktivität über Ordner nur aus, wenn ihr Garmin-Ort *und* alle verknüpften Bibliotheksordner ausgeblendet sind (eigene Item-Einstellung gilt für beide); jede neue `Resolver`-Stelle muss `load_links(conn, {viewer})` mitgeben. Bereichs-Schalter: `/api/overview` liefert `linked`, `isOff` blendet solche Aktivitäten erst aus, wenn Bibliothek *und* Garmin aus sind. Link-Knoten nie wie Dateien behandeln (kein Umbenennen/Löschen/Verschieben über Dateioperationen; `rel_path` ist der Ordner). Ordner-Umbenennen/-Löschen über `relocate_folder_refs`/`drop_folder_refs` (dort auch die Links). Drag-Quelle aus dem Garmin-Baum: `gi:<id>`.
- **Simulation/Rennen:** Zeitachse in `pathifier_sim.js` (`timeline`, `stateAt`, `sliceStreams`; Tests in `tests/js/sim_test.mjs`). Streams kommen per HTTP (`/api/items/<id>`), Python schickt nur IDs/Farben/Namen (`run_method("startRace", …)`). In Vue-Komponenten Methoden nie wie Daten-Properties benennen (`race` vs. `startRace`), sonst ruft `run_method` `null` auf.
- **Herauslösen aus GPX:** `ops.extract_gpx_item` (Element unverändert in eine neue Datei) + `organise.item_removed`; Metadaten über `item_metadata`/`apply_item_metadata` nach dem Scan auf das neue Item. Elemente in Mehrfach-GPX-Dateien haben `drag: True`.
- **Auswahl in beiden Bäumen:** `home.reveal` lässt Garmin- *und* Bibliotheksbaum der Kartenauswahl folgen (`clear_selection`, wenn der Baum das Item nicht hat); verknüpfte Aktivitäten stehen in `TreeData.item_nodes`.
- **Simulation/Rennen flüssig halten:** Die zurückgelegte Strecke als `line-gradient` auf der vorhandenen Linie (`lineMetrics`), Vue-Overlay (Regler, Werte) gedrosselt (~5×/s), Karten-Hover (`mousemove` → `nearestIndex`) während der Simulation aus – das war der Hauptgrund fürs Ruckeln. Der Simulationspunkt ist ein Circle-Layer (Teil des Kartenbilds, damit im Video), die Renn-Punkte DOM-Marker.
- **Simulations-Video:** Aufnahme live in der sichtbaren Simulation (`startRecording`/`recordStep`/`finishRecording`): pro Animationsframe wird das zuletzt gezeichnete Bild komponiert und kodiert, dann genau 1/30 s Video weitergerückt – Zeitstempel k/30, daher flüssig unabhängig von der Bildrate. WebCodecs (`VideoEncoder`, H.264 → VP9/AV1) + vendorter `mp4-muxer` (`app/static/vendor/mp4-muxer/`, bei Bedarf importiert). `composeFrame(out, src, rows, x)` zeichnet Karte + Titel/Werte/Profil im 960×540-Raster auf 1920×1080; neue Overlay-Elemente dort mitzeichnen. Fehler/Erfolg als Hinweis in der Karte (`recNote`), nicht nur unter dem Diagramm. Material-Icons im Canvas über die Ligatur. Encoder-Wahl über `probeEncoder`: echte Test-Kodierung eines 1080p-Bilds je Kandidat (H.264 Hardware → H.264 Software → VP9 → AV1) – `isConfigSupported` allein reicht nicht (GPU-H.264 meldet „supported“ und scheitert dann mit „The given encoding is not supported“). Playwrights Chromium hat keinen H.264-Encoder (Test fällt auf VP9 zurück). Format nach Haltung: hochkant (`innerHeight > innerWidth`) 1080×1920, sonst 1920×1080. Während der Aufnahme hat die Karte selbst das Videoformat (`shapeMap`: Rahmen per expliziter Pixelhöhe vergrößert – CSS `aspect-ratio` fällt in der Flex-Spalte des Dialogs auf 0 –, Karte darin zentriert), sonst schneidet das Video den Punkt/Kameraziel weg. Overlay-Einheit `k` aus der kurzen Seite (540er-Raster).
- **3D/VR** (`/vr?ids=…[&sim=1]`, höchstens 60 Touren): `app/ui/pages/vr.py` (Seite) + `app/ui/vr.py` (Zugriff per `item_permission`, Name/Farbe/Datum/`pace` – Hilfen nicht im Seitenmodul, sonst verliert der Test-`user` die Route), Komponente `pathifier_vr.js` (three.js, WebXR `immersive-vr`/`immersive-ar`; `local-floor` nur optional, sonst `local`), reine Geometrie in `pathifier_vrgeo.js` (Tests `tests/js/vr_test.mjs`). Gelände: DEM-Kacheln (höchstens 6×6, `pickGrid`) zu einem `HeightField`, Luftbild ≤ 4096 px als eine Textur, beides aus `map_config`. Touren als `Line2` mit fester Pixelbreite (Auflösung pro Frame: im Headset die Breite *eines* Auges), auf DEM-Höhe; Punkte und Bodenhöhe einmal in `prepareTour` – Überhöhung ändert nur y (kein Neubau, sonst ~1 s Hänger). Werte/Profil über `simRows`/`profilePaths` aus `pathifier_sim.js` (gemeinsam mit der Simulation), im Headset als Canvas an der linken Hand, Tastenbelegung an der rechten. Steuerung wie Google Earth VR: Kopf + linker Stick fliegt (Tempo nach Höhe über Grund), rechter Stick dreht/zoomt *um den Kopf*. Picken über den Winkel zwischen Strahl und Tourpunkten (`pickRay`), nicht per Raycast auf Linien. Handy-AR: DOM-Overlay (`.pf-vr-ui` als Root, `beforexrselect` unterdrückt) mit Gesten auf `.pf-vr-gestures` (ein Finger verschiebt über `fingerOnTable` = Strahl ∩ Tischebene, zwei Finger skalieren/drehen), Abstellen per Hit-Test-Ring. Overlays: Leiste, Hinweis und Werte in einer Spalte `.pf-vr-top` (keine Überlappung bei hoher Leiste); `.pf-vr-top`/`.pf-vr-bottom` selbst `pointer-events: none`, sonst blockieren sie die 3D-Ansicht. Werte-/Profil-Tafel verschiebbar und skalierbar (`panelDown`/`cycleSize`, Lage pro Gerät im `localStorage` – bewusst, Handy und PC wollen andere Plätze). Controller-Modelle aus `vendor/webxr-profiles` (nur Quest-Profile). Tafeln (`tablet`/`legend`): an Griff-Räumen (`grips[hand]`, `DOCK`), mit der anderen Hand greifbar (`panelNear`, Griff in `PANEL_REACH` nimmt die Tafel statt des Modells), loslassen = im Raum (`scene.attach`) oder an der anderen Hand andocken; Y halten = `swapHands`. Modell-Drehung immer über `root.quaternion` (nicht `rotation.y`), weil zwei Hände es frei kippen (Swing der Handlinie + Twist der Handgelenke um sie, Drehpunkt Kopf); Höhe über Grund daher im Modellraum (`heightAboveGround`). Schwere Daten (Streams, Meshes, `tour`) außerhalb von Vue; „Zurück“ schließt den per `window.open` geöffneten Tab.
- **MapLibre 6:** `preserveDrawingBuffer` gehört in `canvasContextAttributes` (die alte Top-Level-Option wird ignoriert → Video/Screenshot ohne Karte).
- **Menüs in Dialogen:** `v-close-popup` in einem `q-btn-dropdown` innerhalb eines `ui.dialog` schließt auch den Dialog – dort Buttons statt Menüeinträgen verwenden.
- **„Nur das zeigen“** (Fokus der Übersichtskarte): `focusOn(ids, label)`/`focusGroup`/`clearFocus` in `pathifier_map.js`, rein im Browser; ersetzt im MapLibre-Filter und in der Liste das Filterprädikat (Ausgeblendetes bleibt aus), merkt den Kartenausschnitt für „Alle zeigen“/Esc. Python schickt nur IDs (`OverviewMap.focus`, `focus_group`); Baum: `LibraryPanel._node_items`/`GarminPanel._node_items` (gleiche Logik wie das Einpassen beim Auswählen).
- **Simulations-Kamera:** Neigung/Abstand in `simCam` (localStorage `pf-sim-cam`, Standard 55°/Zoom 14,8 – steiler/näher schnitt Berge an). `startSim` schaltet immer auf Luftbild + 2× Überhöhung (+ 3D), `stopSim` stellt die Ansicht aus `simWas` wieder her. Weil `drawSim` jedes Frame `jumpTo` macht, würden MapLibres Rad-/Pinch-Handler abgebrochen: während der Simulation sind sie aus und `camGestures` setzt die Werte selbst (Rad, Pinch, zwei Finger hoch/runter, rechte Maustaste – deren Bewegungen am Dokument, die Karte fängt den Zeiger).
- **Ergebnisliste** der Übersicht: `listRows` mit Überschriften („Touren“, darunter „POIs“, alphabetisch); `filteredList` bleibt die Item-Liste ohne Überschriften (VR-Knopf).
- **Navigation auf Handy/Tablet:** Drawer höchstens `100vw - 52px` breit (Kartenstreifen schließt ihn), Schließen-Knopf `pf-drawer-close` (`lt-md`).
- **Seitenleiste:** Bibliothek und Garmin als Reiter (`home.py`, `LibraryPanel(below=…)` für Smart Folders/Gruppen unter den Reitern); `reveal` schaltet den Reiter zur Quelle der Auswahl.
- **Gesundheit (Garmin):** Werte pro Tag/Metrik in `garmin_wellness`, geholt am Ende des Syncs über `GarminClient.wellness(kind, start, end)` (roh) + `garmin_wellness.parse_*` (defensiv, unbekannte Formen = keine Werte). Neue Metriken: `Kind` in `KINDS`, Fake in `tests/test_garmin.py` (`FakeClient.wellness`), Widget in `pathifier_wellness.js`. Budget `CALLS_PER_SYNC` nie umgehen (Garmin drosselt sonst auch den Aktivitäten-Sync); keine Quellen mit einer Anfrage pro Tag (Tagesdurchschnittspuls deshalb entfernt: Tage ohne Daten liefern einen Fehler und blockierten die Geschichte); fehlende Geschichte über `pending` anzeigen, nicht verschweigen. HRV-Widget (`optional`) erscheint nur mit Werten – Uhren ohne HRV-Status liefern leere Antworten. Nur der Besitzer sieht die Werte; Statistik-Reiter „Gesundheit“ nur mit Garmin-Verbindung oder gespeicherten Werten (`garmin_wellness.available`). Gleitender Mittelwert: `movingAverage` (`pathifier_welldata.js`) über die ganze Reihe, dann `points` – ECharts-Option `smooth: true` markiert zugleich die Mittelwert-Reihen (Tooltip ohne „Ø“-Präfix).
- **Statistik-Menü (☰):** `StatsSidebar` (`app/ui/stats_sidebar.py`) im Drawer von `frame(nav=True)`; Garmin-Statuszeile über `garmin_panel.status_text` (gleicher Text wie in der Karten-Seitenleiste). Auswahl schließt den Drawer nur auf schmalen Bildschirmen (`runMethod(<drawer>, 'hide')`).
- **Wetter je Tour:** nur über `WeatherService`/`WeatherClient` (`app/integrations/weather*.py`, Tests per `httpx.MockTransport`, siehe `tests/test_weather.py`); Ort immer auf `GRID` gerundet nach außen, nie Spuren. Feld `wx` in `/api/overview` ([Kategorie, °C Ø/min/max, mm, cm Schnee, km/h Wind/Böen]); Filter `wx`/`tempMin`/`tempMax` in `matchesFilter` *und* im MapLibre-Filter (Feature-Properties `wx`, `temp` = −999 ohne Wetter) – wie beim Aufstieg fallen Touren ohne Wert heraus. Kategorien/Icons doppelt: `WEATHER` (`pathifier_data.js`) und `LABELS`/`ICONS` (`weather.py`).
- **Fotosuche (Immich-Smart-Search):** `GET /api/immich/search?q=&page=` → `ImmichClient.smart_search` (CLIP rankt *alles*, kein Schwellwert → Seiten zu `SEARCH_SIZE`, „Mehr“ im Fokus-Chip lädt die nächste, `photoNext`) → `search_tours` (Zeit wie die Foto-Ebene, Fotos *mit* Ort zusätzlich nur nahe der Tour-Bounding-Box `NEAR_DEG`; Fotos ohne Ort per `_position_at` zur Aufnahmezeit auf die Strecke gesetzt; jeder Treffer mit Ort kommt auf die Karte, auch ohne Tour; nur eigene Fotos, sichtbare Touren). `photoSearch` bricht die Live-Suche ab (Timer, Abort, Eingabe verlässt den Fokus) und öffnet das Filter-Sheet *nicht*. Schnell zuerst: `PHOTO_QUICK` Treffer (`size`), dann die volle Seite, Fotos ohne GPS ohne gecachte Tour-Zeiten als `pending` → `/api/immich/search/place` (FIT lesen im Pool, Cache `cache/timed`); `photoToken` verwirft veraltete Antworten. Umfang nach Foto-Modus: „Fotos“ = nur Fotos der Touren aus `filterScope()`, „Alle Fotos“ = Zeitraum, keiner an → „Alle Fotos“ einschalten (Klick auf Foto-Marker braucht sonst `photoMatch` in `photoAt`). Im Browser `photoSearch` → `focusOn(ids, label, photos)` (auch mit leerer `ids`, Einpassen über Touren + Fotos); `photoMatch` ersetzt in `updatePhotos` die Foto-Modi, `clearFocus` räumt ihn ab (und leert das Suchfeld). Nie Asset-UUIDs an den Browser.
- **Fotoorte korrigieren** (schreibt in Immich!): `app/integrations/immich_geofix.py` (Logik, `select` rein) + `app/ui/immich_geofix.py` (Konto-Karte, nur mit Immich-Verbindung). Nie ohne Probelauf und Bestätigung schreiben; jedes Foto nur, wenn Immich noch den gesehenen Ort hat (`_same`, `SAME_DEG`); jeder Schreibvorgang in `immich_geofix` protokolliert (Rückgängig). Kriterien eng halten: eigene Touren, Zeit ohne Rand, ≥ 2 Fotos *derselben Tour* auf exakt einem Ort über ≥ 2 min, nahe der Tour, Verschiebung ≥ 50 m, keine Fotos während zweier Touren. Tour-Zeiten über `track_points.load_points` (Cache `cache/timed`, gemeinsam mit der Fotosuche). Fake: `FakeImmich.readonly`/`updates`, `GET`/`PUT /api/assets/{id}`.
- **Zurück am Handy** (`BACK_JS` in `app/pwa.py`, nur `pointer: coarse`): ein Guard-Eintrag in der History (erst nach der ersten Berührung – Chrome überspringt sonst Einträge ohne Nutzeraktion); `popstate` schließt der Reihe nach den obersten Dialog (Klick auf den Backdrop – Quasars Esc-Handler gibt es auf Mobilgeräten nicht), den Drawer (`pf-drawer-close`), dann fragt es die Seite per abbrechbarem Window-Event `pf-back` (Karte: `back()`); sonst Toast „Zum Beenden erneut zurück“ und erst das zweite Zurück binnen 2 s verlässt die Seite. Neue schließbare Zustände einer Seite dort in `back()` ergänzen. Keine persistenten Dialoge ohne Backdrop-Schließen einführen, ohne `closeOne` anzupassen.
- **Entdeckte Kacheln:** rein im Browser (`pathifier_explore.js`: `lineTiles` mit Gitter-Traversierung – die Übersichtsgeometrie ist vereinfacht, Ecken allein reichen nicht –, `maxSquare`, `maxCluster`, `nextSquare` (fehlende Kacheln fürs nächstgrößere Quadrat), `gridLines` (Gitter des Ausschnitts, bei `moveend` über `updateExploreGrid`; Tests `tests/js/explore_test.mjs`). `applyExplore` aus `applyFilter` (folgt Filter/Fokus), Kacheln pro Tour in `exploreTiles` gecacht (beim `rebuild` geleert); Ebenen `explore-fill`/`-missing`/`-grid`/`-square`/`-lines` unter `tracks-casing`; Schalter `prefs.explore` wie die Heatmap. Heatmap und Kacheln ersetzen die normalen Tourlinien: Sichtbarkeit nur über `applyTrackLayers`.
