"""Parser output: plain data + numpy arrays, so it pickles cheaply out of worker processes."""

from dataclasses import dataclass, field

import numpy as np


@dataclass
class ParsedTrack:
    name: str | None
    description: str | None
    raw_type: str | None
    lat: np.ndarray  # float64 degrees
    lon: np.ndarray
    ele: np.ndarray  # metres, NaN where missing
    time: np.ndarray  # unix seconds, NaN where missing
    hr: np.ndarray  # NaN where missing
    cadence: np.ndarray
    power: np.ndarray
    segment_starts: list[int] = field(default_factory=lambda: [0])
    # device totals (FIT session) that beat values computed from the points, keyed like
    # ItemRecord fields: distance_m, duration_s, moving_s, ascent_m, calories, hr_avg, ...
    overrides: dict[str, float] = field(default_factory=dict)
    # True for what the file itself marks as planned (GPX <rte>, FIT course); None: decided
    # from the points (see stats.is_recorded)
    planned: bool | None = None

    kind = "track"

    def __len__(self) -> int:
        return len(self.lat)


@dataclass
class ParsedPoi:
    name: str | None
    description: str | None
    raw_type: str | None
    raw_icon: str | None
    lat: float
    lon: float
    ele: float | None
    time: float | None

    kind = "poi"


ParsedItem = ParsedTrack | ParsedPoi


class ParseError(ValueError):
    """The file is not a readable track/POI file; message is shown in the UI."""


def track_from_points(
    name: str | None,
    description: str | None,
    raw_type: str | None,
    segments: list[list[tuple[float, ...]]],
) -> ParsedTrack | None:
    """Build a track from segments of (lat, lon, ele, time, hr, cad, power) tuples."""
    rows = [p for seg in segments for p in seg]
    if len(rows) < 2:
        return None
    arr = np.asarray(rows, dtype=np.float64)
    starts, n = [], 0
    for seg in segments:
        if seg:
            starts.append(n)
            n += len(seg)
    return ParsedTrack(
        name=name,
        description=description,
        raw_type=raw_type,
        lat=arr[:, 0],
        lon=arr[:, 1],
        ele=arr[:, 2],
        time=arr[:, 3],
        hr=arr[:, 4],
        cadence=arr[:, 5],
        power=arr[:, 6],
        segment_starts=starts,
    )
