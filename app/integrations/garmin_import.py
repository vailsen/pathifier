"""Import of Garmin's data export ("Export Your Data") into the user's Garmin store.

The export is a ZIP (with more ZIPs inside) holding, among much else, the original FIT files
of all activities and JSON summaries (``*summarizedActivities*.json``) with id, name, type
and start time of every activity. The import

- unpacks everything into a staging folder (nested ZIPs too, with size and depth limits),
- keeps only FIT files that are activities with GPS (no health/sleep/monitoring data,
  no indoor workouts without positions),
- names each file like the sync does, ``<activityId>.fit``: the id comes from the summary
  (matched by start time) or the file name; without one ``import-<start>.fit``,
- skips activities that are already in the store (same id, or a start within a minute),
- stores the summary's names and types, so the Garmin tree shows Garmin's titles.

Afterwards the sync only downloads what is still missing; an imported file whose name is not
the activity id is renamed by the sync instead of downloaded again (see ``garmin_sync``).
The Garmin store stays app-written: the user hands over the export, Pathifier writes.
"""

import bisect
import json
import logging
import os
import re
import shutil
import uuid
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from app.i18n import tr
from app.ingest.fit import parse_fit
from app.ingest.models import ParsedTrack, ParseError

log = logging.getLogger(__name__)

MAX_ZIP_DEPTH = 4
MAX_FIT_BYTES = 64 * 1024**2
MAX_JSON_BYTES = 256 * 1024**2
SAME_START_S = 60
ID_RE = re.compile(r"(\d{8,})")


@dataclass(frozen=True)
class ExportActivity:
    id: int
    name: str | None
    type_key: str | None
    start_time: float | None


@dataclass
class ImportResult:
    imported: int = 0
    known: int = 0  # already in the store
    no_gps: int = 0  # health data, indoor workouts, courses ...
    failed: int = 0
    activities: list[ExportActivity] = field(default_factory=list)

    @property
    def message(self) -> str:
        parts = [tr("{0} Aktivitäten importiert", self.imported)]
        if self.known:
            parts.append(tr("{0} schon vorhanden", self.known))
        if self.no_gps:
            parts.append(tr("{0} ohne GPS übersprungen", self.no_gps))
        if self.failed:
            parts.append(tr("{0} nicht lesbar", self.failed))
        return ", ".join(parts)


# ------------------------------------------------------------------ unpacking


def _safe_name(name: str) -> str:
    base = Path(name.replace("\\", "/")).name
    return re.sub(r"[^\w.\-@]+", "_", base)[:120] or "file"


def _unique(folder: Path, name: str) -> Path:
    path = folder / name
    n = 2
    while path.exists():
        path = folder / f"{Path(name).stem}-{n}{Path(name).suffix}"
        n += 1
    return path


def _is_summary(lower: str) -> bool:
    """Garmin's activity lists: ``*summarizedActivities*.json`` (other JSON files are read only
    if they mention activity ids, see ``_maybe_summary``)."""
    return lower.endswith(".json") and "summarizedactivities" in lower.replace("_", "")


def _maybe_summary(lower: str) -> bool:
    return lower.endswith(".json") and ("fitness" in lower or "activit" in lower)


def _collect_zip(zf: zipfile.ZipFile, staging: Path, json_out: list[bytes], depth: int) -> None:
    for info in zf.infolist():
        if info.is_dir():
            continue
        lower = info.filename.lower()
        if lower.endswith(".fit") and info.file_size <= MAX_FIT_BYTES:
            dest = _unique(staging, _safe_name(info.filename))
            with zf.open(info) as src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst)
        elif lower.endswith(".zip") and depth < MAX_ZIP_DEPTH:
            # nested ZIPs go to disk first: reading them from inside the outer one is slow
            tmp = _unique(staging, f"nested-{uuid.uuid4().hex}.zip")
            with zf.open(info) as src, open(tmp, "wb") as dst:
                shutil.copyfileobj(src, dst)
            try:
                with zipfile.ZipFile(tmp) as inner:
                    _collect_zip(inner, staging, json_out, depth + 1)
            except zipfile.BadZipFile:
                log.warning("Garmin-Export: defektes ZIP %s übersprungen", info.filename)
            finally:
                tmp.unlink(missing_ok=True)
        elif (_is_summary(lower) or _maybe_summary(lower)) and info.file_size <= MAX_JSON_BYTES:
            data = zf.read(info)
            if b'"activityId"' in data:
                json_out.append(data)


def collect(sources: list[Path], staging: Path) -> tuple[list[Path], list[ExportActivity]]:
    """FIT files (copied into ``staging``) and the activity summaries of the export(s)."""
    staging.mkdir(parents=True, exist_ok=True)
    summaries: list[bytes] = []

    def walk(path: Path) -> None:
        if path.is_dir():
            for dirpath, _, filenames in os.walk(path, followlinks=False):
                for f in sorted(filenames):
                    walk(Path(dirpath) / f)
            return
        lower = path.name.lower()
        try:
            if lower.endswith(".fit") and path.stat().st_size <= MAX_FIT_BYTES:
                shutil.copyfile(path, _unique(staging, _safe_name(path.name)))
            elif lower.endswith(".zip"):
                with zipfile.ZipFile(path) as zf:
                    _collect_zip(zf, staging, summaries, 1)
            elif _is_summary(lower) or _maybe_summary(lower):
                data = path.read_bytes()
                if b'"activityId"' in data:
                    summaries.append(data)
        except (OSError, zipfile.BadZipFile) as e:
            log.warning("Garmin-Export: %s übersprungen (%s)", path.name, e)

    for source in sources:
        walk(source)
    activities: dict[int, ExportActivity] = {}
    for raw in summaries:
        try:
            for a in summary_activities(json.loads(raw)):
                activities[a.id] = a
        except ValueError:
            log.warning("Garmin-Export: Zusammenfassung nicht lesbar")
    fits = sorted(p for p in staging.iterdir() if p.suffix.lower() == ".fit")
    return fits, list(activities.values())


def _ts(value: object) -> float | None:
    """Garmin export times: epoch milliseconds (or seconds), or ISO strings."""
    if isinstance(value, int | float) and value > 0:
        return value / 1000 if value > 1e11 else float(value)
    if isinstance(value, str) and value:
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return (dt if dt.tzinfo else dt.replace(tzinfo=UTC)).timestamp()
    return None


def summary_activities(data: object) -> Iterator[ExportActivity]:
    """Every dict with an ``activityId`` anywhere in the JSON (the layout varies by year)."""
    stack = [data]
    while stack:
        node = stack.pop()
        if isinstance(node, list):
            stack.extend(node)
        elif isinstance(node, dict):
            aid = node.get("activityId")
            if isinstance(aid, int | str) and str(aid).isdigit():
                atype = node.get("activityType")
                type_key = atype.get("typeKey") if isinstance(atype, dict) else atype
                start = _ts(node.get("startTimeGmt") or node.get("beginTimestamp")
                            or node.get("startTimeLocal"))  # fmt: skip
                yield ExportActivity(
                    int(aid), node.get("name") if isinstance(node.get("name"), str) else None,
                    type_key if isinstance(type_key, str) else None, start,
                )  # fmt: skip
            else:
                stack.extend(v for v in node.values() if isinstance(v, list | dict))


# ------------------------------------------------------------------ analysing (worker)


def analyze(path: str) -> dict:
    """{"start": unix time} for an activity with GPS, {"skip": True} otherwise."""
    try:
        items = parse_fit(Path(path))
    except ParseError as e:
        return {"error": str(e)}
    except Exception as e:  # corrupt files must not stop the import
        return {"error": f"{type(e).__name__}: {e}"}
    track = next((i for i in items if isinstance(i, ParsedTrack)), None)
    if track is None or track.planned:
        return {"skip": True}
    start = track.overrides.get("start_time")
    if start is None:
        valid = track.time[track.time == track.time]  # not NaN
        start = float(valid[0]) if len(valid) else None
    return {"start": start}


def analyze_batch(paths: list[str]) -> list[dict]:
    return [analyze(p) for p in paths]


# ------------------------------------------------------------------ placing


class _Starts:
    """Sorted start times with a "within a minute" lookup."""

    def __init__(self, values: list[tuple[float, int | None]] | None = None) -> None:
        self.items = sorted(values or [])
        self.keys = [v[0] for v in self.items]

    def near(self, t: float) -> tuple[float, int | None] | None:
        i = bisect.bisect_left(self.keys, t - SAME_START_S)
        best = None
        while i < len(self.items) and self.keys[i] <= t + SAME_START_S:
            if best is None or abs(self.keys[i] - t) < abs(best[0] - t):
                best = self.items[i]
            i += 1
        return best

    def add(self, t: float, aid: int | None) -> None:
        i = bisect.bisect_left(self.keys, t)
        self.keys.insert(i, t)
        self.items.insert(i, (t, aid))


def file_id(name: str) -> int | None:
    match = ID_RE.findall(Path(name).stem)
    return int(match[-1]) if match else None


def target_name(
    name: str, start: float | None, summary: _Starts, summary_ids: set[int]
) -> tuple[int | None, str]:
    """(activity id, file name in the store)."""
    by_name = file_id(name)
    hit = summary.near(start) if start is not None else None
    if hit is not None and hit[1] is not None:
        aid = hit[1]  # the export's own record of this activity: the most reliable id
    elif by_name is not None and (not summary_ids or by_name in summary_ids):
        aid = by_name
    else:
        aid = None
    if aid is not None:
        return aid, f"{aid}.fit"
    stamp = datetime.fromtimestamp(start or 0, UTC).strftime("%Y%m%d-%H%M%S")
    return None, f"import-{stamp}.fit"


def place(
    staged: Path,
    start: float | None,
    store: Path,
    summary: _Starts,
    summary_ids: set[int],
    present: _Starts,
    present_ids: set[int],
) -> bool:
    """Copy one analysed activity into the store unless it is there already."""
    aid, name = target_name(staged.name, start, summary, summary_ids)
    if (aid is not None and aid in present_ids) or (start is not None and present.near(start)):
        return False
    dest = store / name
    if dest.exists():
        return False
    tmp = store / f".{name}.{uuid.uuid4().hex}.tmp"
    shutil.copyfile(staged, tmp)
    os.replace(tmp, dest)
    if aid is not None:
        present_ids.add(aid)
    if start is not None:
        present.add(start, aid)
    return True


ProgressFn = Callable[[int, int], None]
