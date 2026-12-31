<div align="center">

# Pathifier

**All your tracks, one map.**

Alle deine Garmin-Aktivitäten, GPX-Tracks und Fotos gleichzeitig auf einer Karte –<br>
mit Filtern für echte Daten-Junkies, Gesundheits-Dashboard und Routenplaner. Selbst gehostet.

[Filter](#filter-bis-zum-sonnenaufgang) · [Dashboard](#das-dashboard) · [Gruppen & Abschnitte](#gruppen-abschnitte-rennen) · [Karte](#heatmap-kacheln-umkreis) · [3D, Replay & VR](#3d-replay-und-vr) · [Fotos](#deine-immich-fotos-auf-der-karte) · [Routenplaner](#der-routenplaner) · [Installation](#installation)

[English](README.md) · Deutsch

</div>

![Karte mit rund 1000 Touren in den Alpen, links Seitenleiste und Filter](docs/screenshots/map.webp)

## Warum es Pathifier gibt

Garmin Connect, Strava und Co. zeigen dir deine Aktivitäten vor allem einzeln: eine antippen, eine Karte ansehen, zurück, die nächste. Die eigentlich spannenden Fragen beantwortet das nicht:

- Wo war ich eigentlich schon überall – und wo noch nie?
- Welche Wanderungen über 1000 hm bin ich im Herbst bei Sonne gegangen?
- Was bin ich mit dem alten Rad gefahren, und was mit dem neuen?
- Werde ich auf meiner Hausrunde schneller, oder fühlt es sich nur so an?

Pathifier legt **alles gleichzeitig auf eine Karte** und lässt dich darin filtern, gruppieren und vergleichen: nach Jahr, nach frei gewähltem Zeitraum und nach fast allem, was deine Uhr aufzeichnet. Tausende Touren, ohne Nachladen, denn gefiltert wird direkt im Browser. Die Daten liegen auf deinem eigenen Server.

## Filter bis zum Sonnenaufgang

![Filterleiste mit Länge, Aufstieg, Tageszeit, Wetter; die Karte zeigt 172 von 1001 Touren](docs/screenshots/filters.webp)

Alle Filter lassen sich kombinieren, die Karte reagiert sofort:

| Filter | Was geht |
|---|---|
| **Zeitraum** | Regler mit Histogramm, vom einzelnen Monat bis zu allen Jahren |
| **Typ** | Rad, Mountainbike, Wandern, Laufen, Traillauf, Spazieren, Ski, Wasser … |
| **Länge & Dauer** | Kilometer und Stunden, von–bis |
| **Aufstieg & Tempo** | Höhenmeter und Durchschnitt in Bewegung |
| **Tageszeit** | nach Uhrzeit oder nach **Sonnenstand**: Sonnenaufgang, tagsüber, Sonnenuntergang, nachts – berechnet für Ort und Datum jeder Tour |
| **Wetter** | Sonne, Wolken, Nebel, Regen, Schnee, Gewitter und Temperatur *während der Tour* |
| **Ausrüstung** | jedes Rad und jeder Schuh aus Garmin Connect, auch ausgemusterte |
| **Quelle** | Bibliothek, Garmin, geplante Routen |

Eine gute Kombination speicherst du als **Smart Folder** („Winterläufe unter 0 °C“). Er füllt sich mit neuen Touren von selbst, und auch die Statistik versteht ihn.

## Das Dashboard

![Statistik mit Summen und Kilometern pro Monat nach Typ](docs/screenshots/dashboard.webp)

Kilometer, Höhenmeter, Stunden und Trainingsbelastung nach Monat oder Jahr, dazu Rekorde, Serien und ein Kalender. Klick auf einen Balken, und du siehst die Touren dahinter. Die Filter wirken auch hier.

**Fitness auf deinen Hausrunden** rechnet aus, wie viele Meter du pro Herzschlag schaffst, und zwar immer auf derselben Strecke. So siehst du über Jahre, ob du fitter wirst, ganz ohne Labortest.

![Intensitätsverteilung, Fitness auf der Hausrunde mit Trendlinie und Kalender](docs/screenshots/analysis.webp)

**Deine Gesundheitswerte aus Garmin** stehen gleich daneben: Ruhepuls, HRV, Schlaf, VO2max, Gewicht und Körperzusammensetzung, Blutdruck und Schritte, über 30 Tage oder die ganze Geschichte. *Erholung nach Training* zeigt, wie dein Körper auf harte Tage reagiert.

![Gesundheits-Dashboard mit Ruhepuls, HRV, Gewicht und VO2max über ein Jahr](docs/screenshots/health.webp)

## Gruppen, Abschnitte, Rennen

Fährst du dieselbe Strecke mindestens dreimal, erkennt Pathifier das und macht daraus eine **Gruppe**: Arbeitsweg, Hausrunde, Lieblingstrail.

Tippe auf der Karte Anfang und Ende eines Anstiegs an, und du hast einen eigenen **Abschnitt**, mit Bestzeit, Rückstand, Tempo und Puls für jede einzelne Tour. Als Favorit gespeichert, durchsucht er alle deine Touren.

![Selbst gewählter Abschnitt A nach B mit Höhenprofil und Zeiten über die Jahre](docs/screenshots/segment.webp)

Oder du trittst im **Rennen** gegen dich selbst an: Touren ankreuzen, und alle starten gleichzeitig.

![Rennen zwischen fünf Läufen derselben Strecke mit Rangliste](docs/screenshots/race.webp)

## Heatmap, Kacheln, Umkreis

| Heatmap | Entdeckte Kacheln |
|---|---|
| ![Heatmap rund um Innsbruck](docs/screenshots/heatmap.webp) | ![Entdeckte Kacheln mit größtem Quadrat](docs/screenshots/tiles.webp) |
| Wo du am häufigsten unterwegs bist, für jeden Filter. | Welche Gebiete du schon kennst, dein größtes Quadrat und die Kacheln, die zum nächsten fehlen. |

**Umkreis:** Zieh einen Kreis auf, und Pathifier zeigt dir, wie oft, wann und womit du dort durchgekommen bist.

![Kreis mit 1 km Durchmesser: 814 Touren an 699 Tagen, aufgeteilt nach Typ](docs/screenshots/radius.webp)

## 3D, Replay und VR

![Satellitenkarte in 3D mit allen Touren im Gelände](docs/screenshots/map-3d.webp)

**Replay:** Die Kamera fliegt deine Tour ab, mit Höhe, Steigung, Tempo und Puls. Ein Klick macht daraus ein Video, und das entsteht komplett im Browser.

![Replay einer Wanderung über Luftbild mit Live-Werten und Höhenprofil](docs/screenshots/replay.webp)

**VR und Mixed Reality:** Deine Touren als Geländemodell. Du drehst es am Bildschirm, stellst es per Handy auf den Küchentisch oder fliegst mit der Meta Quest hindurch.

![3D-Geländemodell mit Touren im Stubaital](docs/screenshots/3d-vr.webp)

## Deine Immich-Fotos auf der Karte

![Karte rund um Innsbruck mit Fotos entlang der Touren](docs/screenshots/immich-photos.webp)

Verbinde dein [Immich](https://immich.app), und deine Fotos erscheinen dort, wo du sie gemacht hast, und in den Details der passenden Tour. Fotos ohne GPS setzt Pathifier anhand der Aufnahmezeit auf die Strecke. Such nach „Gipfelkreuz“ oder „Schnee“, und du siehst die Bilder samt den Touren, auf denen sie entstanden sind.

![Tourdetails mit Fotos, Karte, Höhenprofil, Wetter, Ausrüstung und Pulszonen](docs/screenshots/tour-details.webp)

## Der Routenplaner

Du bist irgendwo, wo du noch nie warst, und willst eine schöne Runde? Sag, was du möchtest:

- **Länge und Höhenmeter**, zum Beispiel 20 km mit 800 hm
- **Wandern, Bergwandern, Laufen, Trailrunning, Rad, Rennrad, Gravel oder MTB**
- **Himmelsrichtung** oder Punkte, an denen du vorbeikommen willst
- **Neu oder bekannt:** nur Wege, die du noch nie gegangen bist, oder lieber vertraute
- **Einkehr:** Hütten, Gasthäuser, Biergärten und Cafés, auf Wunsch passend zu den Öffnungszeiten
- **Neue Kacheln** einsammeln

Pathifier schlägt dir mehrere Rundtouren vor:

![Vier Vorschläge für 20 km und 800 hm rund um Lenggries](docs/screenshots/planner-suggestions.webp)

Übernimm eine und zieh sie dir zurecht. Höhenprofil, Belag und steilste Stelle siehst du sofort, dazu die Dauer nach **deinem** Tempo und wie viel davon für dich neu ist. Danach exportierst du sie als GPX oder als FIT-Strecke für die Uhr.

![Übernommene Route mit Einkehr, Höhenprofil, Belag und 100 Prozent neuen Wegen](docs/screenshots/planner-route.webp)

## Und außerdem

- **Bibliothek** für GPX, KML, KMZ und GeoJSON mit Ordnern, Farben, Notizen und Drag & Drop, auf Wunsch per Syncthing befüllt
- **Garmin-Sync** im Hintergrund oder Import des kompletten Garmin-Exports, ganz ohne Verbindung
- **Mehrere Benutzer**, Freigaben für Personen und Gruppen, Anmeldung lokal, per OpenID Connect oder über Authelia
- **Satellit, Relief, Höhenlinien**, Wander- und Radwege als Ebenen, Karten auf Wunsch vom eigenen Server
- **Hell und dunkel**, auf **Deutsch und Englisch**
- **Fürs Handy gemacht** und als App installierbar (PWA)

![Karte, Filter, Routenplaner und Statistik auf dem Handy](docs/screenshots/phone.webp)

## Installation

Du brauchst Docker mit Compose, auf einem PC, einem NAS oder einem kleinen Server. Die Images laufen auf Intel/AMD und ARM (z. B. Raspberry Pi mit 64-Bit-System).

**1. Ordner mit zwei Dateien anlegen**

```bash
mkdir -p pathifier/data && cd pathifier
curl -fO https://raw.githubusercontent.com/vailsen/pathifier/main/compose.yaml
curl -fo .env https://raw.githubusercontent.com/vailsen/pathifier/main/.env.example
```

**2. `.env` ausfüllen**

```bash
PATHIFIER_SECRET_KEY=        # Ausgabe einfügen von: openssl rand -base64 48
PATHIFIER_ADMIN_USER=admin
PATHIFIER_ADMIN_PASSWORD=    # mindestens 10 Zeichen, ohne $ und #
```

Heb den Schlüssel auf: Er verschlüsselt die gespeicherten Zugänge zu Garmin und Immich.

**3. Starten**

```bash
docker compose up -d
```

Öffne `http://localhost:8080` (oder die Adresse deines Servers mit Port 8080) und melde dich an.

**4. Touren hineinholen**, auf einem Weg oder auf allen:

- **Garmin:** *Konto → Garmin Connect*. Der erste Sync lädt etwa eine Aktivität pro Sekunde.
- **Dateien:** GPX, KML, GeoJSON oder ein ganzes ZIP mit ⤒ in der Seitenleiste hochladen.
- **Garmin-Export:** das ZIP importieren, das Garmin dir schickt, siehe [Handbuch](docs/HANDBUCH.md#garmin).

**Fotos:** Verbinde deinen Server unter *Konto → Immich*.

### Routenplaner (optional)

Er läuft als zweiter Container und braucht etwa 1 GB RAM zusätzlich:

```bash
docker compose --profile routing up -d
```

Öffne danach **Routenplaner** im Benutzermenü, trag `http://brouter:17777` ein, lade die Regionen, die du brauchst, und schalte den Planer frei.

### Gut zu wissen für den Betrieb

- **Startet nicht?** `docker compose logs pathifier` nennt den Grund. Unter Linux muss `data` der UID 1000 gehören: `sudo chown 1000:1000 data`.
- **Aktualisieren:** `docker compose pull && docker compose up -d`. Mit Routenplaner beide Male `docker compose --profile routing` schreiben.
- **Selbst bauen:** Repository klonen und mit `docker compose up -d --build` starten (braucht Buildx).
- **Aus dem Internet oder als App am Handy:** hinter einen Reverse Proxy mit HTTPS und WebSocket-Unterstützung stellen. „Mein Standort“ und die App-Installation gehen nur mit HTTPS.

Alle Einstellungen, Single Sign-on und Backups erklärt das [Handbuch](docs/HANDBUCH.md).

## Deine Daten

Touren, Gesundheitswerte und Foto-Index liegen auf deinem Server. Vom Garmin-Login werden nur die Zugangstokens gespeichert, verschlüsselt. Einige Funktionen fragen fremde Dienste:

| Dienst | Wofür | Was geht hinaus |
|---|---|---|
| Garmin Connect | Sync | nur wenn du dein Konto verbindest |
| OpenFreeMap, Esri, AWS Terrain, Waymarked Trails | Karten, Luftbild, Gelände | der angezeigte Kartenausschnitt, direkt vom Browser |
| Open-Meteo | Wetter zur Tour | auf etwa 5 km gerundeter Ort und Datum |
| Photon / Nominatim | Ortssuche | dein Suchtext und die ungefähre Kartenposition |
| Overpass | Einkehr im Planer | der Suchbereich |
| brouter.de | Kartendaten für den Planer | welche Regionen du lädst |

Wetter, Ortssuche und Einkehr lassen sich abschalten, Karten und Gelände auch lokal ausliefern.

## Gut zu wissen

- Die Garmin-Anbindung nutzt eine **inoffizielle Schnittstelle** und kann ausfallen, wenn Garmin etwas ändert. Der Rest läuft dann weiter.
- Pathifier plant und wertet aus, navigiert aber nicht.

## Technik

Python und [NiceGUI](https://nicegui.io), [MapLibre GL JS](https://maplibre.org), three.js, ECharts, SQLite. Routing mit [BRouter](https://github.com/abrensch/brouter). Kartendaten © [OpenStreetMap](https://www.openstreetmap.org/copyright)-Mitwirkende.

Mitentwickeln: [Handbuch → Entwicklung](docs/HANDBUCH.md#entwicklung), [Architektur](docs/ARCHITECTURE.md), [Roadmap](docs/ROADMAP.md).

## Lizenz

[MIT](LICENSE). Die mitgelieferten Bibliotheken behalten ihre eigenen Lizenzen, siehe [`app/static/vendor/VERSIONS`](app/static/vendor/VERSIONS).

---

<sub>Die Screenshots zeigen die englische Oberfläche mit erfundenen Demo-Daten. [Bildnachweise](docs/screenshots/CREDITS.md). Pathifier ist ein unabhängiges Projekt und steht in keiner Verbindung zu Garmin, Strava, Immich oder Meta.</sub>
