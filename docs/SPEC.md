# Pathifier – Funktionsspezifikation

## 1. Ziel & Rahmen

- Selbstgehosteter Webdienst: GPX-Tracks, Garmin-FIT-Aktivitäten und POIs in **einer** Karte.
- **Mengengerüst:** 1000 Tracks + 5000 FIT-Aktivitäten + POIs gleichzeitig flüssig auf der Karte.
- Mehrbenutzerfähig, ein Admin-Account.
- Bedienbar im Desktop-Browser **und** auf dem Smartphone.
- Garmin- und Immich-Anbindung sind **optional** und pro User konfigurierbar.

## 2. Datenquellen

### 2.1 Library (Ordner/Dateien, Obsidian-Prinzip)
- Pro User ein frei strukturierbarer Ordnerbaum mit GPX, KML/KMZ und GeoJSON.
- Befüllung auf drei Wegen:
  - Export aus **Locus Map 3** und manuelles Einfügen
  - **Syncthing** o. ä. als laufender Sync
  - **WebUI**: Ordner anlegen, Dateien importieren, **ZIP mit Ordnerstruktur** importieren, umbenennen, verschieben (auch per Drag & Drop), kopieren (auch aus Freigaben in die eigene Bibliothek), löschen, bearbeiten
- Baum sortierbar (pro User gespeichert): Dateien nach Name, Datum, Länge oder Anstieg, Ordner nach Name oder Erstelldatum
- Externe Änderungen erkennt die App automatisch (Watcher + Polling-Rescan).
- Syncthing-Konfliktdateien werden nicht importiert, sondern angezeigt.
- **Datei ≠ Item:** Eine Datei kann mehrere Tracks und POIs enthalten. Im Baum ist sie aufklappbar.
- Locus-Icons werden beim Import auf das Pathifier-Icon-Set gemappt.
- Titel und Beschreibung werden bei Änderung in der WebUI in die GPX **zurückgeschrieben**, damit sie nach dem Sync auch in Locus stimmen. Stile und Notizen bleiben in der DB.
- **Export:** Einzeldatei, Ordner als ZIP (mit Struktur), optional „An Garmin-Strecken senden“ (Machbarkeit offen).

### 2.2 Garmin
- Logisch und physisch getrennt von der Library, nur der Sync verwaltet diese Daten.
- Login in der UI inkl. MFA. Es werden nur die Tokens gespeichert.
- Erstsync (Historie) und inkrementeller Sync (neue Aktivitäten) im Hintergrund.
- In der UI als **virtueller, read-only Bereich** mit umschaltbarer Gruppierung:
  - **Zeit:** Jahr → Monat (Default)
  - **Typ:** Typ → Jahr
  - **Serien/Gruppen:** automatisch erkannte, wiederkehrende Strecken (Pendeln, Hausrunde) aus Bibliothek und Garmin, gesammelt ausblendbar; Gruppendialog mit sortierbarer Tabelle, „Nur diese zeigen“ und Abschnitts-Auswertung (A → B, als Favorit speicherbar)
  - **Geplant vs. aufgezeichnet:** geplante Routen (ohne echte Zeiten) sind sichtbar unterschieden und zählen nicht in der Statistik
  - **Duplikate** in der eigenen Bibliothek werden markiert
- „In Library übernehmen“ kopiert eine Aktivität als Datei in einen Library-Ordner. Dort gelten dann Ordnerstile und Freigaben.
- **Deduplizierung:** Liegt dieselbe Tour als GPX in der Library und als FIT bei Garmin (Startzeit ± Toleranz, Dauer, Startpunkt), gewinnt die Library-Kopie: Sie trägt Titel, Ordner, Notizen und Freigaben des Users und wird auf der Karte und in der Statistik gezeigt und gezählt. Die Garmin-Aktivität bleibt im Garmin-Baum (markiert „in der Bibliothek“), beide sind im Detaildialog miteinander verlinkt. Grund: Die meisten Library-Touren stammen ohnehin aus Garmin; was der User in die Library legt, hat er bewusst einsortiert.

### 2.3 Immich
- Pro User eigener API-Token.
- Zuordnung der Bilder zu einer Tour über den Zeitraum (Start bis Ende).
- Bilderstandorte als **optional zuschaltbarer** Kartenlayer.

## 3. Karte (Hauptansicht)

- MapLibre GL (WebGL), alle Items aller sichtbaren Quellen gleichzeitig.
- **Kartenquellen, pro User wählbar:**
  - **Client-seitig on demand** von Drittanbietern (Default), z. B. OpenFreeMap, MapTiler. Das verursacht keinen Server-Traffic.
  - **Lokal vom Server:** vorab abgelegte PMTiles-Extrakte (OSM-basiert, z. B. DACH/Europa). Das erzeugt höheren Server→Client-Traffic.
- **3D-Modus:** Gelände mit einstellbarer Überhöhung (Slider 1×–3×), Tracks werden aufs Terrain gelegt, Hillshading optional. DEM kommt von einem Anbieter (z. B. AWS Terrain Tiles) oder lokal als PMTiles.
- **Heatmap-Modus** über alle (gefilterten) Aktivitäten.
- **Umkreis:** ein Kreis auf der Karte (Rechtsklick/langes Drücken, Werkzeugknopf oder Suche), Mitte und Rand ziehbar, Durchmesser per Regler von 20 m (eine Straße – „wie oft bin ich hier gependelt?“) bis 50 km. Nur Touren, die durch den Kreis führen, bleiben sichtbar (die Filter gelten weiter); dazu Anzahl je Typ, Tage, erste und letzte Tour.
- **Live-Filter** direkt auf der Karte (und synchron in der Liste):
  - Datumsbereich als **Range-Slider mit Histogramm** (Aktivitäten pro Monat)
  - Titel (Textsuche), Länge, Dauer, Typ (z. B. Rad, Wandern)
  - Kombinierbar, Wirkung sofort ohne Nachladen
- **Stile:** Icon, Trackfarbe und Linienmuster je Ordner, **vererbt** auf alle Unterordner, Dateien und Items. Auf jeder Ebene überschreibbar.
- **Ausblenden** einzelner Items, Dateien oder ganzer Ordner (vererbt). Ausgeblendetes bleibt im Baum sichtbar (ausgegraut, Augen-Toggle).

## 4. Baum / Navigation

- Sektionen: **Library** (Ordnerbaum), **Garmin** (virtuell gruppiert), **Smart Folders**.
- **Smart Folders:** gespeicherte Filterkombinationen als Baumknoten (z. B. „Alpentouren > 1000 hm“). Sie sind quellenübergreifend und aktualisieren sich live.
- Effiziente, intuitive Bedienung: Kontextmenü, Drag & Drop (Desktop), Mehrfachauswahl.
- Klick auf ein Item zentriert die Karte, Doppelklick bzw. „Details“ öffnet den Dialog.

## 5. Detaildialog (einzelnes Item)

Aufbau von oben nach unten:
1. **Titel** (editierbar)
2. **Bildergalerie:**
   - Erstes Bild ist ein Screenshot des Tracks auf der Karte (clientseitig beim ersten Öffnen erzeugt, serverseitig gecacht, auch als Listen-Thumbnail genutzt)
   - Danach folgen Immich-Bilder des Tourzeitraums (nur Thumbnails, Original erst bei Klick), falls Immich konfiguriert ist
3. **Interaktive Karte** in voller Auflösung, 2D/3D
4. **Verknüpfte Diagramme:** Höhenprofil, Puls, Geschwindigkeit, Kadenz, Leistung (je nach verfügbaren Daten). Hover im Diagramm zeigt einen Marker auf der Karte, eine Bereichsauswahl hebt das Segment hervor.
5. **Stats & Metriken:** Distanz, Dauer (gesamt/in Bewegung), Höhenmeter ↑/↓, min/max Höhe, Ø/max Puls, Ø Geschwindigkeit, Kalorien usw.
6. **Notizen** (Markdown)

Auf Mobile: Vollbild-Dialog, die Abschnitte liegen gestapelt untereinander.

## 6. Dashboard / Statistik

- km, hm und Anzahl pro Jahr/Monat, aufgeschlüsselt nach Typ
- Kalender-Heatmap (GitHub-Stil)
- Rekorde (längste Tour, meiste hm …)
- Filterbar wie die Karte (dieselbe Filterlogik)

## 7. Benutzer & Rechte

- **Lokales User-Management** (zunächst zusätzlich zu Authelia, „doppelt gemoppelt“). Später ist OIDC bzw. Forward-Auth-Header als zweiter Provider vorgesehen.
- Ein Admin, beim ersten Start über Env-Variablen angelegt.
- **Jeder User hat einen eigenen, privaten Datenbereich** (Ordner/Dateien). Es gibt keinen gemeinsamen Bereich.
- **Freigaben durch den Besitzer:** einzelne Dateien oder Ordner (vererbt auf alles darin) an **Benutzer oder Gruppen**, jeweils Lesen oder Schreiben. Mit Schreibrecht dürfen andere bearbeiten, hinzufügen und löschen. In den Ordner verknüpfte Garmin-Aktivitäten werden mit freigegeben, immer nur lesend. Einzelne Garmin-Aktivitäten (auch mehrere markierte) lassen sich im Garmin-Bereich direkt freigeben – ebenfalls nur lesend; der übrige Garmin-Bereich bleibt privat. Im Freigabe-Dialog gibt die Auswahl einer Person/Gruppe sofort frei.
- **Abschnitt „Geteilt“:** Geteilte Objekte erscheinen dort bei *allen* Beteiligten gleich („Name · Besitzer“) – auch beim Besitzer selbst, zusätzlich zu seinem eigenen Baum (dort mit Freigabe-Symbol).
- **Gruppen** verwaltet der Admin.
- Pro User: Garmin-Verbindung, Immich-Token, Kartenquelle, Anzeigeeinstellungen.

## 7a. Routenplaner (optional, vom Admin freigeschaltet)

Details und Umsetzungsplan: `docs/ROUTING.md`.

- Eigener Planungs-Workflow (`/plan`): Start, Ziel, Zwischenpunkte; Zwischenpunkt per Klick auf die Route einfügen und ziehen (Neuberechnung nach dem Loslassen); Undo/Redo; am Handy gleichwertig.
- Profile: Wandern, Bergwandern, Laufen, Trailrunning, Rad, Rennrad, Gravel, MTB (BRouter auf dem Server, offizielle Radrouten und Belag berücksichtigt).
- Rundtour-Generator mit Vorgabe von Länge, Höhenmetern und Richtung bzw. Richtungspunkten; Neu ↔ Bekannt; fehlende Kacheln einsammeln.
- Persönliche Auswertung: % neu, neue Kacheln, Dauer aus dem eigenen Tempo, Belag, Höhenprofil.
- Gespeicherte Routen getrennt von der Bibliothek, jederzeit bearbeitbar; Export GPX, FIT-Course, Garmin-Strecke.
- Keine Navigation.

## 8. Nicht-funktionale Anforderungen

- Erste Kartenanzeige mit dem vollen Mengengerüst bei 10 Mbit Server-Upload: Ziel < 5 s, danach aus dem Browser-Cache.
- Filteränderung auf der Karte: Ziel < 100 ms.
- Import von 5000 FITs läuft im Hintergrund mit Fortschrittsanzeige, die UI bleibt benutzbar.
- Deployment als ein Docker-Image, per Compose im LXC, hinter Nginx Proxy Manager + Authelia.
- Hell, freundlich, modern, responsive (siehe CLAUDE.md → Design).

## 9. Backlog (Ideen, nicht bestätigt)

- Fotos ohne GPS über den Track verorten und die Koordinaten in Immich zurückschreiben
- Wetter zur Tour (historische Open-Meteo-API)
- Öffentlicher Share-Link pro Tour (Token-URL + Authelia-Bypass-Regel)
