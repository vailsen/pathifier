"""Explorer tiles in Python (docs/ROUTING.md §7.5): port of ``pathifier_explore.js``
(zoom 14, grid traversal between vertices). Same keys as the browser (x * 2^14 + y); shared
test vectors in tests/fixtures/explore_tiles.json."""

import math

EXPLORE_ZOOM = 14
N = 2**EXPLORE_ZOOM


def tile_key(x: int, y: int) -> int:
    return x * N + y


def tile_xy(lon: float, lat: float) -> tuple[float, float]:
    s = math.sin(math.radians(max(-85.05, min(85.05, lat))))
    return (lon + 180) / 360 * N, (0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * N


def tile_bounds(x: int, y: int) -> tuple[float, float, float, float]:
    def lon(tx: float) -> float:
        return tx / N * 360 - 180

    def lat(ty: float) -> float:
        return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * ty / N))))

    return lon(x), lat(y + 1), lon(x + 1), lat(y)


def _traverse(p0: tuple[float, float], p1: tuple[float, float], out: set[int]) -> None:
    x0, y0 = p0
    x1, y1 = p1
    cx, cy = math.floor(x0), math.floor(y0)
    ex, ey = math.floor(x1), math.floor(y1)
    dx, dy = x1 - x0, y1 - y0
    sx = (dx > 0) - (dx < 0)
    sy = (dy > 0) - (dy < 0)
    tdx = abs(1 / dx) if dx else math.inf
    tdy = abs(1 / dy) if dy else math.inf
    tx = ((cx + 1 - x0) if sx > 0 else (x0 - cx)) * tdx if dx else math.inf
    ty = ((cy + 1 - y0) if sy > 0 else (y0 - cy)) * tdy if dy else math.inf
    out.add(tile_key(cx, cy))
    guard = abs(ex - cx) + abs(ey - cy)
    while guard > 0 and (cx != ex or cy != ey):
        if tx < ty:
            cx += sx
            tx += tdx
        else:
            cy += sy
            ty += tdy
        out.add(tile_key(cx, cy))
        guard -= 1


def line_tiles(coords, out: set[int] | None = None) -> set[int]:
    """Every tile a line [(lon, lat), ...] passes through."""
    out = set() if out is None else out
    prev = None
    for c in coords:
        p = tile_xy(c[0], c[1])
        if prev is None:
            out.add(tile_key(math.floor(p[0]), math.floor(p[1])))
        else:
            _traverse(prev, p, out)
        prev = p
    return out


def max_square(tiles: set[int]) -> int:
    """Edge length of the largest square of visited tiles."""
    best = 0
    dp: dict[int, int] = {}
    for k in sorted(tiles, key=lambda k: (k % N, k // N)):
        x, y = divmod(k, N)
        v = 1 + min(dp.get(tile_key(x - 1, y), 0), dp.get(tile_key(x, y - 1), 0),
                    dp.get(tile_key(x - 1, y - 1), 0))  # fmt: skip
        dp[k] = v
        best = max(best, v)
    return best


def square_gaps(tiles: set[int], near: tuple[float, float], radius: int = 12) -> list[int]:
    """Missing tiles that would grow the largest square within ``radius`` tiles of a point
    into the next size: the square (s+1)x(s+1) around the existing best one with the fewest
    gaps (the "Quadrat erweitern" mode)."""
    cx, cy = (math.floor(v) for v in tile_xy(*near))
    best: list[int] | None = None
    near_tiles = {t for t in tiles if abs(t // N - cx) <= radius and abs(t % N - cy) <= radius}
    size = max_square(near_tiles) + 1
    for x0 in range(cx - radius, cx + radius - size + 2):
        for y0 in range(cy - radius, cy + radius - size + 2):
            gaps = [tile_key(x, y) for x in range(x0, x0 + size) for y in range(y0, y0 + size)
                    if tile_key(x, y) not in tiles]  # fmt: skip
            if best is None or len(gaps) < len(best):
                best = gaps
    return best or []
