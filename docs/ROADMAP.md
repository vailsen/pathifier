# Pathifier – Roadmap

Jede Phase endet mit einem lauffähigen, deploybaren Stand.

## Phase 0 – Fundament
- [x] Repo, `uv`, `ruff`, `pytest`, Dockerfile, `compose.yaml`
- [x] Config aus Env, SQLite + Migrationsmechanismus
- [x] Lokale Auth, Admin-Bootstrap, User-Verwaltung (Admin)
- [x] Theme (hell, Akzentfarbe), responsives Layout-Grundgerüst (Desktop + Mobile)
- [x] Synthetischer Testdaten-Generator (1000 Tracks, 5000 Aktivitäten, POIs)

## Phase 1 – MVP: Library + Karte
- [x] Scanner + Watcher + Polling-Rescan, Syncthing-Ignores, Konfliktanzeige
- [x] Parser GPX/KML/KMZ/GeoJSON, Stats, Vereinfachung, Typ-Mapping (inkl. Locus-Icons)
- [x] `/api/overview` mit Brotli, ETag, Delta und IndexedDB-Cache
- [x] MapLibre-Übersichtskarte, clientseitige Anbieter-Tiles
- [x] Baum: Ordner-CRUD, Datei-/ZIP-Import, Verschieben, Löschen, GPX-Rückschreiben (Titel/Beschreibung)
- [x] Filter: Datums-Slider mit Histogramm, Titel, Länge, Dauer, Typ, live auf der Karte
- [x] Detaildialog: Titel, Screenshot-Galerie, Detailkarte, verknüpfte Diagramme, Stats
- [x] **Performance-Abnahme mit dem vollen Mengengerüst** (Ergebnisse in ARCHITECTURE.md §6a; Kaltstart knapp über Ziel)
- [x] Drag & Drop im Baum: Ablegen = verschieben, Strg/⌥ + Ablegen = kopieren, in/aus fremden Bibliotheken immer kopieren (Touch: Dialog „Kopieren“/„Verschieben“)
- [x] Kopieren von Dateien/Ordnern, auch aus Freigaben (Leserecht genügt); Notizen, Typ und Stile kommen mit, Freigaben nicht
- [x] Sortierung im Baum pro User: Dateien nach Name/Datum/Länge/Anstieg, Ordner nach Name/Erstelldatum

## Phase 2 – Organisation
- [x] Stil-Kaskade: Icons, Farben, Muster mit Vererbung + Overrides
- [x] Ausblenden (vererbt), Augen-Toggle
- [x] Notizen (Markdown)
- [x] Smart Folders
- [x] Freigaben (r/rw) für Dateien und Ordner an Benutzer oder Gruppen, Abschnitt „Geteilt“ für alle Beteiligten gleich
- [x] Export: Datei, Ordner als ZIP
- [x] Typ pro Element überschreibbar (Detaildialog)

## Phase 3 – Garmin
- [x] Login-Flow inkl. MFA, verschlüsselte Token-Ablage (⚠ gegen echtes Garmin noch ungetestet – nur mit Fake-Backend geprüft)
- [x] Erstsync + inkrementeller Sync als Hintergrundjob
- [x] FIT-Parsing (Streams: Puls, Leistung, Kadenz …), FIT auch in der Library
- [x] Virtueller Baum: Zeit / Typ / Serien
- [x] Import von Garmins Datenexport („Export Your Data“) in den Garmin-Speicher, abgestimmt mit dem Sync (⚠ nur mit nachgebautem Export getestet)
- [x] Dedup GPX↔FIT (die Library-Kopie gewinnt, der Garmin-Zwilling bleibt im Garmin-Baum markiert), „In Library übernehmen“ (als GPX)
- [x] Serien-Erkennung (auch Hin-/Rückweg), Serien gesammelt ausblendbar
- [x] „An Garmin-Strecken senden“: vorerst als **FIT-Course-Export** (Download für Gerät/Garmin Connect). Der direkte Upload über die inoffizielle API bleibt ungeprüft.

## Phase 4 – Immich
- [x] Token pro User, Verbindungstest (Konto → Immich; Schlüssel verschlüsselt, Foto-Index lokal)
- [x] Galerie im Detaildialog (Thumbnail-Proxy, Viewer mit Vorschaugröße, Original auf Klick, Marker auf der Detailkarte)
- [x] Optionaler Foto-Layer auf der Karte (geclustert, folgt den Kartenfiltern)
- ⚠️ Nur gegen einen Fake-Server getestet (`tests/immich_fake.py`); gegen ein echtes Immich noch zu prüfen

## Phase 5 – Karten erweitert
- [x] 3D-Terrain mit Überhöhungs-Slider (1–3×), Hillshading (Relief), auch in der Detailkarte
- [x] Lokale PMTiles (Basemap + DEM), Quelle pro User wählbar (Konto → Karte)
- [x] Heatmap-Modus (folgt den Kartenfiltern)
- ⚠️ Lokale Karte nur mit synthetischen Extrakten getestet (`tests/tiles_fake.py`); echte Protomaps-Extrakte und Offline-Schriften noch zu prüfen

## Phase 6 – Dashboard
- [x] Jahres-/Monatsstatistik nach Typ, Kalender-Heatmap, Rekorde (Seite `/stats`)
- [x] Gleiche Filterlogik wie die Karte (gemeinsames `matchesFilter`, Kartenfilter und Smart Folders übernehmbar)

## Phase 7 – Härtung
- [x] OIDC- bzw. Header-Auth-Provider (Authelia): `PATHIFIER_AUTH_MODE=header|oidc`, Konten automatisch anlegen/verknüpfen, Admin per Gruppe
- [x] Backup-Doku (`docs/BACKUP.md`) plus automatische konsistente Sicherung von `index.sqlite`
- [x] Fehler- und Job-Übersicht für den Admin (`/admin/system`)
- ⚠️ SSO nur gegen einen Fake-OIDC-Anbieter und per Header-Probe getestet, noch nicht gegen ein echtes Authelia

## Nachtrag – Suche
- [x] Suchfeld auf der Karte: eigene Touren + Orte (Photon Standard, Nominatim als Ausweich, pro User wählbar)
- ⚠️ Nur gegen nachgebaute Photon-/Nominatim-Antworten getestet; die öffentlichen Dienste sind aus der Entwicklungsumgebung nicht erreichbar

## Nachtrag – Auswertung und Karten
- [x] Geplante Routen vs. aufgezeichnete Touren (Erkennung beim Import, korrigierbar; hohl gezeichnet, eigener Filter, nicht in der Statistik)
- [x] Duplikate in der eigenen Bibliothek rot markiert (Baum, Detaildialog)
- [x] Gruppen ähnlicher Touren aus Bibliothek und Garmin, Gruppendialog mit sortierbarer Tabelle, Ein-/Ausblenden, „Nur diese“
- [x] Abschnitte A → B: Auswertung pro Tour aus den vollen Dateien, als Favorit speicherbar (bibliotheksweit)
- [x] Satellit/Luftbild als Hintergrund, Relief und Höhenlinien über jedem Hintergrund (alle Karten)
- ⚠️ Online-Luftbilder (Esri) aus der Entwicklungsumgebung nicht erreichbar; geprüft mit lokalem Test-Luftbild

## Phase 8 – Routenplaner
Plan: `docs/ROUTING.md`
- [x] R0 – Fundament und Admin: Env-Admin, BRouter-Container, Regionen, Freischalten, Spikes
- [x] R1 – Manueller Planer: Punkte setzen/einfügen/ziehen, alle Profile, Höhenprofil, Speichern, Export, Handy
- [x] R2 – Persönliche Auswertung: Raster bekannter Strecken, Kacheln, Dauer aus eigenem Tempo
- [x] R3 – Rundtour-Generator: Länge, Höhenmeter, Richtung, Alternativen
- [x] R4 – Steuerung: Neu ↔ Bekannt, Kachel-Modi
- [ ] R5 – Feintuning (gemerkte Profilwahl erledigt; Garmin-Spike offen); Garmin-Strecken-Upload nur, wenn ein kurzer Spike zeigt, dass es geht (sonst GPX/FIT-Export)

## Name
Entschieden: **Pathifier** (*path* = Weg und Dateipfad). Stand der Prüfung:
- PyPI frei, keine GitHub-Repos mit diesem Namen im Karten-/Tracking-Umfeld
- Namensvetter: ein Bioinformatik-Algorithmus (Bioconductor-Paket, PNAS 2013) – andere Domäne, aber er dominiert vorerst die Websuche
- ⚠️ Noch manuell zu klären: GitHub-Org `pathifier`, Docker Hub, Domain (.app/.dev)
- Verworfen: MapMate, TrackMate, Trailfold, Treklog, Cairnkeep, Trailvault (alle belegt); Outdoorbook, PersoMap, Bildstock (frei, aber irreführend oder zu generisch)

## Offene Fragen
- Garmin-Aktivitäten mit Gruppen teilbar oder grundsätzlich privat (Teilen nur über „In Library übernehmen“)?
- Akzentfarbe: Waldgrün oder Signal-Orange? (vorläufig Waldgrün `#2F6B4F`, eine Konstante in `app/ui/theme.py`)
- ~~Icon-Set~~ Entschieden: **Garmin-Wegpunktsymbole** (`<sym>`-Namen als Schlüssel, Darstellung mit freien Material-Glyphen; Mapping in `app/ingest/symbols.py`)
- Welche Region für lokale PMTiles (DACH / Europa)?
- Basemap-Anbieter-Default: OpenFreeMap (ohne Key) oder MapTiler (Outdoor-Style, Key nötig)?
