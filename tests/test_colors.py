import json
import subprocess
from pathlib import Path

from app.library.colors import tour_shade

ROOT = Path(__file__).resolve().parents[1]


def test_python_and_browser_shades_agree() -> None:
    ids = [1, 2, 3, 17, 255, 4096, 123456, 9_999_999]
    colors = ["#2A78D6", "#EDA100", "#E87BA4", "#008300"]
    script = (
        "import('" + (ROOT / "app/static/js/pathifier_data.js").as_posix() + "').then(m => "
        f"console.log(JSON.stringify({json.dumps(colors)}.map(c => {json.dumps(ids)}"
        ".map(i => [m.tourShade(c, i), m.tourShade(c, i, 1.6)])))))"
    )
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
    js = json.loads(out.stdout)
    py = [[[tour_shade(c, i), tour_shade(c, i, 1.6)] for i in ids] for c in colors]
    assert py == js
