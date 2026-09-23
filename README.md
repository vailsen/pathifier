# Pathifier

> All your tracks, one map – selbstgehosteter Webdienst für GPX-Tracks, Garmin-FIT-Aktivitäten und POIs.

Stand: **Phase 0 (Fundament)** – Login, Benutzerverwaltung, Theme, responsives Grundgerüst.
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

## Docker

```bash
cp .env.example .env               # Schlüssel und Admin eintragen
docker compose up --build
```

Healthcheck: `GET /healthz`. Im Nginx Proxy Manager Websocket-Support aktivieren.
Der Container läuft als UID/GID 1000 (Build-Args `UID`/`GID` oder `user:` in `compose.yaml`
an den Besitzer von `./data` anpassen, wichtig bei NFS).

## Testdaten

Synthetischer Datensatz im `/data`-Layout (deterministisch per Seed):

```bash
uv run python -m tests.synth --out ./data --user admin     # 1000 Tracks, 5000 FIT, 500 POIs
uv run python -m tests.synth --help
```

Enthält neben der Masse gezielt Sonderfälle: Dateien mit mehreren Tracks und Wegpunkten,
geplante Routen ohne Zeitstempel, KML, Locus-Icons, Pendel-Serien, GPX-Exporte von
Garmin-Aktivitäten (Dedup), Pausen, GPS-Höhenrauschen und Syncthing-Artefakte.
