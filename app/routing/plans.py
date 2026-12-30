"""Saved routes ("Meine Routen", docs/ROUTING.md §6.6, §8): waypoints, profile and parameters in
``plans`` (what the user maintains), the computed line as GPX under
``/data/users/<u>/plans/<id>.gpx`` (app-written, like ``garmin/``) - and a copy of it in the
library (folder ``LIB_FOLDER``), so saved routes show up there as planned tours. The copy's GPX
metadata links back to the plan (``pathifier:plan/<id>``): it stays editable in the planner
wherever the user moves or renames it. The server builds the geometry itself from the legs
(no trust in client geometry)."""

import json
import math
import os
import re
import sqlite3
import time
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from shapely.geometry import LineString

from app.config import Settings
from app.i18n import tr
from app.library.ops import sanitize_name
from app.library.paths import PLANS_FOLDER, PathError, library_root, resolve_rel
from app.routing import codec, profiles
from app.routing.service import FAR_LIMIT_M, MAX_LEGS, RoutingService

NAME_MAX = 120
NOTES_MAX = 4000
OVERVIEW_TOLERANCE_DEG = 0.0001  # ~10 m, like the tour overview
COLOR_RE_CHARS = set("#0123456789abcdefABCDEF")


LIB_FOLDER = PLANS_FOLDER
_LINK_RE = re.compile(rb'href="pathifier:plan/(\d+)"')
_WPT_RE = re.compile(rb"[ \t]*<wpt\b.*?</wpt>\n?", re.S)


class PlanError(ValueError):
    pass


@dataclass(frozen=True)
class Waypoint:
    lon: float
    lat: float
    name: str | None = None
    straight: bool = False  # the leg *from* this point is a beeline
    # a place to stop ("Einkehr") the route passes here: {kind, hours, web} from OSM, as text
    stop: tuple | None = None

    def as_dict(self) -> dict:
        d: dict = {"lon": self.lon, "lat": self.lat}
        if self.name:
            d["name"] = self.name
        if self.straight:
            d["straight"] = True
        if self.stop:
            d["stop"] = dict(self.stop)
        return d


def _stop(raw) -> tuple | None:
    """The stop info of a waypoint, cleaned (it comes from the browser, OSM text)."""
    if not isinstance(raw, dict):
        return None
    kind = str(raw.get("kind") or "inn")[:20]
    hours = str(raw.get("hours") or "")[:120] or None
    web = str(raw.get("web") or "")[:200]
    web = web if web.lower().startswith(("http://", "https://")) and " " not in web else None
    return (("kind", kind), ("hours", hours), ("web", web))


def parse_waypoints(raw) -> list[Waypoint]:
    if not isinstance(raw, list) or not 2 <= len(raw) <= MAX_LEGS + 1:
        raise PlanError(tr("Eine Route braucht 2 bis {0} Punkte.", MAX_LEGS + 1))
    out = []
    for w in raw:
        try:
            lon, lat = float(w["lon"]), float(w["lat"])
        except (KeyError, TypeError, ValueError) as e:
            raise PlanError(tr("Ungültiger Wegpunkt.")) from e
        if not (-180 <= lon <= 180 and -85 <= lat <= 85) or math.isnan(lon + lat):
            raise PlanError(tr("Wegpunkt außerhalb der Karte."))
        name = str(w.get("name") or "").strip()[:NAME_MAX] or None
        out.append(Waypoint(round(lon, 6), round(lat, 6), name, bool(w.get("straight")),
                            _stop(w.get("stop"))))  # fmt: skip
    return out


def leg_list(wps: list[Waypoint], loop: bool) -> list[tuple[tuple, tuple, bool]]:
    pts = [*wps, wps[0]] if loop else wps
    return [((a.lon, a.lat), (b.lon, b.lat), a.straight) for a, b in pairwise(pts)]


def join_legs(legs: list[dict]) -> list[tuple]:
    coords: list[tuple] = []
    for leg in legs:
        c = codec.decode_coords(leg)
        coords.extend(c if not coords else c[1:])
    return coords


# ------------------------------------------------------------------ revision (ETag)


def bump_rev(conn: sqlite3.Connection, owner_id: int) -> int:
    row = conn.execute(
        "INSERT INTO app_meta (key, value) VALUES (?, '1') "
        "ON CONFLICT(key) DO UPDATE SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT) "
        "RETURNING value",
        (f"plans_rev:{owner_id}",),
    ).fetchone()
    return int(row[0])


def get_rev(conn: sqlite3.Connection, owner_id: int) -> int:
    row = conn.execute(
        "SELECT value FROM app_meta WHERE key = ?", (f"plans_rev:{owner_id}",)
    ).fetchone()
    return int(row[0]) if row else 0


# ------------------------------------------------------------------ files


def plans_dir(settings: Settings, username: str) -> Path:
    return settings.users_dir / username / "plans"


def gpx_path(settings: Settings, username: str, plan_id: int) -> Path:
    return plans_dir(settings, username) / f"{plan_id}.gpx"


def legs_path(settings: Settings, username: str, plan_id: int) -> Path:
    return plans_dir(settings, username) / f"{plan_id}.legs.json"


def restore_legs(settings: Settings, service: RoutingService, username: str, plan: dict) -> None:
    """A saved route stays as it was saved: its routed legs go back into the leg cache before
    the planner asks for them. Without that, a restart (the cache is in memory) or new map data
    would route the points again - often differently, above all for an adopted suggestion,
    which was routed in one piece. Routes saved before the legs were kept: cut from their GPX
    (no surfaces then)."""
    try:
        wps = parse_waypoints(plan["waypoints"])
    except PlanError:
        return
    pairs = leg_list(wps, bool(plan.get("loop")))
    legs: list | None = None
    path = legs_path(settings, username, plan["id"])
    try:
        stored = json.loads(path.read_text())
        if isinstance(stored, list) and len(stored) == len(pairs):
            legs = stored
    except (OSError, ValueError):
        legs = None
    if legs is None:
        gpx = gpx_path(settings, username, plan["id"])
        try:
            coords = read_coords(gpx)
        except Exception:  # no GPX or a broken one: route as usual
            return
        if len(coords) < 2:
            return
        points = [(w.lon, w.lat) for w in wps] + (
            [(wps[0].lon, wps[0].lat)] if plan.get("loop") else []
        )
        legs = codec.split_legs(coords, [], points, float(plan.get("duration_s") or 0), 0.0,
                                FAR_LIMIT_M)  # fmt: skip
    keep = [(a, b, leg) for (a, b, straight), leg in zip(pairs, legs, strict=True)
            if not straight and isinstance(leg, dict) and leg.get("ok")]  # fmt: skip
    if keep:
        service.seed_leg_pairs(plan["profile"], plan.get("options"), keep)


def _link(plan_id: int | None) -> str:
    if plan_id is None:
        return ""
    return f'<link href="pathifier:plan/{int(plan_id)}"><text>Route in Pathifier</text></link>'


def to_gpx(name: str, profile: str, coords: list[tuple], wps: list[Waypoint],
           plan_id: int | None = None, points: bool = True) -> bytes:  # fmt: skip
    """The route as GPX; ``points=False`` without the waypoints (the library copy: they would
    show up there as POIs)."""
    type_key = profiles.get(profile).type_key if profile in profiles.PROFILES else None
    out = ['<?xml version="1.0" encoding="UTF-8"?>\n'
           '<gpx version="1.1" creator="Pathifier" xmlns="http://www.topografix.com/GPX/1/1">\n'
           f"  <metadata><name>{escape(name)}</name>{_link(plan_id)}</metadata>\n"]  # fmt: skip
    for i, w in enumerate(wps if points else []):
        last = i == len(wps) - 1
        label = w.name or ("Start" if i == 0 else tr("Ziel") if last else tr("Punkt {0}", i))
        extra = "<sym>Restaurant</sym><type>Einkehr</type>" if w.stop else ""
        out.append(f"  <wpt lat={quoteattr(f'{w.lat:.6f}')} lon={quoteattr(f'{w.lon:.6f}')}>"
                   f"<name>{escape(label)}</name>{extra}</wpt>\n")  # fmt: skip
    out.append(f"  <trk>\n    <name>{escape(name)}</name>\n")
    if type_key:
        out.append(f"    <type>{escape(type_key)}</type>\n")
    out.append("    <trkseg>\n")
    for c in coords:
        line = f"      <trkpt lat={quoteattr(f'{c[1]:.6f}')} lon={quoteattr(f'{c[0]:.6f}')}>"
        if len(c) > 2 and c[2] is not None:
            line += f"<ele>{c[2]:.1f}</ele>"
        out.append(line + "</trkpt>\n")
    out.append("    </trkseg>\n  </trk>\n</gpx>\n")
    return "".join(out).encode()


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".gpx.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


# ------------------------------------------------------------------ CRUD

_LIST_COLS = (
    "id, name, profile, loop, length_m, ascent_m, descent_m, duration_s, color, favorite, "
    "min_lon, min_lat, max_lon, max_lat, created_at, updated_at"
)


def list_plans(conn: sqlite3.Connection, owner_id: int) -> list[dict]:
    rows = conn.execute(
        f"SELECT {_LIST_COLS} FROM plans WHERE owner_id = ? ORDER BY updated_at DESC", (owner_id,)
    )
    return [dict(r) for r in rows]


def get_plan(conn: sqlite3.Connection, owner_id: int, plan_id: int) -> dict | None:
    row = conn.execute(
        "SELECT * FROM plans WHERE id = ? AND owner_id = ?", (plan_id, owner_id)
    ).fetchone()
    if row is None:
        return None
    d = dict(row)
    d["waypoints"] = json.loads(d.pop("waypoints_json"))
    d["options"] = json.loads(d.pop("options_json") or "{}")
    d["generator"] = json.loads(d.pop("generator_json")) if d.get("generator_json") else None
    d["loop"] = bool(d["loop"])
    d["favorite"] = bool(d["favorite"])
    return d


def _color(raw) -> str | None:
    c = str(raw or "").strip()
    return c if c and len(c) in (4, 7) and c[0] == "#" and set(c) <= COLOR_RE_CHARS else None


async def save_plan(
    conn_factory, settings: Settings, service: RoutingService, owner_id: int, username: str,
    data: dict, plan_id: int | None = None,
) -> dict:  # fmt: skip
    """Create or update a route from {name, profile, options, waypoints, loop, color, notes,
    generator}. The line is routed (from the leg cache) and written as GPX."""
    name = str(data.get("name") or "").strip()[:NAME_MAX] or "Route"
    profile = str(data.get("profile") or "")
    prof = profiles.get(profile)  # ProfileError for unknown keys
    options = profiles.clean_options(prof, data.get("options"))
    wps = parse_waypoints(data.get("waypoints"))
    loop = bool(data.get("loop"))
    legs = await service.legs(profile, options, leg_list(wps, loop))
    bad = [i for i, leg in enumerate(legs) if not leg["ok"]]
    if bad:
        raise PlanError(tr(
            "Abschnitt {0} lässt sich nicht berechnen: {1}",
            bad[0] + 1,
            legs[bad[0]]['message'],
        ))  # fmt: skip
    coords = join_legs(legs)
    ascent, descent = codec.climb(coords)
    length = sum(leg["dist_m"] for leg in legs)
    duration = sum(leg["time_s"] for leg in legs)
    lons, lats = [c[0] for c in coords], [c[1] for c in coords]
    generator = data.get("generator")
    now = int(time.time())
    values = {
        "name": name, "profile": profile, "options_json": json.dumps(options),
        "waypoints_json": json.dumps([w.as_dict() for w in wps]), "loop": int(loop),
        "generator_json": json.dumps(generator) if isinstance(generator, dict) else None,
        "length_m": round(length, 1), "ascent_m": round(ascent, 1),
        "descent_m": round(descent, 1), "duration_s": round(duration, 1),
        "min_lon": min(lons), "min_lat": min(lats), "max_lon": max(lons), "max_lat": max(lats),
        "color": _color(data.get("color")),
        "notes": str(data.get("notes") or "")[:NOTES_MAX] or None, "updated_at": now,
    }  # fmt: skip
    with conn_factory() as conn:
        if plan_id is None:
            cols = ", ".join([*values, "owner_id", "created_at"])
            marks = ", ".join("?" * (len(values) + 2))
            plan_id = conn.execute(
                f"INSERT INTO plans ({cols}) VALUES ({marks}) RETURNING id",
                (*values.values(), owner_id, now),
            ).fetchone()[0]
        else:
            sets = ", ".join(f"{k} = ?" for k in values)
            cur = conn.execute(
                f"UPDATE plans SET {sets} WHERE id = ? AND owner_id = ?",
                (*values.values(), plan_id, owner_id),
            )
            if cur.rowcount == 0:
                raise PlanError(tr("Route nicht gefunden."))
        bump_rev(conn, owner_id)
        gpx = to_gpx(name, profile, coords, wps, plan_id)
        _write_atomic(gpx_path(settings, username, plan_id), gpx)
        _write_atomic(legs_path(settings, username, plan_id), json.dumps(legs).encode())
        library_copy(conn, settings, owner_id, username, plan_id, name,
                     to_gpx(name, profile, coords, wps, plan_id, points=False))  # fmt: skip
        return get_plan(conn, owner_id, plan_id)


def update_meta(conn: sqlite3.Connection, owner_id: int, plan_id: int, data: dict) -> bool:
    """Rename, notes, colour, favourite - without rerouting."""
    sets, args = [], []
    if "name" in data:
        sets.append("name = ?")
        args.append(str(data["name"] or "").strip()[:NAME_MAX] or "Route")
    if "notes" in data:
        sets.append("notes = ?")
        args.append(str(data["notes"] or "")[:NOTES_MAX] or None)
    if "color" in data:
        sets.append("color = ?")
        args.append(_color(data["color"]))
    if "favorite" in data:
        sets.append("favorite = ?")
        args.append(int(bool(data["favorite"])))
    if not sets:
        return False
    cur = conn.execute(
        f"UPDATE plans SET {', '.join(sets)}, updated_at = ? WHERE id = ? AND owner_id = ?",
        (*args, int(time.time()), plan_id, owner_id),
    )
    if cur.rowcount:
        bump_rev(conn, owner_id)
    return bool(cur.rowcount)


def delete_plan(
    conn: sqlite3.Connection, settings: Settings, owner_id: int, username: str, plan_id: int
) -> bool:
    # looked up first: the plan's row knows its path, the library index may not yet (no scan since)
    copy = _find_copy(conn, settings, owner_id, username, plan_id)
    cur = conn.execute("DELETE FROM plans WHERE id = ? AND owner_id = ?", (plan_id, owner_id))
    if not cur.rowcount:
        return False
    bump_rev(conn, owner_id)
    gpx_path(settings, username, plan_id).unlink(missing_ok=True)
    legs_path(settings, username, plan_id).unlink(missing_ok=True)
    if copy is not None:
        copy.unlink(missing_ok=True)  # the route goes, its library copy with it
    return True


# ------------------------------------------------------------------ the library copy


def linked_plan(path: Path) -> int | None:
    """The plan a GPX file belongs to (its metadata link), from the file's head."""
    try:
        with path.open("rb") as f:
            m = _LINK_RE.search(f.read(4096))
    except OSError:
        return None
    return int(m.group(1)) if m else None


def _find_copy(conn: sqlite3.Connection, settings: Settings, owner_id: int, username: str,
               plan_id: int) -> Path | None:  # fmt: skip
    """The plan's GPX in the library: where it was written, else wherever the user moved it
    (the index knows the files; their heads carry the link)."""
    root = library_root(settings, username)
    row = conn.execute(
        "SELECT lib_path FROM plans WHERE id = ? AND owner_id = ?", (plan_id, owner_id)
    ).fetchone()
    candidates = [row[0]] if row and row[0] else []
    candidates += [
        r[0]
        for r in conn.execute(
            "SELECT rel_path FROM files WHERE owner_id = ? AND source = 'library' "
            "AND format = 'gpx' ORDER BY rel_path LIKE ? DESC",
            (owner_id, f"{LIB_FOLDER}/%"),
        )
    ]
    for rel in candidates:
        try:
            path = resolve_rel(root, rel)
        except PathError:
            continue
        if path.is_file() and linked_plan(path) == plan_id:
            if row is None or row[0] != rel:
                conn.execute("UPDATE plans SET lib_path = ? WHERE id = ?", (rel, plan_id))
            return path
    return None


def library_copy(conn: sqlite3.Connection, settings: Settings, owner_id: int, username: str,
                 plan_id: int, name: str, gpx: bytes) -> str:  # fmt: skip
    """Write the plan's GPX into the library: over its copy (wherever that is now), else a new
    file in ``LIB_FOLDER``. While the copy is still in ``LIB_FOLDER`` its file name follows the
    plan's name (a route saved as "Route" and renamed right after is not "Route" in the tree);
    one the user moved elsewhere keeps its name. -> library path. The caller lets the library
    scan."""
    root = library_root(settings, username).resolve()  # as _find_copy's paths (resolve_rel)
    folder = root / LIB_FOLDER
    stem = sanitize_name(name).removesuffix(".gpx") or "Route"

    def free_name(keep: Path | None = None) -> Path:
        path, n = folder / f"{stem}.gpx", 2
        while path.exists() and path != keep:
            path, n = folder / f"{stem} ({n}).gpx", n + 1
        return path

    target = _find_copy(conn, settings, owner_id, username, plan_id)
    if target is None:
        target = free_name()
    elif target.parent == folder and not _named_after(target.stem, stem):
        new = free_name(keep=target)
        old_rel = target.relative_to(root).as_posix()
        target.rename(new)
        target = new
        # the index row follows (like a rename in the tree): the item keeps its id, notes, styles
        conn.execute(
            "UPDATE files SET rel_path = ? WHERE owner_id = ? AND source = 'library' "
            "AND rel_path = ?",
            (target.relative_to(root).as_posix(), owner_id, old_rel),
        )
    _write_atomic(target, gpx)
    rel = target.relative_to(root).as_posix()
    conn.execute("UPDATE plans SET lib_path = ? WHERE id = ?", (rel, plan_id))
    return rel


def _named_after(file_stem: str, stem: str) -> bool:
    """ "Hausrunde" and "Hausrunde (2)" are named after "Hausrunde"."""
    return file_stem == stem or re.fullmatch(re.escape(stem) + r" \(\d+\)", file_stem) is not None


def plan_for_file(conn: sqlite3.Connection, settings: Settings, owner_id: int, username: str,
                  rel_path: str) -> int | None:  # fmt: skip
    """The owner's plan a library GPX belongs to (to edit it in the planner), or None."""
    row = conn.execute(
        "SELECT id FROM plans WHERE owner_id = ? AND lib_path = ?", (owner_id, rel_path)
    ).fetchone()
    if row:
        return row[0]
    try:
        plan_id = linked_plan(resolve_rel(library_root(settings, username), rel_path))
    except PathError:
        return None
    if plan_id is None:
        return None
    found = conn.execute(
        "SELECT id FROM plans WHERE id = ? AND owner_id = ?", (plan_id, owner_id)
    ).fetchone()
    if found is None:
        return None
    conn.execute("UPDATE plans SET lib_path = ? WHERE id = ?", (rel_path, plan_id))
    return plan_id


def export_missing(conn: sqlite3.Connection, settings: Settings, owner_id: int,
                   username: str) -> bool:  # fmt: skip
    """Routes saved before they went into the library get their copy (once). True if any."""
    done = False
    for r in conn.execute(
        "SELECT id, name FROM plans WHERE owner_id = ? AND lib_path IS NULL", (owner_id,)
    ).fetchall():
        path = gpx_path(settings, username, r["id"])
        try:
            gpx = path.read_bytes()
        except OSError:
            continue
        if _LINK_RE.search(gpx[:4096]) is None:  # older files: the link goes in now
            gpx = gpx.replace(b"</name></metadata>",
                              f"</name>{_link(r['id'])}</metadata>".encode(), 1)  # fmt: skip
            _write_atomic(path, gpx)
        library_copy(conn, settings, owner_id, username, r["id"], r["name"],
                     _WPT_RE.sub(b"", gpx))  # fmt: skip
        done = True
    return done


def read_coords(path: Path) -> list[tuple[float, float, float | None]]:
    """Track points of a saved route's GPX (written by ``to_gpx``)."""
    from app.ingest.xmlsafe import parse_xml

    root = parse_xml(path)
    ns = {"g": "http://www.topografix.com/GPX/1/1"}
    out = []
    for pt in root.iterfind(".//g:trkpt", ns):
        ele = pt.find("g:ele", ns)
        out.append((float(pt.get("lon")), float(pt.get("lat")),
                    float(ele.text) if ele is not None and ele.text else None))  # fmt: skip
    return out


def overview(conn: sqlite3.Connection, settings: Settings, owner_id: int,
             username: str) -> list[dict]:  # fmt: skip
    """Simplified lines of all own routes for the overview map (quantized, delta-coded)."""
    out = []
    for p in list_plans(conn, owner_id):
        path = gpx_path(settings, username, p["id"])
        if not path.exists():
            continue
        coords = read_coords(path)
        if len(coords) >= 2:
            line = LineString([c[:2] for c in coords]).simplify(OVERVIEW_TOLERANCE_DEG)
            coords = list(line.coords)
        enc = codec.encode_coords([(c[0], c[1]) for c in coords])
        out.append({"id": p["id"], "name": p["name"], "profile": p["profile"],
                    "color": p["color"], "length_m": p["length_m"], "ascent_m": p["ascent_m"],
                    "lon": enc["lon"], "lat": enc["lat"]})  # fmt: skip
    return out
