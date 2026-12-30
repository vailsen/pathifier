"""Downloads: a single file as it is on disk, or a folder as ZIP (with its structure)."""

import asyncio
import os
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import quote

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response
from starlette.background import BackgroundTask

from app.api.common import require_user
from app.api.items import item_file_path, load_item
from app.config import get_settings
from app.db import get_db
from app.i18n import tr
from app.ingest.export import load_track, to_course, to_gpx
from app.ingest.models import ParseError
from app.library import repo
from app.library.access import item_permission, permission_for, under
from app.library.ops import sanitize_name
from app.library.paths import PathError, library_root, normalize_rel


def _attachment(name: str) -> dict[str, str]:
    return {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"}


def _zip_folder(root: Path, folder: str, rel_paths: list[str]) -> str:
    fd, tmp = tempfile.mkstemp(prefix="pathifier-export-", suffix=".zip")
    os.close(fd)
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for rel in rel_paths:
            arcname = rel[len(folder) + 1 :] if folder else rel
            try:
                zf.write(root / rel, arcname)
            except FileNotFoundError:
                continue  # deleted since the last scan
    return tmp


def register(app: FastAPI) -> None:
    register_course(app)

    @app.get("/api/export/file/{file_id}", include_in_schema=False)
    async def export_file(file_id: int) -> FileResponse:
        user = require_user()
        with get_db().connect() as conn:
            f = repo.get_file(conn, file_id)
            if f is not None and f["source"] != "library" and f["owner_id"] != user.id:
                # someone else's Garmin activity: only if it is linked into a shared folder
                perm = any(
                    item_permission(conn, user.id, r[0])
                    for r in conn.execute("SELECT id FROM items WHERE file_id = ?", (file_id,))
                )
            else:
                perm = f and permission_for(conn, user.id, f["owner_id"], f["rel_path"])
        if not f or not perm:
            raise HTTPException(status_code=404, detail=tr("Nicht gefunden"))
        path = get_settings().users_dir / f["owner_name"] / f["source"] / f["rel_path"]
        if not path.is_file():
            raise HTTPException(status_code=404, detail=tr("Datei fehlt"))
        return FileResponse(path, headers=_attachment(PurePosixPath(f["rel_path"]).name))

    @app.get("/api/export/folder", include_in_schema=False)
    async def export_folder(owner: int, path: str = "") -> FileResponse:
        user = require_user()
        try:
            folder = normalize_rel(path)
        except PathError as e:
            raise HTTPException(status_code=400, detail=tr("Ungültiger Pfad")) from e
        with get_db().connect() as conn:
            perm = permission_for(conn, user.id, owner, folder)
            owner_row = conn.execute("SELECT username FROM users WHERE id = ?", (owner,)).fetchone()
            files = [
                r["rel_path"]
                for r in conn.execute(
                    "SELECT rel_path FROM files WHERE owner_id = ? AND source = 'library' "
                    "AND status != 'conflict'",
                    (owner,),
                )
                if under(folder, r["rel_path"])
            ]
        if not perm or owner_row is None:
            raise HTTPException(status_code=404, detail=tr("Nicht gefunden"))
        root = library_root(get_settings(), owner_row["username"])
        tmp = await asyncio.get_running_loop().run_in_executor(
            None, _zip_folder, root, folder, sorted(files)
        )
        name = (PurePosixPath(folder).name or tr("Bibliothek")) + ".zip"
        return FileResponse(
            tmp,
            media_type="application/zip",
            headers=_attachment(name),
            background=BackgroundTask(os.unlink, tmp),
        )


def register_course(app: FastAPI) -> None:
    @app.get("/api/export/course/{item_id}", include_in_schema=False)
    async def export_course(item_id: int) -> Response:
        """A track as Garmin FIT course (for the device's NewFiles folder or Garmin Connect)."""
        user = require_user()
        found = load_item(user, item_id)
        if found is None or found[0]["kind"] != "track":
            raise HTTPException(status_code=404, detail=tr("Nicht gefunden"))
        item = found[0]
        try:
            track = await asyncio.get_running_loop().run_in_executor(
                None, load_track, item_file_path(item), item["idx_in_file"]
            )
            data = to_course(track, item["name"] or "Pathifier", item["type_key"])
        except (ParseError, OSError, ValueError) as e:
            raise HTTPException(status_code=409, detail=tr("Track nicht exportierbar")) from e
        name = sanitize_name((item["name"] or tr("Strecke")) + ".fit")
        return Response(data, media_type="application/octet-stream", headers=_attachment(name))

    @app.get("/api/export/gpx/{item_id}", include_in_schema=False)
    async def export_gpx(item_id: int) -> Response:
        """A track as GPX (with heart rate, cadence and power) - e.g. a Garmin FIT activity."""
        user = require_user()
        found = load_item(user, item_id)
        if found is None or found[0]["kind"] != "track":
            raise HTTPException(status_code=404, detail=tr("Nicht gefunden"))
        item = found[0]
        try:
            track = await asyncio.get_running_loop().run_in_executor(
                None, load_track, item_file_path(item), item["idx_in_file"]
            )
            data = to_gpx(track, item["name"], item["type_key"])
        except (ParseError, OSError, ValueError) as e:
            raise HTTPException(status_code=409, detail=tr("Track nicht exportierbar")) from e
        name = sanitize_name((item["name"] or tr("Strecke")) + ".gpx")
        return Response(data, media_type="application/gpx+xml", headers=_attachment(name))
