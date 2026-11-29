"""KRIZA - multi-agent crisis forecasting and living-environment analysis. FastAPI entry point."""
import asyncio
import logging
import time
from contextlib import asynccontextmanager

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

from .agents.base import Ctx
from .agents.casualty import CasualtyEstimator
from .agents.ground import GroundSensing
from .agents.tracking import KINDS as VEHICLE_KINDS
from .agents.tracking import EvacuationTracking
from .agents.traffic import TrafficMonitor
from .agents.continuity import ContinuityPlanner
from .agents.coordinator import SCENARIOS, STAGES, Coordinator
from .agents.evacuation import EvacuationController
from .agents.hazard import HazardAnalyst
from .agents.observer import Observer
from .agents.risk import RiskAssessor
from .agents.warning import EarlyWarning
from .bus import Bus
from .config import ROOT, load
from .imagery import PRODUCTS as IMG_PRODUCTS
from .imagery import Imagery
from .llm import LLM
from .casualty import METHOD
from .geo import dist_km
from .ground import TYPES, active
from .model import HAZARDS, LABELS, SAT_SOURCES, SOURCE_LABEL
from .sources import Sources
from .traffic import ICONS as TRAFFIC_ICONS
from .traffic import MAGNITUDE as TRAFFIC_MAGNITUDE
from .store import State

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
AGENTS = (Observer, HazardAnalyst, RiskAssessor, EarlyWarning, EvacuationController, ContinuityPlanner, Coordinator,
          GroundSensing, CasualtyEstimator, EvacuationTracking, TrafficMonitor)
ctx: Ctx = None  # type: ignore


@asynccontextmanager
async def lifespan(app: FastAPI):
    global ctx
    cfg = load()
    state = State(cfg)
    ctx = Ctx(cfg, Bus(), state, LLM(cfg), Sources(cfg, state))
    ctx.imagery = Imagery(cfg, state, ctx.sources)
    ctx.agents = {a.name: a(ctx) for a in AGENTS}
    tasks = [asyncio.create_task(a.run()) for a in ctx.agents.values()]
    tasks += [asyncio.create_task(ctx.agents["coordinator"].scheduler()), asyncio.create_task(ctx.agents["evacuation"].ticker()), asyncio.create_task(ctx.agents["casualty"].ticker()), asyncio.create_task(ctx.agents["tracking"].ticker()),
              asyncio.create_task(ctx.agents["traffic"].ticker()),
              asyncio.create_task(ctx.llm.check(force=True))]
    yield
    for t in tasks:
        t.cancel()
    state.save()


app = FastAPI(title="KRIZA", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=ROOT / "app/static"), name="static")


def _site(sid):
    if sid not in ctx.state.sites:
        raise HTTPException(404, "unknown site")
    return ctx.state.sites[sid]


def _lang(body):
    return "en" if (body or {}).get("lang") == "en" else "bg"


@app.get("/")
def index():
    return FileResponse(ROOT / "app/static/index.html")


@app.get("/api/meta")
def meta():
    return {"labels": LABELS, "hazards": HAZARDS, "stages": list(STAGES),
            "scenarios": {k: {"name": v["name"], "hazard": v["hazard"]} for k, v in SCENARIOS.items()},
            "sites": list(ctx.state.sites.values()), "thresholds": ctx.cfg["thresholds"],
            "vehicle_kinds": VEHICLE_KINDS,
            "imagery": {k: {"label": v["label"], "read": v["read"], "mission": v["mission"]} for k, v in IMG_PRODUCTS.items()},
            "traffic_icons": {v[0]: {"bg": v[1], "en": v[2], "hazard": v[3]} for v in TRAFFIC_ICONS.values()},
            "traffic_magnitude": TRAFFIC_MAGNITUDE,
            "traffic_layer": bool(ctx.cfg["traffic"]["tomtom_key"]) and ctx.cfg["traffic"]["map_layer"],
            "ground_types": TYPES, "casualty_methods": METHOD, "sat_sources": sorted(SAT_SOURCES), "source_labels": SOURCE_LABEL,
            "wms": {"instance": ctx.cfg["cdse"]["wms_instance"],
                    "layers": [x.strip() for x in str(ctx.cfg["cdse"]["wms_layers"]).split(",") if x.strip()]}}


@app.get("/api/state")
async def state(after: int = 0):
    st = ctx.state
    await ctx.llm.check()
    if st.risk and st.continuity["ts"]:
        ctx.agents["coordinator"]._sitrep()      # keep evacuation / casualty figures in the report current
    return {
        "time": time.time(), "mode": ctx.cfg["general"]["mode"], "exercise": st.exercise(), "cycle": st.cycle,
        "cycle_minutes": ctx.cfg["general"]["cycle_minutes"], "auto_declare": ctx.cfg["general"]["auto_declare"],
        "risk": {s: {k: r[k] for k in ("now", "h24", "h72", "lvl", "lvl_now", "horizon", "drivers")} for s, r in st.risk.items()},
        "alerts": sorted((a for a in st.alerts.values() if a["status"] == "open"), key=lambda a: (-a["level"], -a["score"])),
        "crises": [c for c in st.crises.values() if c["status"] in ("proposed", "active")],
        "plans": [p for p in st.plans.values() if p["status"] != "closed"],
        "continuity": st.continuity, "scenarios": list(st.scenarios.values()), "sources": st.sources,
        "sitrep": st.sitrep, "llm": ctx.llm.status(), "agents": [a.info() for a in ctx.agents.values()],
        "casualties": st.casualties,
        "vehicles": [{k: v[k] for k in v if k not in ("first",)} for v in st.vehicles.values()],
        "usage": dict(st.usage, limits={k: ctx.cfg["cdse"][k] for k in ("monthly_requests", "monthly_pu", "budget_stop")}),
        "satellite": {"detections": st.sat_detections[:60], "hotspots": st.obs.get("hotspots", [])[:300],
                      "covered": sum(1 for x in st.sat.values() if x.get("s1") or x.get("s2")),
                      "scenes": sorted(({"site_id": sid, **sc} for sid, x in st.sat.items() for sc in x.get("scenes", [])),
                                       key=lambda x: x.get("start") or "", reverse=True)[:25],
                      "cdse": ctx.sources.has_cdse() or ctx.sources.sim, "firms": bool(ctx.cfg["firms"]["map_key"]) or ctx.sources.sim},
        "traffic": _traffic_state(),
        "ground": sorted(active(st.ground), key=lambda r: (-r["index"], -r["ts"]))[:300],
        "bus": [m for m in ctx.bus.log if m["seq"] > after][-120:], "quakes": st.obs.get("quakes", [])[:50],
    }


def _traffic_state():
    tr, st = ctx.agents["traffic"], ctx.state
    return {"incidents": [{k: v for k, v in i.items() if k != "pts"} for i in st.traffic["incidents"][:400]],
            "ts": st.traffic["ts"], "routes_ts": st.traffic["routes_ts"], "summary": tr.summary(),
            "usage": dict(tr.usage(), limits={k: ctx.cfg["traffic"][k] for k in ("daily_limit", "tile_daily_limit", "budget_stop")}),
            "tomtom": tr.has_key(), "nap": bool(ctx.cfg["nap"]["url"]), "sim": ctx.sources.sim}


@app.get("/api/site/{sid}")
def site(sid: str):
    s, st = _site(sid), ctx.state
    return {"site": s, "risk": st.risk.get(sid), "hazards": st.hazards.get(sid), "sat": st.sat.get(sid),
            "hotspots": [dict(f, km=round(dist_km(s["lat"], s["lon"], f["lat"], f["lon"]), 1)) for f in st.obs.get("hotspots", [])
                         if dist_km(s["lat"], s["lon"], f["lat"], f["lon"]) <= 25],
            "river": st.obs["rivers"].get(sid), "alert": st.alerts.get(sid), "history": st.history(sid),
            "ground": [dict(r, km=round(dist_km(s["lat"], s["lon"], r["lat"], r["lon"]), 1)) for r in active(st.ground)
                       if dist_km(s["lat"], s["lon"], r["lat"], r["lon"]) <= 30][:20],
            "traffic": [{k: v for k, v in i.items() if k not in ("pts", "line")} for i in
                        sorted(ctx.agents["traffic"].near(st.traffic["incidents"], s["lat"], s["lon"], 20), key=lambda i: i["km"])][:10]}


@app.post("/api/cycle")
async def cycle():
    return {"started": await ctx.agents["coordinator"].trigger()}


@app.post("/api/scenario")
async def scenario(body: dict = Body(...)):
    stage = body.get("stage", "forecast")
    if stage not in STAGES:
        raise HTTPException(400, "bad stage")
    key = body.get("key", "custom")
    if key not in SCENARIOS:
        _site(body.get("site_id"))
        if body.get("hazard") not in HAZARDS:
            raise HTTPException(400, "bad hazard")
    return {"id": await ctx.agents["coordinator"].scenario(key, stage, body.get("site_id"), body.get("hazard"), body.get("radius_km"))}


@app.delete("/api/scenario")
async def scenario_clear(id: str | None = None):
    await ctx.agents["coordinator"].clear_scenarios(id)
    return {"ok": True}


@app.post("/api/crisis")
async def crisis_manual(body: dict = Body(...)):
    _site(body.get("site_id"))
    if body.get("hazard") not in HAZARDS:
        raise HTTPException(400, "bad hazard")
    return {"id": await ctx.agents["coordinator"].manual_crisis(body["site_id"], body["hazard"])}


@app.post("/api/crisis/{cid}/{action}")
async def crisis_action(cid: str, action: str):
    if cid not in ctx.state.crises:
        raise HTTPException(404, "unknown crisis")
    co = ctx.agents["coordinator"]
    if action == "declare":
        ok = await co.declare(cid)
    elif action in ("dismiss", "close"):
        ok = await co.end(cid, "dismissed" if action == "dismiss" else "closed")
    else:
        raise HTTPException(400, "bad action")
    return {"ok": ok}


@app.post("/api/evac/{pid}/{action}")
async def evac_action(pid: str, action: str, body: dict | None = Body(None)):
    if pid not in ctx.state.plans:
        raise HTTPException(404, "unknown plan")
    if action == "briefing":
        return await ctx.agents["evacuation"].briefing(pid, _lang(body))
    if action not in ("approve", "pause", "resume", "cancel", "complete", "return", "close", "expand", "progress", "replan"):
        raise HTTPException(400, "bad action")
    await ctx.bus.publish("evac.command", "operator", {"plan_id": pid, "action": action, "args": body or {}},
                          {"bg": f"Оператор: {action} {pid}", "en": f"Operator: {action} {pid}"})
    return {"ok": True}


@app.post("/api/ask")
async def ask(body: dict = Body(...)):
    q = str(body.get("q", "")).strip()[:1000]
    if not q:
        raise HTTPException(400, "empty question")
    return await ctx.agents["coordinator"].ask(q, _lang(body))


@app.post("/api/sitrep")
async def sitrep(body: dict | None = Body(None)):
    return await ctx.agents["coordinator"].sitrep_ai(_lang(body))


@app.post("/api/site/{sid}/explain")
async def explain(sid: str, body: dict | None = Body(None)):
    s, st, lg = _site(sid), ctx.state, _lang(body)
    r, h = st.risk.get(sid), st.hazards.get(sid)
    if not r:
        raise HTTPException(409, "no assessment yet")
    hz = ", ".join(f"{LABELS['hazards'][k][lg]} {h[k]['now']:.2f}/{h[k]['h24']:.2f}/{h[k]['h72']:.2f}" for k in HAZARDS if max(h[k].values()) > 0.02)
    casc = st.sites[r["cascade"]["from"]]["name"][lg] if r["cascade"] else "-"
    fb = (f"{s['name'][lg]}: риск {r['now']} сега, {r['h24']} до 24 ч, {r['h72']} до 72 ч. Опасности (сега/24ч/72ч): {hz or 'няма значими'}. Каскадна зависимост: {casc}."
          if lg == "bg" else
          f"{s['name'][lg]}: risk {r['now']} now, {r['h24']} within 24 h, {r['h72']} within 72 h. Hazards (now/24h/72h): {hz or 'none significant'}. Cascade dependency: {casc}.")
    text, ai = await ctx.agents["risk"].think(
        f"{fb}\nSector: {LABELS['sectors'][s['sector']][lg]}. Missing inputs: {r['missing']}. Satellite: {st.sat.get(sid)}. "
        f"River: {st.obs['rivers'].get(sid)}. Exercise: {st.exercise()}.", lg, fb)
    return {"text": text, "ai": ai}


@app.post("/api/ground")
async def ground_push(body=Body(...)):
    """Push one reading or a list: {type, lat, lon, value, [ts, source, station, note, hazard, weight]} or site_id instead of lat/lon."""
    rows = body if isinstance(body, list) else [body]
    if not rows or len(rows) > 500:
        raise HTTPException(400, "1-500 readings")
    for r in rows:
        if not isinstance(r, dict) or r.get("type") not in TYPES:
            raise HTTPException(400, f"type must be one of {sorted(TYPES)}")
        if r.get("site_id"):
            s = _site(r["site_id"])
            r.setdefault("lat", s["lat"])
            r.setdefault("lon", s["lon"])
        try:
            float(r["lat"]), float(r["lon"]), float(r["value"])
        except (KeyError, TypeError, ValueError):
            raise HTTPException(400, "lat, lon and value must be numbers")
        if r["type"] in ("citizen_report", "traffic_event") and r.get("hazard") not in HAZARDS:
            raise HTTPException(400, f"{r['type']} needs a valid hazard")
    await ctx.bus.publish("ground.push", "operator", {"readings": rows}, {"bg": f"Наземни показания: {len(rows)}", "en": f"Ground readings: {len(rows)}"})
    return {"ok": True, "n": len(rows)}


@app.delete("/api/ground")
async def ground_delete(id: str):
    if ctx.state.ground.pop(id, None) is None:
        raise HTTPException(404, "unknown reading")
    ctx.state.save()
    await ctx.agents["ground"].say("ground.changed", {}, "Наземно показание е премахнато", "Ground reading removed")
    return {"ok": True}


@app.post("/api/casualty/whatif")
async def casualty_whatif(body: dict = Body(...)):
    _site(body.get("site_id"))
    if body.get("hazard") not in HAZARDS:
        raise HTTPException(400, "bad hazard")
    x = max(0.0, min(1.0, float(body.get("intensity", 0.95))))
    est = ctx.agents["casualty"].whatif(body["site_id"], body["hazard"], x, float(body.get("lead_h", 0)), body.get("radius_km"))
    if est is None:
        return {"supported": False}
    if body.get("explain"):
        fb = str({k: v for k, v in est.items() if k != "towns"})
        est["text"], est["ai"] = await ctx.agents["casualty"].think(f"Casualty estimate: {est}", _lang(body), fb)
    return dict(est, supported=True)


@app.post("/api/site/{sid}/satellite")
async def site_satellite(sid: str):
    """Ask the Observer for fresh Sentinel products over one site now."""
    _site(sid)
    await ctx.bus.publish("sat.request", "operator", {"site_ids": [sid]},
                          {"bg": f"Оператор: заявка за сателитни продукти – {ctx.state.sites[sid]['name']['bg']}",
                           "en": f"Operator: satellite products requested – {ctx.state.sites[sid]['name']['en']}"})
    return {"ok": True}


@app.get("/api/site/{sid}/imagery")
async def site_imagery(sid: str, product: str = "s2_true", refresh: bool = False, cached: bool = False):
    """Before/after satellite images of one site. Renders on first request (a few seconds live)."""
    s = _site(sid)
    if product not in IMG_PRODUCTS:
        raise HTTPException(400, f"product must be one of {sorted(IMG_PRODUCTS)}")
    rec = await ctx.imagery.get(s, product, refresh=refresh, cached_only=cached)
    for phase in ("before", "after"):
        if rec.get(phase):
            rec[phase] = dict(rec[phase], url=f"/api/imagery/{rec[phase]['file']}")
    return rec


@app.get("/api/imagery/{name}")
def imagery_file(name: str):
    path = ctx.imagery.path(name)
    if not path:
        raise HTTPException(404, "no such image")
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "max-age=3600"})


# ---- road traffic ------------------------------------------------------------------------------
@app.post("/api/traffic/refresh")
async def traffic_refresh():
    """Operator: fetch incidents and evacuation-route speeds now (runs until the daily free tier is used up)."""
    await ctx.bus.publish("traffic.refresh", "operator", {}, {"bg": "Оператор: обнови пътната обстановка", "en": "Operator: refresh road traffic"})
    return {"ok": True}


@app.get("/api/traffic/tile/{kind}/{z}/{x}/{y}.png")
async def traffic_tile(kind: str, z: int, x: int, y: int):
    if kind not in ("flow", "incidents") or not (0 <= z <= 22) or not (0 <= x < 2 ** z) or not (0 <= y < 2 ** z):
        raise HTTPException(400, "bad tile")
    png = await ctx.agents["traffic"].tile(kind, z, x, y)
    if png is None:
        raise HTTPException(404, "no traffic tile (no TomTom key, budget used or upstream error)")
    return Response(png, media_type="image/png", headers={"Cache-Control": "max-age=300"})


# ---- GNSS tracking of evacuation vehicles ----------------------------------------------------
def _check_token(req: Request):
    tok = ctx.cfg["tracking"]["token"]
    if tok and req.query_params.get("token") != tok and req.headers.get("x-kriza-token") != tok:
        raise HTTPException(401, "bad or missing token")


def _num(x, name):
    try:
        return float(x)
    except (TypeError, ValueError):
        raise HTTPException(400, f"{name} must be a number")


def _ts(x):
    if x in (None, ""):
        return time.time()
    try:
        v = float(x)
        return v / 1000 if v > 1e11 else v                       # milliseconds or seconds
    except ValueError:
        from datetime import datetime
        return datetime.fromisoformat(str(x).replace("Z", "+00:00")).timestamp()


async def _publish(fixes):
    await ctx.bus.publish("tracking.fix", "device", {"fixes": fixes}, {"bg": f"GNSS позиции: {len(fixes)}", "en": f"GNSS fixes: {len(fixes)}"})


@app.post("/api/tracking")
async def tracking_push(req: Request, body=Body(...)):
    """One fix or a list: {id, lat, lon, [ts, speed_kmh, heading, accuracy_m, kind, name, passengers, plan_id, gnss, batt]}."""
    _check_token(req)
    rows = body if isinstance(body, list) else [body]
    if not rows or len(rows) > 500:
        raise HTTPException(400, "1-500 fixes")
    fixes = []
    for r in rows:
        if not isinstance(r, dict) or not str(r.get("id", "")).strip():
            raise HTTPException(400, "each fix needs an id")
        f = {"id": str(r["id"])[:40], "lat": _num(r.get("lat"), "lat"), "lon": _num(r.get("lon"), "lon"), "ts": _ts(r.get("ts")),
             "source": str(r.get("source", "api"))[:30]}
        if not (-90 <= f["lat"] <= 90 and -180 <= f["lon"] <= 180):
            raise HTTPException(400, "lat/lon out of range")
        for k in ("speed_kmh", "heading", "accuracy_m", "batt"):
            if r.get(k) is not None:
                f[k] = _num(r[k], k)
        for k in ("name", "gnss", "plan_id"):
            if r.get(k):
                f[k] = str(r[k])[:60]
        if r.get("kind") in VEHICLE_KINDS:
            f["kind"] = r["kind"]
        if r.get("passengers") is not None:
            f["passengers"] = int(_num(r["passengers"], "passengers"))
        fixes.append(f)
    await _publish(fixes)
    return {"ok": True, "n": len(fixes)}


@app.api_route("/api/tracking/osmand/{token}", methods=["GET", "POST"])
async def tracking_osmand_token(token: str, req: Request):
    """Same as /api/tracking/osmand with the token in the path, for apps that cannot add it to the query string."""
    tok = ctx.cfg["tracking"]["token"]
    if tok and token != tok:
        raise HTTPException(401, "bad token")
    return await tracking_osmand(req, checked=True)


@app.api_route("/api/tracking/osmand", methods=["GET", "POST"])
async def tracking_osmand(req: Request, checked: bool = False):
    """OsmAnd protocol as sent by Traccar Client and OsmAnd: ?id=..&lat=..&lon=..&timestamp=..&speed=..&bearing=..&accuracy=..&batt=..
    Also accepts the JSON body of newer Traccar Client versions ({device_id, location: {coords, timestamp, battery}})."""
    if not checked:
        _check_token(req)
    q = dict(req.query_params)
    if req.method == "POST":
        ctype = req.headers.get("content-type", "")
        if "json" in ctype:
            j = await req.json()
            loc = j.get("location") or {}
            c = loc.get("coords") or {}
            q.update({"id": j.get("device_id") or q.get("id"), "lat": c.get("latitude"), "lon": c.get("longitude"),
                      "timestamp": loc.get("timestamp"), "bearing": c.get("heading"), "accuracy": c.get("accuracy"),
                      "batt": (loc.get("battery") or {}).get("level")})
            if c.get("speed") is not None and c["speed"] >= 0:
                q["speed_ms"] = c["speed"]                           # this format reports m/s
        else:
            q.update({k: v for k, v in (await req.form()).items()})
    vid = q.get("id") or q.get("deviceid")
    if not vid or q.get("lat") in (None, "") or q.get("lon") in (None, ""):
        raise HTTPException(400, "id, lat and lon are required")
    f = {"id": str(vid)[:40], "lat": _num(q["lat"], "lat"), "lon": _num(q["lon"], "lon"), "ts": _ts(q.get("timestamp")), "source": "osmand"}
    unit = {"knots": 1.852, "kmh": 1.0, "ms": 3.6}[ctx.cfg["tracking"]["osmand_speed_unit"]]
    if q.get("speed_ms") not in (None, ""):
        f["speed_kmh"] = float(q["speed_ms"]) * 3.6
    elif q.get("speed") not in (None, ""):
        f["speed_kmh"] = _num(q["speed"], "speed") * unit
    for src, dst in (("bearing", "heading"), ("heading", "heading"), ("accuracy", "accuracy_m"), ("batt", "batt")):
        if q.get(src) not in (None, ""):
            f[dst] = _num(q[src], src)
    if f.get("batt") is not None and f["batt"] <= 1:
        f["batt"] *= 100
    for k in ("name", "kind", "passengers", "gnss"):
        if q.get(k):
            f[k] = int(q[k]) if k == "passengers" else str(q[k])[:60]
    await _publish([f])
    return PlainTextResponse("OK")


@app.post("/api/tracking/{vid}")
async def tracking_assign(vid: str, body: dict = Body(...)):
    """Operator: name a vehicle, set its type, plan or passengers on board."""
    if vid not in ctx.state.vehicles:
        raise HTTPException(404, "unknown vehicle")
    p = {"id": vid}
    if body.get("kind") in VEHICLE_KINDS:
        p["kind"] = body["kind"]
    if body.get("name"):
        p["name"] = str(body["name"])[:40]
    if "plan_id" in body:
        p["plan_id"] = body["plan_id"] if body["plan_id"] in ctx.state.plans else None
    if body.get("passengers") is not None:
        p["passengers"] = max(0, int(_num(body["passengers"], "passengers")))
    await ctx.bus.publish("tracking.assign", "operator", p, {"bg": f"Оператор: превозно средство {vid}", "en": f"Operator: vehicle {vid}"})
    return {"ok": True}


@app.delete("/api/tracking/{vid}")
def tracking_delete(vid: str):
    if ctx.state.vehicles.pop(vid, None) is None:
        raise HTTPException(404, "unknown vehicle")
    ctx.state.save()
    return {"ok": True}
