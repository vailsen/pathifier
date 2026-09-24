# Pathifier – Sichern und Wiederherstellen

## Was gesichert werden muss

| Was | Wo | Warum |
|---|---|---|
| **Datenbank** | `$PATHIFIER_DATA_DIR/index.sqlite` | Notizen, Stile, Ausblendungen, Typen, Freigaben, Gruppen, Smart Folders, Konten, verschlüsselte Garmin-/Immich-Tokens. **Nicht** aus den Dateien rekonstruierbar. |
| **Bibliotheken** | `$PATHIFIER_DATA_DIR/users/<user>/library/` | Die Tracks selbst (die Wahrheit für Geometrien). Liegen sie per Syncthing auch auf anderen Geräten, ist das trotzdem kein Backup (Löschungen synchronisieren mit). |
| **Garmin-Aktivitäten** | `$PATHIFIER_DATA_DIR/users/<user>/garmin/` | Lassen sich zwar neu von Garmin laden, der Erstsync dauert aber lange und hängt an der inoffiziellen API. |
| **`PATHIFIER_SECRET_KEY`** | `.env` bzw. Compose-Datei | Ohne ihn sind die gespeicherten Garmin- und Immich-Tokens unlesbar (Neu-Verbinden nötig) und alle Sitzungen ungültig. **Getrennt** vom Daten-Backup aufbewahren, z. B. im Passwort-Manager. |

Nicht nötig: `cache/` (Karten-Screenshots, wird neu erzeugt), `backups/` außerhalb der
Rotation, `tiles/` (lässt sich neu herunterladen – bei großen Extrakten trotzdem praktisch).

## Die Datenbank konsistent sichern

SQLite läuft im WAL-Modus: Die Datei `index.sqlite` allein ist im laufenden Betrieb **nicht**
vollständig (ein Teil steckt in `index.sqlite-wal`), und eine Dateikopie während eines
Schreibvorgangs kann kaputt sein. Deshalb nie die Datei im laufenden Betrieb kopieren.

**Pathifier erledigt das selbst:** Einmal täglich (`PATHIFIER_BACKUP_INTERVAL`, Sekunden)
schreibt es über die Online-Backup-API von SQLite eine geprüfte, in sich geschlossene Kopie
nach `$PATHIFIER_DATA_DIR/backups/index-JJJJMMTT-HHMMSS.sqlite` und behält die neuesten
`PATHIFIER_BACKUP_KEEP` (Standard 7). Anderes Ziel: `PATHIFIER_BACKUP_DIR`. Unter
**System** (Admin) steht die letzte Sicherung; dort gibt es auch „Jetzt sichern“.

Von Hand, z. B. direkt vor einem Update:

```bash
docker compose exec pathifier python -m app.backup              # nach /data/backups
docker compose exec pathifier python -m app.backup --dest /data/backups/vor-update --keep 1
```

Ohne Pathifier geht dasselbe mit dem SQLite-Werkzeug:
`sqlite3 /data/index.sqlite ".backup /data/backups/manuell.sqlite"` oder
`sqlite3 /data/index.sqlite "VACUUM INTO '/data/backups/manuell.sqlite'"`.

## Mit Proxmox Backup Server

Das Volume `/data` (bzw. den LXC) wie gewohnt mit PBS sichern. Weil Pathifier täglich eine
konsistente Kopie nach `/data/backups/` legt, enthält jedes PBS-Backup mindestens eine
garantiert brauchbare Datenbank – auch wenn die Live-Datei im Snapshot mitten in einem
Schreibvorgang erwischt wurde. Den Backup-Zeitpunkt von PBS am besten ein bis zwei Stunden
nach Pathifiers Sicherung legen (die erste läuft eine Minute nach dem Start, danach im
Abstand von `PATHIFIER_BACKUP_INTERVAL`).

Liegen die Bibliotheken auf einem NFS-Share vom NAS, werden sie dort gesichert; dann reicht
auf dem LXC das Backup von `index.sqlite`, `backups/` und der Compose-Konfiguration.

## Wiederherstellen

1. Pathifier stoppen: `docker compose stop pathifier`
2. Die gewünschte Kopie an die Stelle der Datenbank legen und die WAL-Reste entfernen:
   ```bash
   cp /data/backups/index-20260924-031500.sqlite /data/index.sqlite
   rm -f /data/index.sqlite-wal /data/index.sqlite-shm
   ```
3. Denselben `PATHIFIER_SECRET_KEY` wie vorher setzen.
4. Starten: `docker compose start pathifier`. Pathifier wendet fehlende Migrationen an und
   gleicht den Index beim ersten Scan mit den Dateien ab. Dateien, die nach der Sicherung
   dazukamen, erscheinen wieder; Notizen/Stile aus der Zeit danach fehlen.

Eine Kopie prüfen (ohne sie einzuspielen):

```bash
sqlite3 /data/backups/index-20260924-031500.sqlite "PRAGMA integrity_check"   # -> ok
```

## Checkliste

- [ ] `PATHIFIER_SECRET_KEY` getrennt aufbewahrt
- [ ] PBS (oder anderes Backup) sichert `/data` inklusive `backups/`
- [ ] Unter **System** ist die letzte Sicherung jünger als ein Tag
- [ ] Einmal eine Wiederherstellung auf einer Test-Instanz ausprobiert
