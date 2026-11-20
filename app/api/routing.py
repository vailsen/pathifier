"""Route planner API (docs/ROUTING.md §5). Every endpoint needs a login; the planning
endpoints also need the feature unlocked (404 otherwise). Saved routes stay readable and
exportable when the planner is switched off."""

import json
import shutil
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response

from app import prefs
from app.api.common import compress, encoded_response, require_user
from app.config import get_settings
from app.db import get_db
from app.ingest.export import to_course
from app.ingest.models import ParsedTrack
from app.ingest.pipeline import parse_path
from app.integrations import overpass
from app.integrations.overpass import get_stops_client
from app.library.ops import sanitize_name
from app.library.paths import PathError, library_root, normalize_rel, resolve_rel
from app.library.service import get_library_service
from app.routing import codec, pace, plans, profiles
from app.routing.generator import COMPASS, GeneratorError, GenRequest
from app.routing.genjobs import JobLimit, get_generator_jobs
from app.routing.personal import get_personal
from app.routing.profiles import ProfileError
from app.routing.service import MAX_LEGS, RoutingConfigError, get_routing_service

MAX_BODY = 256 * 1024
MAX_STOPS = 3000  # places to stop sent along with a suggestion request (for counting)


def _attachment(name: str) -> dict[str, str]:
    return {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"}


def _require_enabled() -> None:
    if not get_routing_service().enabled():
        raise HTTPException(status_code=404, detail="Routenplaner ist nicht freigeschaltet")


async def _json(request: Request) -> dict:
    body = await request.body()
    if len(body) > MAX_BODY:
        raise HTTPException(status_code=413, detail="Anfrage zu groß")
    try:
        data = json.loads(body or b"{}")
    except ValueError as e:
        raise HTTPException(status_code=400, detail="Kein JSON") from e
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Kein JSON-Objekt")
    return data


def _point(raw) -> tuple[float, float]:
    try:
        lon, lat = float(raw[0]), float(raw[1])
    except (TypeError, ValueError, IndexError) as e:
        raise HTTPException(status_code=400, detail="Ungültiger Punkt") from e
    if not (-180 <= lon <= 180 and -85 <= lat <= 85):
        raise HTTPException(status_code=400, detail="Punkt außerhalb der Karte")
    return lon, lat


def _json_response(request: Request, data, etag: str | None = None) -> Response:
    raw = json.dumps(data, separators=(",", ":")).encode()
    br, gz = compress(raw)
    return encoded_response(request, br=br, gz=gz, etag=etag or f'"{hash(raw) & 0xFFFFFFFF:x}"')


def profile_list(user_id: int) -> dict:
    with get_db().connect() as conn:
        remembered = prefs.plan(conn, user_id)
    out = []
    for p in profiles.PROFILES.values():
        out.append({
            "key": p.key, "label": p.label, "icon": p.icon, "type": p.type_key,
            "speed": p.speed_kmh,
            "params": [{"var": q.var, "label": q.label,
                        "choices": [{"value": v, "label": lab} for v, lab in q.choices]}
                       for q in p.params],
            "options": profiles.clean_options(p, remembered["options"].get(p.key)),
        })  # fmt: skip
    default = remembered["profile"] if remembered["profile"] in profiles.PROFILES else "hike"
    return {"profiles": out, "profile": default}


def _own_plan(user_id: int, plan_id: int) -> dict:
    with get_db().connect() as conn:
        p = plans.get_plan(conn, user_id, plan_id)
    if p is None:
        raise HTTPException(status_code=404, detail="Route nicht gefunden")
    return p


def register(app: FastAPI) -> None:
    @app.post("/api/route/legs", include_in_schema=False)
    async def route_legs(request: Request) -> Response:
        user = require_user()
        _require_enabled()
        data = await _json(request)
        raw_legs = data.get("legs")
        if not isinstance(raw_legs, list) or not 1 <= len(raw_legs) <= MAX_LEGS:
            raise HTTPException(status_code=400, detail=f"1 bis {MAX_LEGS} Abschnitte")
        legs = []
        for leg in raw_legs:
            if not isinstance(leg, list) or len(leg) < 2:
                raise HTTPException(status_code=400, detail="Ungültiger Abschnitt")
            legs.append((_point(leg[0]), _point(leg[1]), bool(leg[2]) if len(leg) > 2 else False))
        profile = str(data.get("profile") or "")
        try:
            prof = profiles.get(profile)
            options = profiles.clean_options(prof, data.get("options"))
            mine = await get_personal().get(user.id)
            kw = {}
            if data.get("avoid_known"):  # "Bekannte Wege meiden" (§7.4)
                lons = [p[0] for leg in legs for p in leg[:2]]
                lats = [p[1] for leg in legs for p in leg[:2]]
                pad = 0.05
                bbox = (min(lons) - pad, min(lats) - pad, max(lons) + pad, max(lats) + pad)
                kw = {"polylines": mine.hot_polylines(bbox), "weight": 8.0}
            result = await get_routing_service().legs(profile, options, legs, **kw)
        except (ProfileError, RoutingConfigError) as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        if data.get("remember", True):
            with get_db().transaction() as conn:
                prefs.set_plan(conn, user.id, profile, options)
        out = []
        for leg in result:
            if leg["ok"]:
                coords = [c[:2] for c in codec.decode_coords(leg)]
                leg = {**leg, **mine.analyze(coords)}  # per user: never into the shared cache
            out.append(leg)
        return _json_response(request, {"legs": out})

    @app.get("/api/route/personal", include_in_schema=False)
    async def route_personal(request: Request) -> Response:
        """Own pace per planner profile and the explorer status (for durations, % new)."""
        user = require_user()
        _require_enabled()
        mine = await get_personal().get(user.id)
        paces = {}
        for p in profiles.PROFILES.values():
            own = mine.paces.get(p.type_key)
            paces[p.key] = (own or pace.default_pace(p.type_key, p.speed_kmh)).as_dict()
        return _json_response(request, {"paces": paces, "tours": mine.grid.tours,
                                        "explored": len(mine.explored)})  # fmt: skip

    @app.get("/api/route/profiles", include_in_schema=False)
    async def route_profiles(request: Request) -> Response:
        user = require_user()
        _require_enabled()
        return _json_response(request, profile_list(user.id))

    @app.get("/api/route/stops", include_in_schema=False)
    async def route_stops(request: Request, bbox: str = "") -> Response:
        """Places to stop for a bite (OSM via Overpass): the planner's suggestions and the map
        layer "Einkehr" (also without the planner)."""
        require_user()
        client = get_stops_client()
        if not client.enabled:
            raise HTTPException(status_code=503, detail="Einkehrsuche ist abgeschaltet")
        try:
            w, s, e, n = (float(v) for v in bbox.split(","))
            found = await client.stops((w, s, e, n))
        except (overpass.AreaTooLarge, ValueError) as e:
            raise HTTPException(status_code=400, detail=str(e) or "Ungültiger Ausschnitt") from e
        except overpass.StopsError as e:
            raise HTTPException(status_code=503, detail=str(e)) from e
        return _json_response(request, {"stops": [s.compact() for s in found]})

    @app.post("/api/route/generate", include_in_schema=False)
    async def route_generate(request: Request) -> Response:
        user = require_user()
        _require_enabled()
        data = await _json(request)
        profile = str(data.get("profile") or "")
        try:
            prof = profiles.get(profile)
            options = profiles.clean_options(prof, data.get("options"))
            direction = data.get("direction")
            if isinstance(direction, str):
                direction = COMPASS.get(direction.upper())
            ascent = data.get("ascent")
            if ascent not in (None, "any", "low", "mid", "high"):
                ascent = float(ascent)
            req = GenRequest(
                start=_point(data.get("start")),
                end=_point(data["end"]) if data.get("end") else None,
                length_m=float(data.get("length_m") or 0),
                ascent=None if ascent == "any" else ascent,
                direction=float(direction) if direction is not None else None,
                via=[_point(p) for p in (data.get("via") or [])][:3],
                novelty=max(-2, min(2, int(data.get("novelty") or 0))),
                tiles=data.get("tiles") if data.get("tiles") in ("off", "new", "square") else "off",
                priority="ascent" if data.get("priority") == "ascent" else "length",
                seeds=[
                    [_point(p) for p in v[:10]]
                    for v in (data.get("seeds") or [])[:30]
                    if isinstance(v, list)
                ],
                want_stops=max(0, min(8, int(data.get("want_stops") or 0))),
                stops=[_point(p) for p in (data.get("stops") or [])[:MAX_STOPS]],
                pins=[_point(p) for p in (data.get("pins") or [])[:20]],
                sport="foot" if prof.type_key in pace.FOOT else "bike",
                seed=int(data.get("seed") or 0),
            )
            if not 1000 <= req.length_m <= 300_000:
                raise GeneratorError("Länge zwischen 1 und 300 km.")
            job = get_generator_jobs().start(user.id, profile, options, req)
        except (ProfileError, GeneratorError, ValueError, TypeError) as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except JobLimit as e:
            raise HTTPException(status_code=429, detail=str(e)) from e
        return _json_response(request, {"job": job.id})

    @app.get("/api/route/generate/{job_id}", include_in_schema=False)
    async def route_generate_poll(request: Request, job_id: int) -> Response:
        user = require_user()
        job = get_generator_jobs().get(user.id, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Unbekannter Vorschlag")
        return _json_response(request, job.as_dict())

    @app.delete("/api/route/generate/{job_id}", include_in_schema=False)
    async def route_generate_cancel(job_id: int) -> Response:
        user = require_user()
        job = get_generator_jobs().get(user.id, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Unbekannter Vorschlag")
        job.cancel.set()
        return Response(status_code=204)

    # ------------------------------------------------------------------ saved routes

    @app.get("/api/plans", include_in_schema=False)
    async def plan_list(request: Request) -> Response:
        user = require_user()
        with get_db().connect() as conn:
            rows = plans.list_plans(conn, user.id)
            rev = plans.get_rev(conn, user.id)
        return _json_response(request, {"plans": rows}, etag=f'"plans-{user.id}-{rev}"')

    @app.get("/api/plans/overview", include_in_schema=False)
    async def plan_overview(request: Request) -> Response:
        user = require_user()
        settings = get_settings()
        with get_db().connect() as conn:
            rev = plans.get_rev(conn, user.id)
            etag = f'"plans-ov-{user.id}-{rev}"'
            if request.headers.get("if-none-match") == etag:
                return Response(status_code=304, headers={"ETag": etag})
            data = plans.overview(conn, settings, user.id, user.username)
        return _json_response(request, {"plans": data}, etag=etag)

    @app.get("/api/plans/{plan_id}", include_in_schema=False)
    async def plan_get(request: Request, plan_id: int) -> Response:
        user = require_user()
        plan = _own_plan(user.id, plan_id)
        # the saved legs back into the cache: the planner shows the route as it was saved
        plans.restore_legs(get_settings(), get_routing_service(), user.username, plan)
        return _json_response(request, plan)

    @app.post("/api/plans", include_in_schema=False)
    async def plan_create(request: Request) -> Response:
        return await _save(request, None)

    @app.put("/api/plans/{plan_id}", include_in_schema=False)
    async def plan_update(request: Request, plan_id: int) -> Response:
        return await _save(request, plan_id)

    async def _save(request: Request, plan_id: int | None) -> Response:
        user = require_user()
        _require_enabled()
        data = await _json(request)
        if plan_id is not None:
            _own_plan(user.id, plan_id)
        try:
            saved = await plans.save_plan(
                get_db().transaction, get_settings(), get_routing_service(), user.id,
                user.username, data, plan_id,
            )  # fmt: skip
        except (plans.PlanError, ProfileError, RoutingConfigError) as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        return _json_response(request, saved)

    @app.patch("/api/plans/{plan_id}", include_in_schema=False)
    async def plan_patch(request: Request, plan_id: int) -> Response:
        user = require_user()
        data = await _json(request)
        with get_db().transaction() as conn:
            if not plans.update_meta(conn, user.id, plan_id, data):
                raise HTTPException(status_code=404, detail="Route nicht gefunden")
        return _json_response(request, _own_plan(user.id, plan_id))

    @app.delete("/api/plans/{plan_id}", include_in_schema=False)
    async def plan_delete(plan_id: int) -> Response:
        user = require_user()
        with get_db().transaction() as conn:
            ok = plans.delete_plan(conn, get_settings(), user.id, user.username, plan_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Route nicht gefunden")
        return Response(status_code=204)

    def _file(user, plan_id: int):
        p = _own_plan(user.id, plan_id)
        path = plans.gpx_path(get_settings(), user.username, plan_id)
        if not path.exists():
            raise HTTPException(status_code=404, detail="Routendatei fehlt")
        return p, path

    @app.get("/api/plans/{plan_id}/gpx", include_in_schema=False)
    async def plan_gpx(plan_id: int) -> FileResponse:
        user = require_user()
        p, path = _file(user, plan_id)
        return FileResponse(path, media_type="application/gpx+xml",
                            headers=_attachment(sanitize_name(f"{p['name']}.gpx")))  # fmt: skip

    @app.get("/api/plans/{plan_id}/course", include_in_schema=False)
    async def plan_course(plan_id: int) -> Response:
        user = require_user()
        p, path = _file(user, plan_id)
        track = next(t for t in parse_path(path) if isinstance(t, ParsedTrack))
        type_key = (
            profiles.PROFILES[p["profile"]].fit_sport if p["profile"] in profiles.PROFILES else None
        )
        data = to_course(track, p["name"], type_key)
        return Response(data, media_type="application/vnd.ant.fit",
                        headers=_attachment(sanitize_name(f"{p['name']}.fit")))  # fmt: skip

    @app.post("/api/plans/{plan_id}/library", include_in_schema=False)
    async def plan_to_library(request: Request, plan_id: int) -> Response:
        """A copy of the route as a planned GPX in the user's own library folder."""
        user = require_user()
        p, path = _file(user, plan_id)
        data = await _json(request)
        settings = get_settings()
        root = library_root(settings, user.username)
        try:
            folder = normalize_rel(str(data.get("folder") or ""))
            target_dir = resolve_rel(root, folder) if folder else root
        except PathError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        if not target_dir.is_dir():
            raise HTTPException(status_code=404, detail="Ordner nicht gefunden")
        name = sanitize_name(f"{p['name']}.gpx")
        target = target_dir / name
        n = 2
        while target.exists():
            target = target_dir / sanitize_name(f"{p['name']} ({n}).gpx")
            n += 1
        shutil.copyfile(path, target)
        get_library_service().request_scan(user.id)
        rel = str(target.relative_to(root))
        return _json_response(request, {"path": rel})
