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
| `PATHIFIER_TIMEZONE` | `TZ`, sonst `Europe/Berlin` | Zeitzone für Datum/Uhrzeit, die der Server anzeigt (Baum, Details, Titel, Sync-Zeitpunkt). Karte und Diagramme nutzen die Zeitzone des Browsers. |
| `PATHIFIER_HOST` / `PATHIFIER_PORT` | `0.0.0.0` / `8080` | Bind-Adresse |
| `NICEGUI_STORAGE_PATH` | `.nicegui` (Container: `/data/.nicegui`) | Session-Speicher von NiceGUI |
| `PATHIFIER_MAP_STYLE_URL` | OpenFreeMap „liberty“ | MapLibre-Style der Basiskarte (lädt der Browser direkt beim Anbieter) |
| `PATHIFIER_MAP_STYLE_DARK_URL` | OpenFreeMap „dark“ (nur mit dem Standard-Style) | Basiskarte im dunklen Modus; ohne Wert bleibt die Karte dort hell |
| `PATHIFIER_WATCH` | `true` | Dateisystem-Watcher (inotify). Auf NFS wirkungslos, dort greift der Rescan. |
| `PATHIFIER_RESCAN_INTERVAL` | `300` | Sekunden zwischen Polling-Rescans (`0` = aus) |
| `PATHIFIER_WORKERS` | `min(4, CPUs)` | Prozesse fürs Parsen |
| `PATHIFIER_MAX_UPLOAD_MB` | `200` | Maximale Größe pro hochgeladener Datei/ZIP |
| `PATHIFIER_GARMIN_SYNC_INTERVAL` | `21600` | Sekunden zwischen automatischen Garmin-Syncs (`0` = nur manuell) |
| `PATHIFIER_GARMIN_IMPORT_MAX_MB` | `8192` | Größte Datei beim Hochladen eines Garmin-Exports |
| `PATHIFIER_GARMIN_DOWNLOAD_DELAY_MS` | `1000` | Pause zwischen zwei Aktivitäts-Downloads (schont Garmins Rate-Limit) |
| `PATHIFIER_IMMICH_URL` | – | Vorschlag für die Immich-Adresse im Konto (jeder User kann eine eigene angeben) |
| `PATHIFIER_IMMICH_PUBLIC_URL` | – | Adresse, die „In Immich öffnen“ im Browser nutzt (z. B. öffentlich hinter dem Reverse-Proxy), während der Server Immich weiter über die Adresse im Konto erreicht (z. B. schnell im LAN). Im Konto unter *Immich → Link-Adresse* pro User überschreibbar. Nach Änderungen an `.env`: `docker compose up -d` (ein `restart` liest die `.env` nicht neu) |
| `PATHIFIER_IMMICH_SYNC_INTERVAL` | `900` | Sekunden zwischen Abgleichen des Foto-Index (`0` = nur manuell) |
| `PATHIFIER_DEM_URL` | AWS Terrain Tiles | Höhenmodell-Kacheln für 3D und Relief (`{z}/{x}/{y}`, lädt der Browser direkt); leer = nur lokal |
| `PATHIFIER_DEM_ENCODING` | `terrarium` | Kodierung dieser Kacheln (`terrarium` oder `mapbox`) |
| `PATHIFIER_DEM_MAXZOOM` | `15` | Höchste Zoomstufe dieser Kacheln |
| `PATHIFIER_ROUTES_URL` | Waymarked Trails | Routen-Overlay (`{kind}` = hiking/cycling/mtb, `{z}/{x}/{y}`, lädt der Browser direkt); leer = keine Routen |
| `PATHIFIER_SATELLITE_URL` | Esri World Imagery | Luftbild-Kacheln (`{z}/{x}/{y}` bzw. `{z}/{y}/{x}`, lädt der Browser direkt); leer = kein Satellitenbild (außer lokal) |
| `PATHIFIER_SATELLITE_ATTRIBUTION` | Esri-Quellenangabe | Quellenangabe der Luftbilder (bei eigener URL leer) |
| `PATHIFIER_SATELLITE_MAXZOOM` | `19` | Höchste Zoomstufe der Luftbilder |
| `PATHIFIER_GEOCODER` | `photon` | Standard der Ortssuche: `photon`, `nominatim` oder `off` (abgeschaltet); jeder User kann unter Konto → Karte umstellen |
| `PATHIFIER_PHOTON_URL` | `https://photon.komoot.io` | Photon-Server (öffentlich oder selbst gehostet) |
| `PATHIFIER_NOMINATIM_URL` | `https://nominatim.openstreetmap.org` | Nominatim-Server (Ausweichdienst) |
| `PATHIFIER_GEOCODER_CONTACT` | – | Kontakt (E-Mail) für die Nominatim-Nutzungsrichtlinie, wird im User-Agent mitgeschickt |
| `PATHIFIER_OVERPASS_URL` | overpass-api.de | OpenStreetMap-Abfrage für Einkehrmöglichkeiten im Routenplaner (nur der Kartenausschnitt der Suche geht hinaus); leer = aus |
| `PATHIFIER_WEATHER_URL` | Open-Meteo-Archiv | Historisches Wetter je Tour (`…/v1/archive`); leer = kein Wetter (dann gehen auch keine Tourzeiten/-orte nach außen) |
| `PATHIFIER_WEATHER_RECENT_URL` | Open-Meteo-Forecast | Für Touren der letzten Tage (das Archiv hängt ~5 Tage hinterher) |
| `PATHIFIER_WEATHER_INTERVAL` | `3600` | Sekunden zwischen den Wetter-Läufen (0 = nie) |
| `PATHIFIER_RECONNECT_TIMEOUT` | `21600` | Sekunden, die der Server eine Seite nach Verbindungsverlust (Handy gesperrt, App im Hintergrund) aufhebt; innerhalb davon geht es ohne Neuladen weiter |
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

**Als App installieren (PWA):** Pathifier bringt Manifest, Icons und Service Worker mit
(`/manifest.json`, `/sw.js`). Im Chrome/Edge-Menü „App installieren“, auf dem iPhone in Safari
„Zum Home-Bildschirm“. Voraussetzung ist HTTPS (über den Proxy). Der Service Worker speichert nichts
zwischen – Karte und Daten kommen immer frisch vom Server. Eine App im Hintergrund (Handy gesperrt, App gewechselt) macht beim Zurückkommen
dort weiter, wo sie war – bis 6 Stunden lang (`PATHIFIER_RECONNECT_TIMEOUT`): Sie verbindet sich
sofort neu (ein dünner „Verbinde …“-Schleier fängt Tipper ab, bis die Verbindung steht); war sie
länger weg, lädt sie sofort neu statt erst nach ein paar Sekunden. Seiten, die man wirklich
verlässt, gibt der Server gleich frei (Websocket-Keep-alive alle 25 s, passend zum Proxy-Timeout).
Auf dem Handy verhält sich **Zurück** (Taste oder Wischgeste) wie in einer App: es schließt zuerst,
was offen ist (Dialog, Menü, Suche, Filter, Auswahl, „Nur …“), und wo es Pathifier verlassen würde,
erscheint „Zum Beenden erneut zurück“ – erst ein zweites Zurück binnen 2 s beendet.
Der Container läuft als UID/GID 1000 (Build-Args `UID`/`GID` oder `user:` in `compose.yaml`
an den Besitzer von `./data` anpassen, wichtig bei NFS).

### Routenplaner aktivieren (optional)

Der Routenplaner nutzt [BRouter](https://github.com/abrensch/brouter) als Routing-Dienst. Er läuft als
eigener Container im compose-Profil `routing`, nur im internen Docker-Netz (kein veröffentlichter Port):

```bash
docker compose --profile routing up -d --build
```

Danach als Admin im Benutzermenü **Routenplaner** öffnen:
1. BRouter-Adresse `http://brouter:17777` eintragen, „Verbindung prüfen“.
2. Regionen wählen (Karte oder Voreinstellungen wie *DACH*) und „Laden“. Die Kartendaten (rd5, je
   5° × 5°, DACH ≈ 900 MB) kommen von brouter.de, liegen unter `./data/routing/segments` und werden
   wöchentlich auf Neuerungen geprüft. BRouter nutzt neue Dateien sofort, ohne Neustart.
3. „Routenplaner für alle freischalten“.

BRouter braucht etwa 1 GB RAM (`BROUTER_XMX` in `compose.yaml`; dazu `BROUTER_THREADS` ≈ Kerne).
`PUID`/`PGID` müssen zum User des Pathifier-Containers passen, weil beide `./data/routing` nutzen.
BRouter auf einem anderen Host geht auch (Adresse eintragen); die Regionen werden dann dort verwaltet.

| Variable | Default | Zweck |
|---|---|---|
| `PATHIFIER_BROUTER_URL` | – | Vorbelegung der Adresse in der Admin-Seite |
| `PATHIFIER_ROUTING_SEGMENTS_DIR` | `/data/routing/segments` | rd5-Ablage (gemeinsam mit BRouter) |
| `PATHIFIER_ROUTING_PROFILES_DIR` | `/data/routing/profiles` | Profile (gemeinsam mit BRouter) |
| `PATHIFIER_ROUTING_SEGMENTS_URL` | `https://brouter.de/brouter/segments4/` | Quelle der Kartendaten |
| `PATHIFIER_ROUTING_CHECK_INTERVAL` | `604800` | Prüfung auf neuere Kartendaten in s (0 = aus) |

## Bibliothek

In der Seitenleiste liegen **Bibliothek** und **Garmin** als Reiter nebeneinander; Smart Folders sowie Gruppen & Abschnitte stehen darunter (sie umfassen beide). Wählt die Karte eine Tour, wechselt der Reiter zu ihrer Quelle; zieht man eine Garmin-Aktivität über den Reiter „Bibliothek“, öffnet er sich zum Ablegen.

**Nur das zeigen** (⌖): eine Tour (Karte der Auswahl oder Klick-Popup), eine Gruppe („Nur Gruppe“ im
Popup, „Nur diese Gruppe zeigen“ im Gruppen-Menü) oder alles, was im Baum ausgewählt ist (Ordner,
Dateien, Garmin-Jahr/-Monat/-Serie), steht allein auf der Karte – alle Filter treten so lange zurück.
Der grüne Hinweis oben zeigt, was gerade allein steht; **Alle zeigen** (oder Esc) holt alles zurück,
samt dem Kartenausschnitt von vorher.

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

Unter **Konto → Garmin Connect** verbinden (E-Mail, Passwort, ggf. MFA-Code); in der Seitenleiste
unter „Garmin“ stehen nur die Aktivitäten, solange nicht verbunden mit einem Link dorthin. Gespeichert werden nur
die OAuth-Tokens, verschlüsselt mit einem aus `PATHIFIER_SECRET_KEY` abgeleiteten Schlüssel – ändert
sich der Schlüssel, muss neu verbunden werden. Die Aktivitäten landen als FIT unter
`$PATHIFIER_DATA_DIR/users/<benutzer>/garmin/` und sind privat. `garminconnect` ist inoffiziell und
kann bei Änderungen durch Garmin jederzeit brechen; der Rest der App läuft dann unverändert weiter.

**Änderungen in Garmin Connect** (Titel, Typ, gekürzte Aktivität) kommen mit dem Sync: Ein Sync,
den man selbst startet (Knopf in der Seitenleiste oder im Statistik-Menü), liest Garmins ganze
Aktivitätsliste und übernimmt so auch Änderungen an älteren Aktivitäten; der automatische Sync tut
das einmal am Tag, sonst liest er nur bis zur ersten Seite ohne Neues. Das kostet eine Anfrage pro
100 Aktivitäten; die Statuszeile meldet „… Titel/Typen aus Garmin übernommen“. Einzelne Aktivitäten
lassen sich weiterhin sofort über „Von Garmin neu laden“ aktualisieren.

**Garmin-Export importieren** (Symbol mit Pfeil im Abschnitt „Garmin“): Den Export von Garmin
(*Konto → Datenverwaltung → Daten exportieren*, kommt per Mail als ZIP) hochladen – so, wie er ist.
Sehr große Exporte lieber auf den Server legen, nach `$PATHIFIER_DATA_DIR/users/<benutzer>/garmin-import/`
(Syncthing, Netzlaufwerk …), und „Aus dem Import-Ordner“ wählen. Der Import

- öffnet auch die ZIPs im ZIP, übernimmt nur **Aktivitäten mit GPS** (keine Gesundheits-/Schlafdaten,
  keine Indoor-Einheiten, keine Courses) und überspringt, was schon da ist;
- legt sie wie der Sync als `<Aktivitäts-ID>.fit` in den Garmin-Speicher – die ID kommt aus Garmins
  Aktivitätsliste im Export (`*summarizedActivities*.json`, über die Startzeit zugeordnet) oder aus dem
  Dateinamen; Titel und Typ übernimmt er ebenfalls;
- braucht keine Garmin-Verbindung. Wird später verbunden, lädt der Sync nur, was fehlt; Dateien ohne
  erkannte ID benennt er passend um, statt sie erneut zu laden.

Titel und Typ übernimmt der Import aus Garmins Aktivitätsliste; ohne Titel heißt eine Aktivität
„<Typ> <Datum>“. Wer schon importiert hat und „Ohne Titel“ sieht: den Export einfach noch einmal
importieren – vorhandene Aktivitäten werden übersprungen, aber ihre Titel nachgetragen.

Der Import-Ordner bleibt unangetastet und kann danach geleert werden. ⚠️ Getestet mit einem
nachgebauten Export; Garmins genaue Datei- und Ordnernamen konnte ich nicht prüfen.

**In Garmin Connect bearbeitet** (z. B. Anfang/Ende gekürzt): Garmins „Original“-FIT bleibt
dabei unverändert, nur der GPX-Export enthält die Änderung. Der Sync vergleicht deshalb Garmins
Zusammenfassung (Dauer, Distanz) mit dem Stand beim Laden; hat sie sich geändert – oder ist unsere
Datei deutlich länger als Garmin angibt –, lädt er die Aktivität als `<ID>.gpx` neu (das FIT bleibt
als `<ID>.fit.orig` liegen). Die Tour behält dabei Notizen, Gruppe und Sichtbarkeit. Der Sync
schaut nur die neuesten Aktivitäten an; für ältere gibt es im Garmin-Baum bei der Aktivität den
Knopf **„Von Garmin neu laden“** (Wolke mit Pfeilen). Er übernimmt auch Titel und Typ, wie sie jetzt
in Garmin Connect stehen (z. B. nachträglich von Radfahren auf Laufen korrigiert); bei den neuesten
Aktivitäten erledigt das schon der nächste Sync. Ein in Pathifier selbst gesetzter Typ hat Vorrang.

Liegt dieselbe Tour auch in der Bibliothek (Start ±3 min, ähnliche Dauer, gleicher Startpunkt),
gewinnt die Bibliotheks-Kopie: Nur sie erscheint auf der Karte und zählt in der Statistik. Die
Garmin-Aktivität bleibt im Garmin-Baum, markiert mit „in der Bibliothek“; im Detaildialog sind beide
verlinkt. Löschen der Bibliotheks-Kopie ist ungefährlich: Die Garmin-Aktivität (Datei und Eintrag)
bleibt, erscheint danach wieder selbst auf der Karte und lässt sich verknüpfen. Genau das erledigt
im Garmin-Bereich **„Bibliothekskopie durch eine Verknüpfung ersetzen“** in einem Schritt (mit
Rückfrage; nur bei Dateien, die allein diese Tour enthalten). Eine GPX-Kopie in die Bibliothek
übernehmen gibt es nicht mehr – Verknüpfen ist der Weg.

Im Detaildialog führt **„In Garmin Connect öffnen“** direkt zur Aktivität bei Garmin (eigene
Aktivitäten und ihre Bibliotheks-Kopien). Beim Fahren mit der Maus über Karte oder Diagramm stehen
im Tooltip neben Strecke und Werten auch die verstrichene Zeit und die **Uhrzeit** an dieser Stelle.

**Elemente aus GPX-Dateien herauslösen:** Eine GPX-Datei mit mehreren Elementen (z. B. eine
geplante Route mit Abbiege-Hinweisen als POIs) erscheint als aufklappbare Datei. Einzelne Elemente
lassen sich auf einen Ordner ziehen oder über „Als eigene Datei herauslösen“ in eine eigene
GPX-Datei verschieben (Notizen, Stil, Typ bleiben); die übrigen löscht „Aus der Datei löschen“.

**In Ordner verknüpfen:** Garmin-Aktivitäten lassen sich in Ordner der Bibliothek *verknüpfen* –
keine Kopie, kein Duplikat. Im Garmin-Bereich per Mehrfachauswahl (☑) oder für eine Aktivität über
die Aktionsleiste, oder per Drag & Drop auf einen Ordner. Im Ordner erscheint die Aktivität mit
Uhr-Symbol und Datum; dort lässt sie sich ein-/ausblenden, gestalten, herunterladen, in einen anderen Ordner
ziehen (Strg/⌥: zusätzlich verknüpfen) oder die Verknüpfung entfernen. Ausblenden der Aktivität selbst wirkt an beiden
Stellen; sonst gilt: Auf der Karte bleibt sie, solange sie an *einer* Stelle sichtbar ist – erst wenn
Garmin-Bereich *und* Bibliothek (bzw. ihr Ordner dort) ausgeblendet sind, verschwindet sie.
Wird ein Ordner freigegeben, sehen die anderen die darin verknüpften Aktivitäten mit – nur lesend
(Details, Download, eigenes Ausblenden); der übrige Garmin-Bereich bleibt privat.
Umbenennen/Verschieben eines Ordners nimmt die Verknüpfungen mit, Löschen entfernt sie.

## Immich

Unter **Konto → Immich** Adresse und API-Schlüssel eintragen (in Immich: *Kontoeinstellungen →
API-Schlüssel*, Rechte `user.read`, `asset.read`, `asset.view`, `asset.download`). Der Schlüssel wird
verschlüsselt gespeichert und verlässt den Server nie: Vorschaubilder laufen über einen Proxy
(`/api/immich/…`), das Original erst auf Klick. Pathifier merkt sich pro User nur Zeit, Ort und Art
der Fotos und ordnet sie über den Zeitraum den Touren zu (±10 min). Bei geteilten Touren sieht jeder
seine **eigenen** Fotos aus dem Zeitraum. Auf der Karte erscheint jedes Foto als runde Mini-Vorschau,
mehrere nahe beieinander als kleiner Stapel mit der Anzahl. Die Mini-Vorschauen (96 px WebP, ~3 KB)
erzeugt der Server einmal aus Immichs Vorschaubild und legt sie unter `cache/immich-mini/` ab;
geladen werden nur die gerade sichtbaren, höchstens vier gleichzeitig. Im Filter gibt es zwei
Schalter: **Fotos** zeigt die Fotos der gerade sichtbaren Touren, **Alle Fotos** jedes Immich-Foto mit
Ort – auch ohne Tour; dann filtert nur der Zeitraum, und der Zeitraum-Regler reicht über alle Fotos
(er bleibt auch, wenn alle Touren ausgeblendet sind) und zeigt die Fotodichte pro Monat als bernsteinfarbene Balken hinter den grünen Touren. Ein Klick auf ein Foto auf der Karte zeigt eine
kleine Vorschau; „Ansehen“ (oder ein Klick aufs Bild) öffnet den Foto-Betrachter mit allen Fotos
dieses Tages, „Tour öffnen“ die Tour dazu. Im Betrachter springt man über die Vorschaubilder am
unteren Rand (oder ←/→), Videos spielen direkt (gestreamt über Immichs Wiedergabe-Fassung, erst
beim Abspielen – nichts wird vorgeladen). Videos erscheinen wie Fotos auf der Karte, sofern Immich
einen Ort für sie hat (Kameras speichern meist keinen); in der Tour-Galerie stehen alle aus dem
Zeitraum. Wie viele Videos (mit Ort) im Index sind, steht unter *Konto → Immich*.

**Fotos durchsuchen:** In der Suche oben auf der Karte steht bei verbundenem Immich der Eintrag
„*… in deinen Fotos suchen*“ – etwa „Schnee“, „Gipfelkreuz“, „See“, „Sonnenuntergang“. Das nutzt
Immichs Inhaltssuche (CLIP; in Immich muss *Machine Learning* laufen) und zeigt die passenden Fotos
auf der Karte – auch solche ohne Tour – und dazu die Touren, während derer sie entstanden sind, wie
bei „Nur das zeigen“. Gesucht wird in dem, was der Foto-Schalter zeigt: mit **Fotos** nur Fotos der
gerade gefilterten Touren, mit **Alle Fotos** alle im Zeitraum; ist keiner an, schaltet die Suche
„Alle Fotos“ ein (sonst ließen sich die Treffer nicht antippen). Die besten 10 Treffer erscheinen
sofort, der Rest (bis 100) und die Orte der Fotos ohne GPS kommen im Hintergrund nach; „Alle zeigen“ (oder Esc, am Handy Zurück) beendet die Suche. Ein Foto mit Ort
zählt nur für eine Tour, wenn es in ihrer Nähe aufgenommen wurde (die Zeit allein passt sonst auch zu
gleichzeitigen Touren anderswo); Fotos ohne GPS (z. B. von der Kamera) setzt Pathifier anhand der
Aufnahmezeit auf die Strecke (die Zeiten der Strecke werden dafür einmal gelesen und
zwischengespeichert), ohne Tour haben sie keinen Ort. Immich sortiert dabei *alle* Fotos nach
Ähnlichkeit und schneidet nichts ab; Pathifier zeigt deshalb erst die besten 100 Treffer, **Mehr**
im Hinweis oben lädt die nächsten 100 (weiter hinten passt es immer weniger). Tipp: Immichs
Standardmodell versteht Englisch am besten („wine“ statt „Wein“); mit einem mehrsprachigen
CLIP-Modell in Immich klappt auch Deutsch. Gesucht wird nur in den eigenen Fotos, die Touren dürfen
auch freigegebene sein. „Alle zeigen“ leert auch das Suchfeld.

**Fotoorte korrigieren** (Konto, unter Immich): für Kamerafotos ohne GPS, denen du in Immich von
Hand einen Ort gegeben hast – meist liegt dann ein ganzer Schwung auf exakt demselben Punkt. Der
**Probelauf** gleicht zuerst mit Immich ab und sucht in deinen **eigenen** aufgezeichneten Touren
Fotos, die zwischen Start und Ende aufgenommen wurden und zu mindestens zweit exakt denselben Ort
in der Nähe der Tour (bis ~10 km) haben, über mindestens 2 Minuten verteilt (eine Serienaufnahme
des Handys mit einem GPS-Wert bleibt so außen vor). Er listet jede Tour mit ihren Fotos (Vorschau,
Uhrzeit, wie weit sie wandern würden) und einer Skizze: Strecke, rotes × = jetziger Ort, orange =
neuer Ort zur Aufnahmezeit. Touren und einzelne Fotos lassen sich abwählen; Fotos, die schon
weniger als 50 m neben der Strecke liegen, und Fotos während zweier Touren zugleich bleiben, wie
sie sind. Erst **Speichern** (mit Rückfrage) schreibt in Immich – jedes Foto nur, wenn Immich noch
den alten Ort hat. Pathifier merkt sich die alten Orte; unter *Bisherige Korrekturen* lässt sich
jeder Lauf **rückgängig** machen. Dafür braucht der API-Schlüssel zusätzlich das Recht
`asset.update`. Achtung: Die Zuordnung hängt an der Aufnahmezeit in Immich – geht die Kamera-Uhr
falsch oder fehlt eine Zeitzone, landen die Fotos an der falschen Stelle der Strecke; die Skizze im
Probelauf zeigt das.

Getestet gegen einen Fake-Server (`tests/immich_fake.py`,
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

### Passwort vergessen

Ohne E-Mail-Versand gibt es zwei Wege (nur lokale Konten): Unter **Konto → Wiederherstellungscode**
legt man vorab einen Code an (einmal angezeigt, einmal gültig) und setzt damit bei der Anmeldung
über „Passwort vergessen?“ selbst ein neues Passwort. Ohne Code erzeugt ein Admin in der
Benutzerverwaltung (⋮ → „Link zum Zurücksetzen“) einen Einmal-Link, 24 Stunden gültig.

### Benutzer löschen

⋮ → „Löschen …“ entfernt den Benutzer **mit allen Daten**: Bibliotheksordner, Garmin-Daten,
Immich-Verbindung und -Index (die Fotos in Immich bleiben), Notizen, Freigaben, Caches. Der Dialog
zeigt vorher, was verschwindet, und verlangt den Benutzernamen. Achtung: Wird der Ordner per
Syncthing synchronisiert, löscht das auch auf den anderen Geräten. In älteren Datenbank-Sicherungen
bleiben die Index-Daten bis zu deren Ablauf.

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
den ohnehin geladenen Kartendaten – die Seite kostet kaum Server-Upload. Ein Klick auf einen Balken
(ein Typ in einem Jahr/Monat) öffnet dessen Touren als Liste mit Karte und Verlaufsdiagramm.

**Aktivitäten ohne Strecke** (Krafttraining, Laufband, Yoga, manuelle Einträge): Der Garmin-Sync übernimmt
Garmins Zusammenfassung jeder Aktivität (Kalorien, Puls, Trainingseffekt, Belastung, Herzfrequenz-Zonen,
Sätze). Aktivitäten ohne GPS stehen im Garmin-Baum (Symbol „ohne Karte“), zählen in der Statistik
(Kalender, Summen, Diagramme) und haben eine eigene Detailansicht – auf der Karte erscheinen sie nie.

**Belastung** (Statistik, mit Garmin): Trainingsbelastung pro Woche oder Monat – umschaltbar nach **Typ**,
**Effekt** (locker, intensiv aerob, anaerob, Kraft – aus Garmins Trainingseffekt), **Zonen** (Stunden in den
Herzfrequenz-Zonen) und **Kalorien**. Dazu akute (7 Tage) gegen chronische Belastung (Wochenschnitt aus
28 Tagen) mit Einordnung, und eine Übersicht **„Wann trainierst du?“** (Wochentag × Uhrzeit). Belastung ist
Garmins Wert, sonst aus der Zeit in den Pulszonen geschätzt (Edwards-TRIMP).

Weitere Auswertungen im Reiter **Touren**:
- **Fitness auf deinen Hausrunden:** Auf einer Gruppe gleicher Touren mit Puls zeigt „Meter pro Herzschlag“
  (Tempo ÷ Puls) mit Trendlinie, ob dieselbe Runde weniger Puls kostet – ohne Labortest.
- **Intensitätsverteilung:** Anteil locker (Zone 1–2), mittel (3) und hart (4–5) gesamt und pro Monat, mit
  Einordnung (polarisiert, pyramidal, schwellenlastig).
- **Draußen und drinnen:** Stunden mit und ohne Strecke pro Monat.
- **Regelmäßigkeit:** aktive Wochen, aktuelle und längste Serie von Wochen mit Training, längste Pause.

Im Reiter **Gesundheit** zeigt **Erholung nach Training**, wie sich HRV, Ruhepuls und Schlaf-Score am Morgen
nach Ruhe-, leichten, mittleren und harten Tagen (und je Trainingseffekt) gegenüber den 14 Tagen davor
verändern und nach wie vielen Tagen die HRV wieder normal ist.

**Gesundheit (Garmin):** Mit verbundenem Garmin-Konto hat die Statistik zwei Reiter, **Touren** und
**Gesundheit**. Dort zeigen Widgets den Verlauf von **Ruhepuls**, **HRV** (Herzfrequenzvariabilität
in der Nacht mit 7-Tage-Mittel und persönlichem Normalbereich – nur Uhren mit HRV-Status, etwa ab
Forerunner 255/955 und Fenix 7; ohne Werte erscheint das Widget gar nicht), **Gewicht & Körper**
(Gewicht und – von einer Körperanalyse-Waage wie der Index S2 – **Körperfett**, **Muskel-** und
**Knochenmasse**, **Körperwasser** und **BMI**, umschaltbar im Widget; sie kommen mit derselben Garmin-Abfrage wie das Gewicht), **VO2max**
(allgemein/Laufen und Rad), **Schlaf-Score**, **Blutdruck** und **Schritten** (mit Tagesziel) –
jeweils mit aktuellem Wert und Durchschnitt bzw. Veränderung im Zeitraum. Den Zeitraum wählt ein
**Regler** über die ganze Geschichte wie auf der Karte (beide Griffe oder den ganzen Bereich ziehen;
danach füllt die Auswahl ¾ des Reglers, ⤢ zeigt wieder alles); 30 Tage, 90 Tage, 1 Jahr und Alles
sind Voreinstellungen. Lange Zeiträume erscheinen als Wochen- bzw. Monatsmittel. Unter **Optionen** lässt sich ein
**gleitender Mittelwert** (1, 2, 3, 6 oder 12 Monate) einschalten: dann liegt über den blassen
Einzelwerten je eine geglättete Linie (je Tag der Mittelwert der vorangehenden Monate) – gut für
Trends über viele Jahre. Über **Widgets** (oder das Auge im Widget) lassen sich einzelne ausblenden;
standardmäßig sind alle sichtbar. Beide Einstellungen gelten pro Benutzer auf allen Geräten. Die
Werte holt der Garmin-Sync (gleiche Verbindung, nichts zusätzlich einzurichten): bei jedem Sync die
letzten Tage neu, dazu ältere Geschichte (zurück bis zur ersten Aktivität, mindestens ein Jahr,
höchstens zehn) – höchstens 150 Anfragen pro Sync; Garmin liefert 28 Tage bis ein Jahr am Stück, meist
reicht also der erste Sync für mehrere Jahre. Was noch fehlt, steht unter dem Widget („… bisher ab …“)
und im Menü (☰) der Statistik: dort auch Karte, Touren/Gesundheit, der Garmin-Status und **Jetzt
synchronisieren**. (Einen Tagesdurchschnittspuls gibt es bewusst nicht: Garmin liefert ihn nur Tag
für Tag, und er zeigt vor allem, wie viel man an dem Tag trainiert hat – der Ruhepuls ist der
aussagekräftige Wert.)
Gesundheitswerte sind wie alle Garmin-Daten privat (keine Freigaben).

**Tempo** zeigen Gruppen-, Listen- und Detaildialog wahlweise in km/h oder min/km; die Wahl gilt pro
Aktivitätstyp und Benutzer (zu Fuß – Wandern, Spazieren, Laufen, Traillauf – startet mit min/km,
alles andere mit km/h). **Herunterladen** (Detaildialog, Garmin-Aktionsleiste) bietet GPX (mit Puls,
Trittfrequenz, Leistung – auch aus Garmin-FIT) oder eine Garmin-Strecke (FIT-Course).

## Entdeckte Kacheln

Der Knopf **Kacheln** (Raster-Symbol rechts auf der Karte) schaltet die Karte in eine Entdecker-Ansicht
wie bei VeloViewer, Squadrats oder Statshunters: ein Gitter der Zoomstufe 14 (in Mitteleuropa ~1,6 km
pro Kachel), jede Kachel, durch die eine der **gefilterten** Touren führt, kräftig grün, der größte
**Cluster** (besuchte Kacheln, deren vier Nachbarn ebenfalls besucht sind) dunkelgrün. Die Touren
werden dabei zu dünnen Linien, damit die Kacheln sichtbar bleiben; die leeren Gitterfelder (ab
mittlerer Zoomstufe) sind die Lücken, wo es noch Neues zu entdecken gibt. Orange umrandet ist das
größte vollständig besuchte **Quadrat**, orange gefüllt sind die Kacheln, die für das nächstgrößere
fehlen – das nächste Ziel für eine Tour. Die Leiste unten rechts (am Handy oben) zeigt Anzahl,
Quadrat, Cluster und „für 8×8 fehlen 3“; Antippen fliegt zum Quadrat. Weil alles dem Filter folgt,
lässt sich z. B. nur Rad, nur ein Jahr oder nur eine Region ansehen. Gerechnet wird im Browser aus
den ohnehin geladenen Touren (kein Server-Upload).

## Wetter

Jede aufgezeichnete Tour bekommt im Hintergrund ihr Wetter: stündliche Werte von
[Open-Meteo](https://open-meteo.com) (kostenlos, ohne Schlüssel) für die Stunden der Tour an der
Mitte der Strecke – Kategorie (Sonnig, Bewölkt, Nebel, Regen, Schnee, Gewitter), Temperatur
(Ø, min/max), Niederschlag, Schnee und Wind. Ältere Touren kommen aus dem Archiv (ERA5,
~10-km-Raster, ab 1940), die der letzten Tage aus dem Forecast-Dienst. Pro Lauf höchstens 500
Anfragen im Sekundentakt, neueste zuerst; Touren am selben Ort und Tag teilen sich eine Anfrage –
beim ersten Mal dauert es also je nach Sammlung eine Weile (System-Seite: Job „Wetter zu Touren“).

Zu sehen ist es in der **Ergebnisliste** („… · 18 °C · Regen 4 mm“) und in den **Details**; im
**Filter** gibt es dafür Wetter-Chips und einen **Temperatur**-Regler (Ø während der Tour). Beides
wirkt wie die anderen Filter auch in der Statistik und in Smart Folders; Touren ohne Wetter
(geplante, noch nicht geholte) fallen heraus, sobald nach Wetter gefiltert wird.

Warum nicht Garmins Wetter? Garmin hat es nur für Garmin-Aktivitäten (nicht für GPX aus der
Bibliothek), nur als einen Wert am Start von einer oft weit entfernten Station, und es kostete
eine Anfrage pro Aktivität an die inoffizielle Garmin-Schnittstelle. Open-Meteo liefert für alle
Touren einheitlich den ganzen Verlauf.

**Datenschutz:** An Open-Meteo gehen nur ein auf ~5 km gerundeter Ort und die Tage der Tour, keine
Spuren und keine Namen. `PATHIFIER_WEATHER_URL=` (leer) schaltet es ab.

## Karten: Satellit, Höhenlinien, 3D, Heatmap, lokale PMTiles

Rechts auf der Karte: **Mein Standort** (zentriert auf die Position des Geräts; der Browser fragt
einmal um Erlaubnis, braucht HTTPS, die Position bleibt im Browser), **3D** (Gelände mit Überhöhung 1–3×, Tracks liegen auf dem Gelände; kippen mit
rechter Maustaste bzw. zwei Fingern), **Kartenebenen** und **Heatmap** (über alle gerade gefilterten
Touren). Unter Kartenebenen: Hintergrund **Karte** oder **Satellit/Luftbild** (Orts- und
Straßennamen bleiben darüber), dazu über jedem Hintergrund **Relief** (Schummerung) und
**Höhenlinien** (im Browser aus dem Höhenmodell berechnet, ab Zoom 10, mit Höhenangaben ab Zoom 12).
Unter **Routen** lassen sich die ausgeschilderten **Wanderwege**, **Radrouten** und
**MTB-Routen** aus OpenStreetMap (Waymarked Trails, CC BY-SA) über jeden Hintergrund legen; der
Browser lädt diese Kacheln direkt (`PATHIFIER_ROUTES_URL` mit `{kind}`, leer = aus). Als dritter Hintergrund steht **Einfarbig** zur Wahl (ruhige Fläche, Gewässer hellblau, nur Namen): ideal für den
Überblick über alle Touren. Touren desselben Typs bekommen leicht abgestufte Helligkeiten ihrer
Typfarbe („Farbe je Tour leicht abstufen“, abschaltbar) – der Typ bleibt erkennbar. Ein Klick auf
eine Tour öffnet ein kleines Fenster mit **Details** und, falls sie zu einer Gruppe gehört,
**Gruppe**; das klappt auch bei eingeschalteter Heatmap. Im Filter grenzen Regler Länge, Dauer und **Aufstieg** (Höhenmeter) ein; Touren ohne Höhendaten fallen beim Aufstiegs-Filter heraus. Auf dem Handy lässt sich das Filter-Panel am Griff kleiner oder größer ziehen und bleibt in jeder Höhe stehen; ganz nach unten gezogen schnappt es weg (ohne dass die Seite neu lädt) und öffnet beim nächsten Mal wieder in voller Höhe. Der **Zeitraum**-Regler zoomt nach dem
Ziehen: Die Auswahl füllt dann drei Viertel der Breite, links und rechts bleibt ein grauer Rand –
zieht man einen Griff hinein, zoomt er wieder heraus; das Symbol neben dem Zeitraum zeigt alles.
Ein gesuchter Ort lässt sich über „Als POI speichern“ in eine neue oder vorhandene GPX-Datei eines
Ordners übernehmen; jeder andere Punkt per **Rechtsklick** (am Handy: **lange drücken**) →
„Hier einen POI speichern“. Ohne gewähltes Symbol übernimmt der POI das Symbol des Ordners
(Ordnerstil); der Ordner zeigt dieses Symbol dann auch im Baum. POIs auf der Karte lassen sich
anklicken (der Baum springt zum POI), ihre Namen über „Namen unter den POIs“ einblenden. Wer einen
POI umbenennt, benennt auch seine Datei um; im Baum stehen Dateien ohne Endung (die Endung bleibt
beim Umbenennen erhalten). Ein ausgeblendeter Ordner blendet alles darin aus – auch Touren, die
vorher einzeln eingeblendet waren.
Detailkarte und Gruppenkarte haben dasselbe Menü. Alles läuft im Browser. Ebenen, Heatmap, 3D und
die Filter-Schalter (Typen, Aufgezeichnet/Geplant, POIs, Fotos) der Übersichtskarte speichert
Pathifier pro Benutzer: Sie gelten auf allen Geräten, bis man sie ändert.

Die Seitenleiste lässt sich am rechten Rand breiter oder schmaler ziehen (260–640 px); die Breite
gilt pro Benutzer auf allen Geräten. Im Baum erscheinen beim Überfahren mit der Maus neben Ordnern, Dateien und Elementen Knöpfe zum
Ein-/Ausblenden, für den Stil, zum Umbenennen und Löschen (am Handy: antippen, dann die
Aktionsleiste). Einzelne POIs oder Touren in einer GPX-Datei mit mehreren Elementen lassen sich
daraus löschen (die Datei wird umgeschrieben; Notizen und Stile der übrigen bleiben), auch mehrere
auf einmal über die Mehrfachauswahl. POIs lassen sich **duplizieren** – in denselben oder einen
anderen Ordner bzw. eine andere Datei, auf Wunsch an anderen Koordinaten. POIs an exakt derselben
Stelle zeichnet die Karte nur einmal. Beim Ziehen erscheint oben die Fläche „Hier ablegen: oberste Ebene der
Bibliothek“ – so holt man z. B. Unterordner aus einem importierten Ordner heraus. Das Auge neben
„Bibliothek“ bzw. „Garmin“ blendet den ganzen Bereich auf der Karte aus; die Sichtbarkeit der
einzelnen Ordner und Touren bleibt dabei erhalten und gilt wieder, sobald der Bereich eingeblendet
wird.

Luftbilder kommen standardmäßig von **Esri World Imagery** (ohne Schlüssel, Quellenangabe Pflicht;
es gelten Esris Nutzungsbedingungen). Alternativen über `PATHIFIER_SATELLITE_URL`, z. B. EOX
Sentinel-2 cloudless (frei für nicht-kommerzielle Nutzung, 10 m Auflösung) oder die freien
Luftbilder eines Bundeslandes, sofern sie als XYZ-Kacheln angeboten werden. ⚠️ Esri war aus der
Entwicklungsumgebung nicht erreichbar; geprüft ist das Menü mit einem lokalen Test-Luftbild.

Unter **Konto → Karte** wählt jeder User zwischen der Online-Karte (Standard, Kacheln direkt vom
Anbieter) und einer **lokalen Karte**. Dafür legt der Admin PMTiles-Extrakte nach
`$PATHIFIER_DATA_DIR/tiles/`:

| Datei | Inhalt |
|---|---|
| `basemap.pmtiles` | Vektorkarte im Protomaps-Schema, z. B. `pmtiles extract https://build.protomaps.com/<datum>.pmtiles basemap.pmtiles --bbox=5.5,45.5,17.5,55.2` (DACH) |
| `terrain.pmtiles` | optional: Höhenmodell (terrarium/mapbox-PNG oder -WebP) für 3D, Relief und Höhenlinien ohne Drittanbieter; die Kodierung steht in den Metadaten (`encoding`) |
| `satellite.pmtiles` | optional: Luftbilder (Raster-PNG/JPEG) statt der Online-Luftbilder |
| `basemap.style.json` | optional: eigener MapLibre-Style statt des generierten Protomaps-„light“; Quellen dürfen `pmtiles:///tiles/basemap.pmtiles` verwenden |
| `fonts/`, `sprites/` | optional: Schriften und Sprites für Beschriftungen offline (sonst von protomaps.github.io) |

Der Server liefert die Dateien mit HTTP-Range-Requests aus (`/tiles/…`, nur angemeldet). Tiles werden
nie massenhaft von OSM geladen. Ausprobieren ohne echten Extrakt:
`uv run python -m tests.tiles_fake --out ./data/tiles --bbox 10.3,51.7,11.0,52.0` (synthetische
Karte, Test-Luftbild; mit `--aws-dem` echtes Gelände für die Box).

## Geplant oder aufgezeichnet, Duplikate

Pathifier unterscheidet **aufgezeichnete Touren** (mit Zeitstempeln, ggf. Puls …) von **geplanten
Routen** (aus Planern wie Komoot, Locus, Garmin-Courses). Geplant ist: eine GPX-`<rte>`, ein
FIT-Course, eine Spur ohne (oder fast ohne) Zeiten oder eine, deren Zeiten der Planer mit
gleichbleibender Geschwindigkeit ausgefüllt hat. Geplante Routen sind auf der Karte **hohl**
gezeichnet (weiße Mitte), im Baum *kursiv* mit Planungs-Symbol, im Filter getrennt wählbar
(„Aufgezeichnet“/„Geplant“) und zählen nicht in der Statistik. Im Detaildialog lässt sich die Art
korrigieren („Art“).

**Duplikate** in der eigenen Bibliothek (dieselbe Datei zweimal, oder dieselbe Aufzeichnung von Uhr
und Handy: Start binnen einer Minute, Länge ±3 %; POIs: gleicher Name am gleichen Punkt) stehen im
Baum **rot mit Warnsymbol**; der Tooltip und der Detaildialog nennen die anderen Fundorte. Der
Garmin-Zwilling einer Bibliotheksdatei ist kein Duplikat (siehe Garmin).

## Gruppen ähnlicher Touren und Abschnitte

Sehr ähnliche aufgezeichnete Touren (gleiche Strecke in gleicher Richtung – Hin- und Rückweg sind
zwei Gruppen –, mindestens drei – z. B.
der Arbeitsweg) werden automatisch **gruppiert**, aus Bibliothek und Garmin zusammen. Jede Tour
bleibt einzeln sichtbar. Die Gruppe öffnet sich über den Detaildialog („Gruppe …“), die
Aktionsleiste im Baum oder die Seitenleiste („Gruppen & Abschnitte“):

- Karte aller Touren der Gruppe, Tabelle (zuerst nach Tempo, die schnellste oben) mit Datum, Distanz, Zeit in Bewegung, Tempo, Aufstieg,
  Puls, Leistung – nach jeder Spalte sortierbar;
- pro Tour ein-/ausblenden, **„Nur diese zeigen“**, „Alle Touren einblenden“ (erscheint, sobald
  Touren ausgeblendet sind), die ganze Gruppe ausblenden; ausgeblendete Touren fehlen auch im Diagramm;
- ein **Zeitraum**-Regler grenzt Diagramm, Tabelle und Karte auf einen Zeitraum ein;
- **„Abschnitt wählen“**: Anfang (A) und Ende (B) auf der Karte antippen (z. B. Fuß und Gipfel eines
  Anstiegs). Die Tabelle zeigt dann nur diesen Abschnitt: Zeit, Abstand zur Bestzeit, Tempo,
  Anstieg, Puls, Leistung – berechnet aus den vollständigen Dateien;
- Start- und Zielflagge der Strecke auf der Karte; unter „Gespeicherte Abschnitte“ nur Abschnitte,
  die Touren dieser Gruppe auch fahren;
- unter der Karte ein **Diagramm** (Datum gegen Zeit, Tempo, Puls oder Leistung), die Tabelle im
  Abschnitt nach Bestzeit sortiert; jede Tour hat ihre eigene Farbabstufung;
- in der Seitenleiste: Überfahren hebt die Gruppe auf der Karte hervor; ⋮ zum Zeigen, Umbenennen,
  Ausblenden und **Zusammenführen**. Ausgeblendete Gruppen verschwinden aus der Liste („… ausgeblendete
  zeigen“ holt sie zum Einblenden zurück). Zusammengeführte Gruppen (Symbol ⤵, z. B. zwei leicht
  verschiedene Varianten des Arbeitswegs) bleiben darunter getrennte Gruppen: Neue Touren beider
  Varianten landen automatisch in der zusammengeführten Gruppe, die den Namen der Gruppe behält, von der das Zusammenführen ausging; „Zusammenführung aufheben“ trennt
  sie wieder;
- **„Als Favorit speichern“**: Der Abschnitt steht dann in der Seitenleiste und wertet beim Öffnen
  *alle* Touren der Bibliothek aus, die ihn von A nach B fahren – unabhängig von Gruppen;
- **Rennen**: Touren in der Tabelle abhaken (☑) und „Rennen“ – alle starten gleichzeitig auf der
  Karte des Dialogs (2D), mit Rangliste (Abstand zur führenden Tour, Zielzeit), Pause, Spulen und
  Tempo (10×–300×); die Touren bekommen fürs Rennen deutlich verschiedene Farben. Ist ein
  Abschnitt gewählt, läuft das Rennen nur von A nach B. Lange Pausen in
  den Aufzeichnungen (> 30 s) werden auf 2 s verkürzt.

## Simulation (Nachfahren)

Im Detaildialog startet **▶** (Kartenwerkzeuge) die Simulation einer Tour: Die Kamera folgt der
Position von hinten, in 3D, wenn ein Höhenmodell verfügbar ist. Sie beginnt immer mit Luftbild
(falls konfiguriert) und 2× Überhöhung; beim Beenden kehrt die vorherige Ansicht zurück.

- Unten: Abspielen/Pause, Spulen, Tempo (Standard 30×, antippen = schneller), 🎥 **Kamera**
  (Neigung 0–80°, Abstand, in 3D die **Überhöhung** 1–3×; auch per Mausrad/zwei Finger = Abstand,
  rechte Maustaste ziehen/zwei Finger hoch-runter = Neigung; gemerkt in diesem Browser, gilt auch
  fürs Video) und ● **Video erstellen**. Die zwei roten Fähnchen auf der Zeitleiste
  markieren den Teil der Tour fürs Video (ziehen).
- Oben links mit Symbolen: Zeit, Distanz, Höhe, bisheriger Aufstieg, momentane **Steigung** (%),
  Tempo und Puls. Höhe, Puls, Tempo und Steigung sind farbig markiert (blau = niedrig/bergab,
  rot = hoch/steil), jeweils auf der eigenen Spanne der Tour.
- Die Strecke auf der Karte ist nach der gewählten Größe eingefärbt; vor der Position liegt sie
  heller. Unten links läuft ein kleines Profil mit (umschaltbar: Höhe, Puls, Tempo; Achsen mit
  Werten und Distanz). Das Diagramm unter der Karte folgt ebenfalls.
- **Video:** ● spielt den markierten Teil ab und nimmt ihn dabei auf – ein Hinweis bittet, den
  Browser im Vordergrund zu lassen, bis das Video gespeichert ist; das Diagramm (Höhe/Puls/Tempo)
  lässt sich währenddessen umschalten. Jedes gezeichnete Bild wird genau ein Videobild (30 fps,
  1920 × 1080, Handy hochkant gehalten 1080 × 1920 im Hochformat – mit Titel und Datum, Werten und Profil), das Video läuft also flüssig, auch wenn der
  Bildschirm ruckelt. Der Browser kodiert selbst (H.264 als MP4; ohne H.264-Encoder VP9/AV1 in
  MP4) – nichts geht an den Server. Die Länge ergibt sich aus dem Tempo (Hinweis am ●).
- ⛶ schaltet auf Vollbild (mit den Anzeigen). Lange Pausen werden verkürzt; geplante Routen ohne
  Zeitstempel laufen mit geschätzten 15 km/h.

## 3D-Modell und VR (Meta Quest)

Der Knopf **3D/VR** (Würfel) in der Karte öffnet die gefilterten Touren im aktuellen
Kartenausschnitt (die neuesten 60) als Geländemodell in einem neuen Tab, der Knopf in den Details
nur diese Tour (mit laufender Simulation); „Zurück“ schließt den Tab wieder. Gelände und Luftbild
kommen aus denselben Quellen wie die 3D-Karte (online oder lokale PMTiles), die Touren liegen als
Linien gleicher Bildschirmbreite auf dem Gelände (auch bei großen Gebieten und beim Hineinzoomen).
Wie bei der Simulation in den Details zeigt die Ansicht Zeit, Distanz, Höhe, Aufstieg, Steigung,
Tempo und Puls sowie das mitlaufende Profil (Höhe/Puls/Tempo); das Tempo der Wiedergabe ist
umschaltbar (10–300×), ein Regler springt an jede Stelle, ⌖ zeigt nur die gewählte Tour.

- **Am Bildschirm:** ziehen dreht, scrollen/zwei Finger zoomen, Klick auf eine Tour wählt sie (der
  Punkt startet dort).
- **Meta Quest** (Quest-Browser, WebXR): **VR** stellt das Modell vor dich auf Tischhöhe, **Auf den
  Tisch (MR)** zeigt es mit Passthrough im eigenen Zimmer. Steuerung wie in Google Earth VR:
  linker Stick fliegt dorthin, wohin du schaust (schnell hoch über dem Gelände, langsam dicht
  darüber), rechter Stick dreht dich und zoomt die Welt um dich herum. Griff packt das Modell; mit
  beiden Händen größer/kleiner und kippen (um dich herum – so steht die Landschaft auch aufrecht vor
  den Augen). Trigger auf eine Tour wählt sie, A Start/Pause, B nächste Tour, rechten Stick
  drücken: Tempo, X Überhöhung, Y zurücksetzen (halten: Tafel an die andere Hand), linken Stick
  drücken: Diagramm. Die Controller werden angezeigt; eine Hand trägt die Werte mit Profil, die
  andere die Belegung. Eine Tafel mit der anderen Hand greifen und loslassen: sie bleibt im Raum
  stehen; an einer Hand loslassen: dort wieder festmachen.
- **Handy** (Android/Chrome, „Auf den Tisch“): Handy langsam über den Tisch bewegen, bis der grüne
  Ring erscheint, dann tippen – dort steht das Modell (ohne Ring kommt es vor das Handy). Ein Finger
  verschiebt es auf dem Tisch, zwei Finger vergrößern/verkleinern und drehen, ⌖ stellt es neu ab.
- Die Werte- und die Profil-Tafel lassen sich mit dem Finger/der Maus verschieben; der Knopf an
  ihrer Ecke ändert die Größe (gemerkt in diesem Browser, „zurücksetzen“ stellt alles zurück).

Google Earth VR kann keine eigenen Daten laden, deshalb läuft das im Browser (three.js und die
Quest-Controller-Modelle sind vendort unter `app/static/vendor/three/` und `…/webxr-profiles/`).

## Testdaten

Synthetischer Datensatz im `/data`-Layout (deterministisch per Seed):

```bash
uv run python -m tests.synth --out ./data --user admin     # 1000 Tracks, 5000 FIT, 500 POIs
uv run python -m tests.synth --help
```

Enthält neben der Masse gezielt Sonderfälle: Dateien mit mehreren Tracks und Wegpunkten,
geplante Routen ohne Zeitstempel, KML, Locus-Icons, Pendel-Serien, GPX-Exporte von
Garmin-Aktivitäten (Dedup), Pausen, GPS-Höhenrauschen und Syncthing-Artefakte.
