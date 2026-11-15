"""Route planner R2: explorer tiles (shared with JS), known-ways raster, own pace, API."""

import json
from pathlib import Path

import pytest
from nicegui.testing import User

from app.ingest.geometry import encode_polyline
from app.routing import brouter, known, pace, tiles
from tests.brouter_fake import FakeBRouter
from tests.test_api import library, logged_in, scan  # noqa: F401  (fixture)
from tests.test_routing_plan import enable

FIXTURES = Path(__file__).parent / "fixtures"


def test_line_tiles_match_the_browser() -> None:
    for v in json.loads((FIXTURES / "explore_tiles.json").read_text()):
        assert sorted(tiles.line_tiles(v["coords"])) == v["tiles"]


def test_max_square_and_gaps() -> None:
    base = tiles.tile_xy(11.0, 47.0)
    x0, y0 = int(base[0]), int(base[1])
    square = {tiles.tile_key(x0 + i, y0 + j) for i in range(3) for j in range(3)}
    assert tiles.max_square(square) == 3
    assert tiles.max_square(square | {tiles.tile_key(x0 + 3, y0)}) == 3
    gaps = tiles.square_gaps(square, (11.0, 47.0), radius=6)
    assert len(gaps) == 7  # 4x4 minus the 3x3 we have
    w, s, e, n = tiles.tile_bounds(x0, y0)
    assert w < 11.0 < e and s < 47.0 < n


def _line(lon0: float, lat0: float, lon1: float, lat1: float, n: int = 30) -> str:
    import numpy as np

    lat = np.linspace(lat0, lat1, n)
    lon = np.linspace(lon0, lon1, n)
    return encode_polyline(lat, lon)


def test_known_grid() -> None:
    a = _line(11.40, 47.26, 11.45, 47.26)
    grid = known.build([a, a, _line(11.40, 47.27, 11.40, 47.29)])
    assert grid.tours == 3 and grid.counts.max() == 2
    # on the known line (10 m beside it: GPS tolerance) vs. a parallel road 300 m north
    on, total = grid.known_length([(11.41, 47.2601), (11.44, 47.2601)])
    assert total > 2000 and on / total > 0.95
    off, _ = grid.known_length([(11.41, 47.263), (11.44, 47.263)])
    assert off == 0
    cells = grid.frequent_cells((11.39, 47.25, 11.46, 47.27), min_count=2)
    assert cells and all(c[2] == 2 for c in cells)
    assert known.KnownGrid.empty().known_length([(0, 0), (0.01, 0)])[0] == 0


def test_pace_model() -> None:
    p = pace.Pace("hiking", 4000 / 3600, *pace.coefficients("hiking"), 5)
    # DIN 33466: 4 km flat = 1 h; 300 hm up alone = 1 h equivalent
    assert p.seconds(4000, 0, 0) == pytest.approx(3600)
    assert p.seconds(0, 300, 0) == pytest.approx(3600)
    assert pace.coefficients("cycling") == pace.K_BIKE
    assert pace.default_pace("cycling", 18).tours == 0


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeBRouter:
    f = FakeBRouter()
    monkeypatch.setattr(brouter, "_transport", f.transport)
    return f


async def test_personal_api_and_leg_analysis(fake, user: User, library) -> None:  # noqa: F811
    await logged_in(user)
    await scan()
    enable()
    http = user.http_client
    d = (await http.get("/api/route/personal")).json()
    assert d["tours"] >= 1 and d["explored"] >= 1 and set(d["paces"]) >= {"hike", "bike"}
    assert d["paces"]["hike"]["tours"] == 0  # one fixture tour: not enough for an own pace
    body = {"profile": "hike", "legs": [[[11.40, 47.26], [11.45, 47.28]]]}
    r = await http.post("/api/route/legs", json=body)
    leg = r.json()["legs"][0]
    assert "known_m" in leg and isinstance(leg["new_tiles"], list) and leg["new_tiles"]
    from app.jobs import jobs

    assert jobs.last("known", None) is None and any(j.kind == "known" for j in jobs.history)
