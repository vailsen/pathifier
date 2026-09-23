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
  cache/thumbs/<item_id>.webp  # Karten-Screenshots
  cache/streams/<item_id>.bin  # optional: geparste Detail-Streams
  tiles/*.pmtiles              # optionale lokale Basemap/DEM-Extrakte
```

⚠️ `index.sqlite` ist **nicht** vollständig aus den Dateien rekonstruierbar, weil Notizen, Stile, Typen und Ausblendungen nur dort liegen. Sie muss ins Backup (PBS). Für konsistente Sicherungen `sqlite3 .backup` oder `VACUUM INTO` nutzen, nicht die Datei im laufenden Betrieb kopieren.

## 3. Datenmodell (SQLite, Skizze)

```sql
users(id, username, pw_hash, is_admin, map_source, settings_json, created_at)
groups(id, name)
group_members(group_id, user_id)
folder_acl(owner_id, folder_path, group_id, perm)          -- perm: 'r' | 'rw', vererbt

credentials(user_id, service, ciphertext, updated_at)      -- service: 'garmin' | 'immich'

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

styles(owner_id, target_kind, target_ref, icon, color, pattern, hidden)
                                                          -- target_kind: 'folder' | 'file' | 'item'
notes(owner_id, target_kind, target_ref, markdown, updated_at)
smart_folders(id, owner_id, name, icon, filter_json, sort_order)
series(id, owner_id, name, hidden)
series_members(series_id, item_id)
thumbnails(item_id, path, created_at)
jobs(id, kind, user_id, state, progress, message, created_at, finished_at)
```

**Identität von Library-Dateien:** Hash + Pfad als Heuristik.
- Pfad gleich, Hash neu: Die Datei wurde bearbeitet. Die Metadaten bleiben erhalten, die Items werden neu geparst.
- Hash gleich, Pfad neu: Die Datei wurde verschoben. Die Metadaten ziehen mit.
- Beides neu: Die App behandelt sie als neue Datei. ⚠️ Eigene Stile und Notizen gehen dabei verloren.

⚠️ Ordnerstile und ACLs hängen am Ordnerpfad. Benennt jemand einen Ordner **außerhalb** der App um (z. B. am Handy mit Sync), gehen sie verloren. Umbenennungen in der WebUI aktualisieren die Pfade in der DB mit. Das ist die bewusst akzeptierte Konsequenz von „keine Sidecars“.

**Effektiver Stil:** wird beim Indexieren aus der Kaskade Ordner → Unterordner → Datei → Item vorberechnet und bei Stiländerung für den betroffenen Teilbaum neu berechnet.

## 4. Import-Pipeline

1. Datei erkannt (Watcher, Rescan, Upload, ZIP, Garmin-Sync)
2. Hash berechnen → Identität klären (s. o.)
3. Parsen im Process-Pool: `gpxpy` / `fitdecode` / KML
4. Pro Item:
   - Stats berechnen (Höhenmeter mit Glättung, Bewegungszeit mit Geschwindigkeitsschwelle)
   - Geometrie vereinfachen (Douglas-Peucker, ~5–10 m) und quantisieren (1e-5°)
   - Typ über `type_mapping` bestimmen
5. Dedup-Prüfung gegen die andere Quelle
6. Serien-Zuordnung für Garmin (asynchron, Batch)
7. Übersichts-ETag des Users invalidieren

## 5. HTTP-API (Auszug)

| Methode | Pfad | Zweck |
|---|---|---|
| GET | `/api/overview` | Alle sichtbaren Items des Users als kompaktes GeoJSON (Properties: id, type, date, dist, dur, name, color, icon, pattern, hidden, source). Brotli, ETag, Delta per `?since=` |
| GET | `/api/items/{id}` | Volle Geometrie + Streams (Höhe, Puls, Speed, Kadenz, Leistung) für den Detaildialog |
| POST | `/api/items/{id}/thumbnail` | Clientseitig erzeugten Screenshot hochladen |
| GET | `/api/items/{id}/thumbnail` | Gecachter Screenshot |
| GET | `/api/items/{id}/photos` | Immich-Assets im Tourzeitraum (Metadaten) |
| GET | `/api/immich/thumb/{asset}` | Proxy auf Immich-Thumbnail. Der Token bleibt serverseitig |
| GET | `/api/stats` | Aggregationen für Dashboard und Histogramm |
| GET | `/api/export/...` | Datei- bzw. ZIP-Export |
| GET | `/tiles/{name}.pmtiles` | Lokale Extrakte, HTTP-Range-Requests |

Die Zugriffsprüfung (Owner/ACL) erfolgt in **jeder** Route serverseitig.

## 6. Frontend

- **`pathifier-map.js`** (Übersicht): lädt `/api/overview`, cacht in IndexedDB und hält eine GeoJSON-Source.
  - Layer: Tracks je Muster (durchgezogen/gestrichelt/gepunktet), POIs (Symbol-Layer mit Sprite), Heatmap, Immich-Fotos
  - Filter: eine kombinierte `setFilter`-Expression
  - Python → JS nur über kleine Befehle (`setFilter`, `flyTo`, `setStyleMode`, `setTerrain`)
- **`pathifier-detail.js`** (Dialog): Karte + ECharts in einem Modul, Hover-/Brush-Sync lokal. Die Screenshot-Instanz läuft mit `preserveDrawingBuffer: true`.
- **Datums-Slider + Histogramm:** als JS-Komponente, entprellt, wirkt direkt auf die Karte.
- **Responsive:**
  - Desktop: Sidebar links (Baum), Filterleiste oben, Dialog als großes Modal
  - Mobile: Karte im Vollbild, Baum und Filter als Bottom-Sheet, Dialog im Vollbild mit gestapelten Abschnitten, touch-taugliche Slider

## 7. Auth

- Provider-Abstraktion: `LocalAuthProvider` jetzt, `OIDCProvider` bzw. `HeaderAuthProvider` (Authelia `Remote-User`/`Remote-Groups`) später.
- Sessions über NiceGUI `app.storage.user`.
- Admin-Bootstrap über `PATHIFIER_ADMIN_USER` / `PATHIFIER_ADMIN_PASSWORD` beim ersten Start.

## 8. Deployment

- Ein Image (Python-Slim + Wheels), Healthcheck-Endpoint `/healthz`.
- `compose.yaml`: Volume `/data`, Env-Datei mit `PATHIFIER_SECRET_KEY` und Admin-Bootstrap.
- Läuft im Proxmox-LXC mit Docker, extern über Nginx Proxy Manager + Authelia.
- ⚠️ Websocket-Support im NPM-Proxy-Host aktivieren, sonst funktioniert NiceGUI nicht.
- ⚠️ Liegt die Library auf einem NFS-Mount vom NAS, auf UID/GID-Mapping zwischen Container, LXC und NFS achten.
