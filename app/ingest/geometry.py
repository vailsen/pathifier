import numpy as np
from shapely import LineString

EARTH_RADIUS_M = 6_371_008.8


def haversine(lat1: np.ndarray, lon1: np.ndarray, lat2: np.ndarray, lon2: np.ndarray) -> np.ndarray:
    p1, p2 = np.radians(lat1), np.radians(lat2)
    dp, dl = p2 - p1, np.radians(lon2 - lon1)
    a = np.sin(dp / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_M * np.arcsin(np.sqrt(np.clip(a, 0, 1)))


def step_distances(lat: np.ndarray, lon: np.ndarray, segment_starts: list[int]) -> np.ndarray:
    """Distance from point i-1 to i (length n-1); 0 across segment breaks."""
    d = haversine(lat[:-1], lon[:-1], lat[1:], lon[1:])
    for start in segment_starts:
        if start > 0:
            d[start - 1] = 0.0
    return d


def simplify(lat: np.ndarray, lon: np.ndarray, tolerance_m: float) -> tuple[np.ndarray, np.ndarray]:
    """Douglas-Peucker in a local equirectangular projection (metres)."""
    if len(lat) < 3:
        return lat, lon
    lat0 = np.radians(float(np.mean(lat)))
    x = np.radians(lon) * np.cos(lat0) * EARTH_RADIUS_M
    y = np.radians(lat) * EARTH_RADIUS_M
    coords = np.asarray(
        LineString(np.column_stack([x, y])).simplify(tolerance_m, preserve_topology=False).coords
    )
    if len(coords) < 2:
        return lat[[0, -1]], lon[[0, -1]]
    return (
        np.degrees(coords[:, 1] / EARTH_RADIUS_M),
        np.degrees(coords[:, 0] / (np.cos(lat0) * EARTH_RADIUS_M)),
    )


def encode_polyline(lat: np.ndarray, lon: np.ndarray, precision: int = 5) -> str:
    """Google encoded polyline; quantizes to 10^-precision degrees (1e-5 ≈ 1 m)."""
    factor = 10**precision
    q = np.column_stack([np.round(lat * factor), np.round(lon * factor)]).astype(np.int64)
    deltas = np.diff(q, axis=0, prepend=[[0, 0]]).ravel()
    out: list[str] = []
    for value in deltas.tolist():
        v = ~(value << 1) if value < 0 else value << 1
        while v >= 0x20:
            out.append(chr((0x20 | (v & 0x1F)) + 63))
            v >>= 5
        out.append(chr(v + 63))
    return "".join(out)


def decode_polyline(encoded: str, precision: int = 5) -> list[tuple[float, float]]:
    values, shift, result = [], 0, 0
    for ch in encoded:
        b = ord(ch) - 63
        result |= (b & 0x1F) << shift
        shift += 5
        if b < 0x20:
            values.append(~(result >> 1) if result & 1 else result >> 1)
            shift = result = 0
    factor = 10**precision
    lat = lon = 0
    points = []
    for i in range(0, len(values) - 1, 2):
        lat += values[i]
        lon += values[i + 1]
        points.append((lat / factor, lon / factor))
    return points
