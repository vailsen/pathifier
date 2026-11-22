"""Small synthetic PMTiles for tests and for trying out the local map without a real extract.

    uv run python -m tests.tiles_fake --out ./data/tiles --bbox 10.2,51.6,11.2,52.1
    uv run python -m tests.tiles_fake --out ./data/tiles --bbox ... --aws-dem   # real terrain

- ``basemap.pmtiles``: vector tiles in the Protomaps schema (earth, forest patches, lakes,
  roads), enough for the generated "light" style to draw something plausible.
- ``terrain.pmtiles``: terrarium-encoded PNG DEM, synthetic hills or (``--aws-dem``) real
  terrain copied from the AWS Terrain Tiles for the bbox.
"""

import argparse
import gzip
import math
import random
import struct
import urllib.request
import zlib
from itertools import pairwise
from pathlib import Path

import numpy as np
import shapely
from pmtiles.tile import Compression, TileType, zxy_to_tileid
from pmtiles.writer import Writer
from shapely import affinity, clip_by_rect
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box

EXTENT = 4096
DEM_SIZE = 256

# ---------------------------------------------------------------- tile math


def lonlat_to_tile(lon: float, lat: float, z: int) -> tuple[float, float]:
    n = 2**z
    x = (lon + 180) / 360 * n
    y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n
    return x, y


def tile_to_lonlat(x: float, y: float, z: int) -> tuple[float, float]:
    n = 2**z
    lon = x / n * 360 - 180
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))
    return lon, lat


def tiles_in(bbox: tuple[float, float, float, float], z: int) -> list[tuple[int, int]]:
    x0, y1 = lonlat_to_tile(bbox[0], bbox[1], z)
    x1, y0 = lonlat_to_tile(bbox[2], bbox[3], z)
    return [(x, y) for x in range(int(x0), int(x1) + 1) for y in range(int(y0), int(y1) + 1)]


# ---------------------------------------------------------------- MVT encoding


def _varint(v: int) -> bytes:
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _field(num: int, wire: int, payload: bytes) -> bytes:
    key = _varint((num << 3) | wire)
    if wire == 2:
        return key + _varint(len(payload)) + payload
    return key + payload


def _zz(v: int) -> int:
    return (v << 1) ^ (v >> 31)


def _encode_geometry(geom, kind: str) -> list[int]:
    cmds: list[int] = []
    cursor = [0, 0]

    def line(coords, close: bool) -> None:
        pts = [(round(x), round(y)) for x, y in coords]
        if close:
            pts = pts[:-1]
        dedup = [pts[0]] + [p for i, p in enumerate(pts[1:], 1) if p != pts[i - 1]]
        if len(dedup) < (3 if close else 2):
            return
        cmds.append(1 | (1 << 3))
        cmds.extend([_zz(dedup[0][0] - cursor[0]), _zz(dedup[0][1] - cursor[1])])
        cursor[:] = dedup[0]
        cmds.append(2 | ((len(dedup) - 1) << 3))
        for x, y in dedup[1:]:
            cmds.extend([_zz(x - cursor[0]), _zz(y - cursor[1])])
            cursor[:] = [x, y]
        if close:
            cmds.append(7 | (1 << 3))

    def ring(coords, exterior: bool) -> None:
        pts = list(coords)
        area = sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in pairwise(pts))
        # MVT: exterior rings have positive area in tile coordinates (y down)
        if (area > 0) != exterior:
            pts = pts[::-1]
        line(pts, True)

    wanted = Polygon if kind == "polygon" else LineString
    parts = [g for g in getattr(geom, "geoms", [geom]) if isinstance(g, wanted)]
    for g in parts:
        if kind == "polygon":
            ring(g.exterior.coords, True)
            for hole in g.interiors:
                ring(hole.coords, False)
        else:
            line(g.coords, False)
    return cmds


def encode_tile(layers: dict[str, list[tuple[object, dict[str, str]]]]) -> bytes:
    out = b""
    for name, features in layers.items():
        keys: list[str] = []
        values: list[str] = []
        body = _field(15, 0, _varint(2)) + _field(1, 2, name.encode())
        for geom, props in features:
            if geom.is_empty:
                continue
            kind = "polygon" if isinstance(geom, Polygon | MultiPolygon) else "line"
            cmds = _encode_geometry(geom, kind)
            if not cmds:
                continue
            tags = []
            for k, v in props.items():
                if k not in keys:
                    keys.append(k)
                if v not in values:
                    values.append(v)
                tags += [keys.index(k), values.index(v)]
            feat = _field(2, 2, b"".join(_varint(t) for t in tags))
            feat += _field(3, 0, _varint(3 if kind == "polygon" else 2))
            feat += _field(4, 2, b"".join(_varint(c) for c in cmds))
            body += _field(2, 2, feat)
        body += b"".join(_field(3, 2, k.encode()) for k in keys)
        body += b"".join(_field(4, 2, _field(1, 2, v.encode())) for v in values)
        body += _field(5, 0, _varint(EXTENT))
        out += _field(3, 2, body)
    return out


# ---------------------------------------------------------------- synthetic world


def synthetic_world(bbox: tuple[float, float, float, float], seed: int = 7) -> dict[str, list]:
    """Forests, lakes and a road network in lon/lat, deterministic per seed."""
    rnd = random.Random(seed)
    w, s, e, n = bbox
    dx, dy = e - w, n - s
    forests = [
        affinity.scale(Point(rnd.uniform(w, e), rnd.uniform(s, n)).buffer(1, 12),
                       rnd.uniform(0.01, 0.06) * dx, rnd.uniform(0.01, 0.05) * dy)
        for _ in range(60)
    ]  # fmt: skip
    lakes = [
        affinity.scale(Point(rnd.uniform(w, e), rnd.uniform(s, n)).buffer(1, 16),
                       rnd.uniform(0.004, 0.015) * dx, rnd.uniform(0.003, 0.01) * dy)
        for _ in range(12)
    ]  # fmt: skip

    def wiggly(p0: tuple[float, float], p1: tuple[float, float], steps: int = 24) -> LineString:
        pts = []
        for i in range(steps + 1):
            f = i / steps
            j = 0 if i in (0, steps) else rnd.uniform(-0.004, 0.004)
            pts.append((p0[0] + (p1[0] - p0[0]) * f + j * dx, p0[1] + (p1[1] - p0[1]) * f + j * dy))
        return LineString(pts)

    majors = [wiggly((w, s + dy * f), (e, s + dy * (f + rnd.uniform(-0.1, 0.1))))
              for f in (0.2, 0.55, 0.85)]  # fmt: skip
    majors += [
        wiggly((w + dx * f, s), (w + dx * (f + rnd.uniform(-0.1, 0.1)), n)) for f in (0.3, 0.7)
    ]
    minors = [wiggly((w, s + dy * f), (e, s + dy * f), 40) for f in [i / 14 for i in range(1, 14)]]
    minors += [wiggly((w + dx * f, s), (w + dx * f, n), 40) for f in [i / 14 for i in range(1, 14)]]
    return {
        "forests": forests, "lakes": lakes, "majors": majors, "minors": minors,
    }  # fmt: skip


def _to_tile(geom, z: int, x: int, y: int):
    """lon/lat geometry -> tile pixel coordinates (0..EXTENT), clipped with a small buffer."""

    def project(coords: np.ndarray) -> np.ndarray:  # (n, 2) lon/lat -> tile pixels
        out = np.array([lonlat_to_tile(lo, la, z) for lo, la in coords], dtype=float).reshape(-1, 2)
        return np.column_stack(((out[:, 0] - x) * EXTENT, (out[:, 1] - y) * EXTENT))

    return clip_by_rect(shapely.transform(geom, project), -64, -64, EXTENT + 64, EXTENT + 64)


def basemap_tile(world: dict[str, list], z: int, x: int, y: int) -> bytes:
    w, n = tile_to_lonlat(x, y, z)
    e, s = tile_to_lonlat(x + 1, y + 1, z)
    area = box(w, s, e, n)
    pick = lambda geoms: [g for g in geoms if g.intersects(area)]  # noqa: E731
    layers: dict[str, list] = {
        "earth": [(box(-64, -64, EXTENT + 64, EXTENT + 64), {"kind": "earth"})],
        "landuse": [(_to_tile(g, z, x, y), {"kind": "forest"}) for g in pick(world["forests"])],
        "water": [(_to_tile(g, z, x, y), {"kind": "lake"}) for g in pick(world["lakes"])],
        "roads": [(_to_tile(g, z, x, y), {"kind": "major_road"}) for g in pick(world["majors"])],
    }
    if z >= 11:
        layers["roads"] += [
            (_to_tile(g, z, x, y), {"kind": "minor_road"}) for g in pick(world["minors"])
        ]
    return encode_tile(layers)


# ---------------------------------------------------------------- DEM


def png_rgb(width: int, height: int, pixels: bytes) -> bytes:
    rows = b"".join(b"\x00" + pixels[y * width * 3 : (y + 1) * width * 3] for y in range(height))

    def chunk(kind: bytes, data: bytes) -> bytes:
        crc = struct.pack(">I", zlib.crc32(kind + data))
        return struct.pack(">I", len(data)) + kind + data + crc

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b"")
    )  # fmt: skip


def elevation(lon: float, lat: float) -> float:
    """Rolling hills: 200–1100 m."""
    return (
        600 + 300 * math.sin(lon * 9.1) * math.cos(lat * 7.3)
        + 180 * math.sin(lon * 23 + lat * 11) + 60 * math.cos(lon * 61 - lat * 47)
    )  # fmt: skip


def terrarium_tile(z: int, x: int, y: int) -> bytes:
    px = bytearray()
    for j in range(DEM_SIZE):
        for i in range(DEM_SIZE):
            lon, lat = tile_to_lonlat(x + (i + 0.5) / DEM_SIZE, y + (j + 0.5) / DEM_SIZE, z)
            v = elevation(lon, lat) + 32768
            px += bytes((int(v // 256), int(v) % 256, int((v - math.floor(v)) * 256)))
    return png_rgb(DEM_SIZE, DEM_SIZE, bytes(px))


IMAGERY_SIZE = 128


def imagery_tile(z: int, x: int, y: int) -> bytes:
    """Fake aerial photo: forest green on hills, meadow in valleys, a field pattern."""
    px = bytearray()
    for j in range(IMAGERY_SIZE):
        for i in range(IMAGERY_SIZE):
            lon, lat = tile_to_lonlat(x + (i + 0.5) / IMAGERY_SIZE, y + (j + 0.5) / IMAGERY_SIZE, z)
            h = (elevation(lon, lat) - 200) / 900
            field = 18 if (int(lon * 400) + int(lat * 600)) % 2 else 0
            px += bytes((int(70 + 60 * (1 - h)) + field, int(95 + 50 * (1 - h)), int(45 + 20 * h)))
    return png_rgb(IMAGERY_SIZE, IMAGERY_SIZE, bytes(px))


# ---------------------------------------------------------------- writing


def write_pmtiles(path: Path, tiles: dict[tuple[int, int, int], bytes], *, tile_type: TileType,
                  compression: Compression, bbox, metadata: dict) -> None:  # fmt: skip
    path.parent.mkdir(parents=True, exist_ok=True)
    zooms = [z for z, _, _ in tiles]
    with path.open("wb") as f:
        writer = Writer(f)
        for (z, x, y), data in sorted(tiles.items(), key=lambda kv: zxy_to_tileid(*kv[0])):
            writer.write_tile(zxy_to_tileid(z, x, y), data)
        writer.finalize(
            {
                "tile_type": tile_type, "tile_compression": compression,
                "min_zoom": min(zooms), "max_zoom": max(zooms),
                "min_lon_e7": int(bbox[0] * 1e7), "min_lat_e7": int(bbox[1] * 1e7),
                "max_lon_e7": int(bbox[2] * 1e7), "max_lat_e7": int(bbox[3] * 1e7),
                "center_zoom": min(max(zooms), 10),
                "center_lon_e7": int((bbox[0] + bbox[2]) / 2 * 1e7),
                "center_lat_e7": int((bbox[1] + bbox[3]) / 2 * 1e7),
            },
            metadata,
        )  # fmt: skip


def make_basemap(path: Path, bbox, maxzoom: int = 12) -> None:
    world = synthetic_world(bbox)
    tiles = {
        (z, x, y): gzip.compress(basemap_tile(world, z, x, y), mtime=0)
        for z in range(maxzoom + 1)
        for x, y in tiles_in(bbox, z)
    }
    # all layers of the Protomaps schema (the style references them); some stay empty
    names = ["earth", "landcover", "landuse", "water", "roads", "buildings", "boundaries"]
    names += ["places", "pois", "transit", "natural"]
    layers = [{"id": name, "fields": {"kind": "String"}} for name in names]
    write_pmtiles(path, tiles, tile_type=TileType.MVT, compression=Compression.GZIP, bbox=bbox,
                  metadata={"name": "Pathifier test basemap", "vector_layers": layers,
                            "attribution": "synthetisch"})  # fmt: skip


def make_terrain(path: Path, bbox, maxzoom: int = 10, aws: bool = False) -> None:
    tiles = {}
    for z in range(maxzoom + 1):
        for x, y in tiles_in(bbox, z):
            if aws:
                url = f"https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"
                with urllib.request.urlopen(url, timeout=30) as r:
                    tiles[(z, x, y)] = r.read()
            else:
                tiles[(z, x, y)] = terrarium_tile(z, x, y)
    write_pmtiles(path, tiles, tile_type=TileType.PNG, compression=Compression.NONE, bbox=bbox,
                  metadata={"name": "Pathifier test terrain", "encoding": "terrarium",
                            "tileSize": DEM_SIZE})  # fmt: skip


def make_imagery(path: Path, bbox, maxzoom: int = 10) -> None:
    tiles = {(z, x, y): imagery_tile(z, x, y)
             for z in range(maxzoom + 1) for x, y in tiles_in(bbox, z)}  # fmt: skip
    write_pmtiles(
        path,
        tiles,
        tile_type=TileType.PNG,
        compression=Compression.NONE,
        bbox=bbox,
        metadata={"name": "Pathifier test imagery"},
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--bbox", default="10.2,51.6,11.2,52.1")
    parser.add_argument("--maxzoom", type=int, default=12)
    parser.add_argument("--dem-maxzoom", type=int, default=10)
    parser.add_argument("--aws-dem", action="store_true")
    args = parser.parse_args()
    bbox = tuple(float(v) for v in args.bbox.split(","))
    make_basemap(args.out / "basemap.pmtiles", bbox, args.maxzoom)
    make_terrain(args.out / "terrain.pmtiles", bbox, args.dem_maxzoom, args.aws_dem)
    make_imagery(args.out / "satellite.pmtiles", bbox, args.dem_maxzoom)
    for f in ("basemap.pmtiles", "terrain.pmtiles", "satellite.pmtiles"):
        print(f, (args.out / f).stat().st_size // 1024, "KB")


if __name__ == "__main__":
    main()
