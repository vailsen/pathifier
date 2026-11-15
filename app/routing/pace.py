"""Duration from the user's own pace (docs/ROUTING.md §10).

Model per activity type: ``t = (d + k_up * ascent + k_down * descent) / v``. ``k`` are fixed
per sport (walking after DIN 33466: 300 hm/h up and 500 hm/h down at 4 km/h, i.e. one metre up
"costs" 13.3 m flat; bikes 10 m per metre up, nothing for descending), ``v`` is the median over
the user's recorded tours of that type (moving time). Deviation from the plan: the plan wanted
speeds per gradient class from the detail streams; tour summaries are robust, cheap and need no
file parsing - good enough for "≈ 2:40 h". Without enough own tours: the profile's default
speed ("Schätzung").
"""

import sqlite3
import statistics
from dataclasses import dataclass

from app.library.repo import RECORDED_SQL

MIN_TOURS = 3
FOOT = {"hiking", "walking", "running", "trail_running"}
K_FOOT = (4000 / 300, 4000 / 500)  # DIN 33466
K_BIKE = (10.0, 0.0)


@dataclass(frozen=True)
class Pace:
    type_key: str
    v: float  # m/s on the flat (equivalent)
    k_up: float
    k_down: float
    tours: int  # 0 = a default estimate, not the user's pace

    def seconds(self, dist_m: float, ascent_m: float, descent_m: float) -> float:
        return (dist_m + self.k_up * ascent_m + self.k_down * descent_m) / self.v

    def as_dict(self) -> dict:
        return {
            "v": round(self.v, 4),
            "k_up": self.k_up,
            "k_down": self.k_down,
            "tours": self.tours,
        }


def coefficients(type_key: str) -> tuple[float, float]:
    return K_FOOT if type_key in FOOT else K_BIKE


def own_paces(conn: sqlite3.Connection, owner_id: int) -> dict[str, Pace]:
    rows = conn.execute(
        "SELECT t.key AS type_key, i.distance_m, COALESCE(i.moving_s, i.duration_s) AS secs, "
        "COALESCE(i.ascent_m, 0) AS asc_m, COALESCE(i.descent_m, 0) AS desc_m "
        "FROM items i JOIN activity_types t ON t.id = i.type_id "
        "WHERE i.owner_id = ? AND i.kind = 'track' "
        f"AND {RECORDED_SQL} = 1 AND i.distance_m > 1000 "
        "AND COALESCE(i.moving_s, i.duration_s) > 300 "
        "AND NOT EXISTS (SELECT 1 FROM items d WHERE d.duplicate_of = i.id)",
        (owner_id,),
    ).fetchall()
    speeds: dict[str, list[float]] = {}
    for r in rows:
        k_up, k_down = coefficients(r["type_key"])
        eq = r["distance_m"] + k_up * r["asc_m"] + k_down * r["desc_m"]
        v = eq / r["secs"]
        if 0.3 < v < 25:  # implausible values (car, forgotten stop) out
            speeds.setdefault(r["type_key"], []).append(v)
    out = {}
    for key, vs in speeds.items():
        if len(vs) >= MIN_TOURS:
            out[key] = Pace(key, statistics.median(vs), *coefficients(key), len(vs))
    return out


def default_pace(type_key: str, speed_kmh: float) -> Pace:
    return Pace(type_key, speed_kmh / 3.6, *coefficients(type_key), 0)
