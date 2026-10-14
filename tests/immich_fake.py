"""A fake Immich server: for tests (``httpx.MockTransport``) and for trying the UI locally.

Local use (photos along the tracks of an existing Pathifier data dir):

    uv run python -m tests.immich_fake --data ./data --user admin --port 2283

then connect in Pathifier with address ``http://localhost:2283`` and key ``fake-key``.
"""

import argparse
import colorsys
import json
import random
import re
import struct
import uuid
import zlib
from dataclasses import dataclass, field
from datetime import UTC, datetime

import httpx

KEY = "fake-key"


def png(width: int, height: int, hue: float) -> bytes:
    """A small gradient PNG (no imaging library needed)."""
    rows = []
    for y in range(height):
        r, g, b = colorsys.hsv_to_rgb(hue, 0.45, 0.55 + 0.4 * (1 - y / height))
        rows.append(b"\x00" + bytes([int(r * 255), int(g * 255), int(b * 255)]) * width)

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(b"".join(rows), 6)) + chunk(b"IEND", b"")
    )  # fmt: skip


PLAYBACK = ["video", "playback"]
VIDEO = b"\x00\x00\x00\x18ftypmp42" + bytes(range(256)) * 4  # not a real film


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass
class FakeAsset:
    id: str
    taken_at: float
    lat: float | None
    lon: float | None
    type: str = "IMAGE"
    name: str = "IMG.jpg"
    updated_at: float = 0.0
    trashed: bool = False
    visibility: str = "timeline"
    tags: tuple[str, ...] = ()  # what is "in" the photo, for the smart (CLIP) search

    def json(self) -> dict:
        return {
            "id": self.id, "type": self.type, "originalFileName": self.name,
            "fileCreatedAt": iso(self.taken_at), "updatedAt": iso(self.updated_at),
            "isTrashed": self.trashed, "visibility": self.visibility,
            "exifInfo": {"latitude": self.lat, "longitude": self.lon},
        }  # fmt: skip


@dataclass
class FakeImmich:
    assets: dict[str, FakeAsset] = field(default_factory=dict)
    key: str = KEY
    clock: float = 1_700_000_000.0
    searches: list[dict] = field(default_factory=list)
    page_size: int | None = None  # forces small pages in tests
    smart_disabled: bool = False  # Immich without machine learning
    readonly: bool = False  # an API key without asset.update
    updates: list[tuple[str, float, float]] = field(default_factory=list)  # (id, lat, lon) PUTs
    ranges: list[tuple[int, int]] = field(default_factory=list)  # video byte ranges asked for

    def add(self, taken_at: float, lat: float | None, lon: float | None, **kw: object) -> FakeAsset:
        self.clock += 1
        asset = FakeAsset(str(uuid.uuid4()), taken_at, lat, lon, updated_at=self.clock)
        for k, v in kw.items():
            setattr(asset, k, v)
        self.assets[asset.id] = asset
        return asset

    def touch(self, asset: FakeAsset, **changes: object) -> None:
        self.clock += 1
        for k, v in changes.items():
            setattr(asset, k, v)
        asset.updated_at = self.clock

    # ------------------------------------------------------------ HTTP

    def handle(self, method: str, path: str, query: dict, headers: dict, body: bytes):
        """-> (status, content type, body)"""
        if headers.get("x-api-key") != self.key:
            return 401, "application/json", b'{"message":"Invalid API key"}'
        if method == "GET" and path == "/api/users/me":
            return 200, "application/json", b'{"name":"Anna","email":"anna@example.org"}'
        if method == "POST" and path == "/api/search/metadata":
            return self._search(json.loads(body or b"{}"))
        if method == "POST" and path == "/api/search/smart":
            return self._smart(json.loads(body or b"{}"))
        parts = path.strip("/").split("/")
        if len(parts) == 3 and parts[:2] == ["api", "assets"]:
            asset = self.assets.get(parts[2])
            if asset is None:
                return 404, "application/json", b'{"message":"Not found"}'
            if method == "PUT":
                if self.readonly:
                    return 403, "application/json", b'{"message":"Missing permission"}'
                change = json.loads(body or b"{}")
                lat, lon = change.get("latitude"), change.get("longitude")
                if lat is not None and lon is not None:
                    self.touch(asset, lat=lat, lon=lon)
                    self.updates.append((asset.id, lat, lon))
                return 200, "application/json", json.dumps(asset.json()).encode()
            if method == "GET":
                return 200, "application/json", json.dumps(asset.json()).encode()
        if method == "GET" and parts[:2] == ["api", "assets"] and parts[3:] == PLAYBACK:
            asset = self.assets.get(parts[2])
            if asset is None or asset.type != "VIDEO":
                return 404, "application/json", b'{"message":"Not found"}'
            if m := re.fullmatch(r"bytes=(\d+)-(\d*)", headers.get("range", "")):
                first = int(m[1])
                last = min(int(m[2]) if m[2] else len(VIDEO) - 1, len(VIDEO) - 1)
                self.ranges.append((first, last))
                return 206, "video/mp4", VIDEO[first : last + 1], {
                    "content-range": f"bytes {first}-{last}/{len(VIDEO)}",
                }  # fmt: skip
            return 200, "video/mp4", VIDEO
        if method == "GET" and len(parts) == 4 and parts[:2] == ["api", "assets"]:
            asset = self.assets.get(parts[2])
            if asset is None:
                return 404, "application/json", b'{"message":"Not found"}'
            hue = int(asset.id[:6], 16) / 0xFFFFFF
            if parts[3] == "thumbnail":
                size = (250, 188) if query.get("size", "thumbnail") == "thumbnail" else (960, 720)
                return 200, "image/png", png(*size, hue)
            if parts[3] == "original":
                return 200, "image/png", png(1600, 1200, hue)
        return 404, "application/json", b'{"message":"Not found"}'

    def _search(self, body: dict):
        self.searches.append(body)
        items = sorted(self.assets.values(), key=lambda a: a.taken_at, reverse=True)
        if not body.get("withDeleted"):
            items = [a for a in items if not a.trashed]
        if after := body.get("updatedAfter"):
            ts = datetime.fromisoformat(after.replace("Z", "+00:00")).timestamp()
            items = [a for a in items if a.updated_at > ts]
        size = min(int(body.get("size", 250)), self.page_size or 1000)
        page = int(body.get("page", 1))
        chunk = items[(page - 1) * size : page * size]
        next_page = str(page + 1) if page * size < len(items) else None
        items_json = [a.json() for a in chunk]
        result = {"assets": {"count": len(chunk), "items": items_json, "nextPage": next_page}}
        return 200, "application/json", json.dumps(result).encode()

    def _smart(self, body: dict):
        """Like CLIP: everything ranked, the photos showing the query first."""
        self.searches.append({"smart": body})
        if self.smart_disabled:
            return 400, "application/json", b'{"message":"Smart search is not enabled"}'
        words = str(body.get("query", "")).lower().split()
        live = [a for a in self.assets.values() if not a.trashed]
        ranked = sorted(live, key=lambda a: (not any(w in a.tags for w in words), -a.taken_at))
        size, page = int(body.get("size", 100)), int(body.get("page", 1))
        chunk = ranked[(page - 1) * size : page * size]
        next_page = str(page + 1) if page * size < len(ranked) else None
        result = {"assets": {"count": len(chunk), "items": [a.json() for a in chunk],
                             "nextPage": next_page}}  # fmt: skip
        return 200, "application/json", json.dumps(result).encode()

    def transport(self) -> httpx.MockTransport:
        def handler(request: httpx.Request) -> httpx.Response:
            status, ctype, data, *extra = self.handle(
                request.method, request.url.path, dict(request.url.params),
                dict(request.headers), request.content,
            )  # fmt: skip
            headers = {"content-type": ctype, **(extra[0] if extra else {})}
            return httpx.Response(status, headers=headers, content=data)

        return httpx.MockTransport(handler)


# ---------------------------------------------------------------- local server


def photos_along_tracks(data_dir: str, username: str, seed: int = 1) -> FakeImmich:
    """2–8 photos on most tracks of the user, some without GPS."""
    import os

    from app.config import load_settings
    from app.db import Database
    from app.ingest.geometry import decode_polyline

    settings = load_settings({**os.environ, "PATHIFIER_DATA_DIR": data_dir})
    db = Database(settings.db_path)
    rnd = random.Random(seed)
    fake = FakeImmich()
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT i.start_time, COALESCE(i.end_time, i.start_time + i.duration_s), "
            "i.geom_overview FROM items i JOIN users u ON u.id = i.owner_id "
            "WHERE u.username = ? AND i.kind = 'track' AND i.start_time IS NOT NULL "
            "AND i.geom_overview IS NOT NULL",
            (username,),
        ).fetchall()
    for start, end, geom in rows:
        if rnd.random() < 0.3:
            continue
        points = decode_polyline(geom)
        if rnd.random() < 0.15:  # camera photos located by hand: all at one spot near the start
            spot_lat, spot_lon = points[0][0] + 0.003, points[0][1] - 0.002
            for k in range(rnd.randint(2, 5)):
                f = (k + 0.5) / 5
                fake.add(start + f * max(0.0, (end or start) - start), spot_lat, spot_lon,
                         name=f"DSC_{rnd.randint(1000, 9999)}.jpg",
                         tags=(rnd.choice(("gipfel", "see", "wald")),))  # fmt: skip
        for _ in range(rnd.randint(2, 8)):
            f = rnd.random()
            lat, lon = points[min(len(points) - 1, int(f * len(points)))]
            located = rnd.random() > 0.15
            fake.add(
                start + f * max(0.0, (end or start) - start),
                lat if located else None, lon if located else None,
                type="VIDEO" if rnd.random() < 0.05 else "IMAGE",
                name=f"IMG_{rnd.randint(1000, 9999)}.jpg",
                tags=(rnd.choice(("schnee", "see", "gipfel", "wald", "hund", "sonnenuntergang")),),
            )  # fmt: skip
    return fake


def main() -> None:
    import uvicorn
    from starlette.applications import Starlette
    from starlette.requests import Request
    from starlette.responses import Response
    from starlette.routing import Route

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", default="./data")
    parser.add_argument("--user", default="admin")
    parser.add_argument("--port", type=int, default=2283)
    args = parser.parse_args()
    fake = photos_along_tracks(args.data, args.user)
    print(f"{len(fake.assets)} fake photos; key: {KEY}")

    async def endpoint(request: Request) -> Response:
        status, ctype, data, *extra = fake.handle(
            request.method, request.url.path, dict(request.query_params),
            dict(request.headers), await request.body(),
        )  # fmt: skip
        return Response(data, status_code=status, media_type=ctype,
                        headers=extra[0] if extra else None)  # fmt: skip

    app = Starlette(routes=[Route("/{path:path}", endpoint, methods=["GET", "POST", "PUT"])])
    uvicorn.run(app, host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
