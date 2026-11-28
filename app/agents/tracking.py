import asyncio
import math
import random
import time

from ..geo import bearing, dist_km
from .base import Agent

AT_ORIGIN_KM, AT_SHELTER_KM = 2.0, 3.0
KINDS = {"bus": {"bg": "автобус", "en": "bus"}, "ambulance": {"bg": "линейка", "en": "ambulance"},
         "team": {"bg": "екип", "en": "team"}, "car": {"bg": "автомобил", "en": "car"}, "person": {"bg": "човек", "en": "person"}}


class EvacuationTracking(Agent):
    """Agent 10 - live positions of evacuation vehicles and teams from GNSS receivers (Galileo/GPS).

    Every fix says where a vehicle is: loading at a settlement, en route (with ETA), at a shelter, stopped inside
    the danger zone, or silent. A real vehicle that drives from a settlement in the plan to one of its shelters
    with passengers on board adds those people to the plan's evacuated count.
    In exercises, simulated buses drive the planned routes; they are shown but never change the counts.
    """
    name = "tracking"
    title = {"bg": "Проследяване на евакуацията (GNSS)", "en": "Evacuation tracking (GNSS)"}
    role = "You are an evacuation logistics officer reading live vehicle positions."
    topics = ("tracking.fix", "tracking.assign")

    def __init__(self, ctx):
        super().__init__(ctx)
        self.sim_paths = {}

    # ---- helpers ------------------------------------------------------------------------
    def _plans(self):
        return [p for p in self.state.plans.values() if p["status"] in ("active", "paused") and p["mode"] == "evacuate"]

    def _auto_plan(self, v):
        best, bd = None, 60.0
        for p in self._plans():
            for t in p["tasks"]:
                for lat, lon in [(t["lat"], t["lon"])] + [(d["lat"], d["lon"]) for d in t["dests"]]:
                    d = dist_km(v["lat"], v["lon"], lat, lon)
                    if d < bd:
                        best, bd = p, d
        return best

    def _log(self, plan, bg, en):
        plan["log"].append({"ts": time.time(), "bg": bg, "en": en})
        del plan["log"][:-30]

    # ---- one position fix -----------------------------------------------------------------
    async def fix(self, f: dict):
        st, now = self.state, time.time()
        v = st.vehicles.get(f["id"]) or {"id": f["id"], "name": f.get("name") or f["id"], "kind": f.get("kind", "bus"),
                                         "track": [], "trip": None, "delivered": 0, "trips": 0, "first": now, "alerts": []}
        prev = (v.get("lat"), v.get("lon"), v.get("ts"))
        v.update(lat=float(f["lat"]), lon=float(f["lon"]), ts=float(f.get("ts") or now), source=f.get("source", "api"),
                 sim=bool(f.get("sim")), accuracy_m=f.get("accuracy_m"), batt=f.get("batt"), gnss=f.get("gnss") or v.get("gnss"))
        for k in ("name", "kind", "plan_id"):
            if f.get(k):
                v[k] = f[k]
        if f.get("passengers") is not None:
            v["passengers"] = max(0, int(f["passengers"]))
        if f.get("speed_kmh") is not None:
            v["speed_kmh"] = float(f["speed_kmh"])
        elif prev[0] is not None and v["ts"] > prev[2]:
            v["speed_kmh"] = dist_km(prev[0], prev[1], v["lat"], v["lon"]) / ((v["ts"] - prev[2]) / 3600)
        v["heading"] = f.get("heading") if f.get("heading") is not None else (
            bearing(prev[0], prev[1], v["lat"], v["lon"]) if prev[0] is not None and dist_km(prev[0], prev[1], v["lat"], v["lon"]) > 0.05 else v.get("heading"))
        v["track"] = (v["track"] + [[round(v["lat"], 5), round(v["lon"], 5), round(v["ts"])]])[-40:]
        plan = st.plans.get(v.get("plan_id")) if v.get("plan_id") else None
        if not plan or plan["status"] not in ("active", "paused"):
            plan = self._auto_plan(v)
            v["plan_id"] = plan["id"] if plan else None
        self._where(v, plan, now)
        st.vehicles[v["id"]] = v

    def _where(self, v, plan, now):
        v["state"], v["at"], v["to"], v["eta_min"] = "free", None, None, None
        if not plan:
            return
        origin = min(((dist_km(v["lat"], v["lon"], t["lat"], t["lon"]), t) for t in plan["tasks"]), default=(1e9, None), key=lambda x: x[0])
        dests = [(dist_km(v["lat"], v["lon"], d["lat"], d["lon"]), d, t) for t in plan["tasks"] for d in t["dests"]]
        shelter = min(dests, default=(1e9, None, None), key=lambda x: x[0])
        if origin[0] <= AT_ORIGIN_KM:
            v["state"], v["at"] = "loading", origin[1]["name"]
            if v.get("passengers", 0) > 0:
                v["trip"] = {"from": origin[1]["town_id"], "from_name": origin[1]["name"], "start": now, "pax": v["passengers"]}
        elif shelter[0] <= AT_SHELTER_KM:
            v["state"], v["at"] = "shelter", shelter[1]["name"]
            trip = v.get("trip")
            if trip and v.get("passengers", 0) > 0:
                task = next((t for t in plan["tasks"] if t["town_id"] == trip["from"]), None)
                v["trips"] += 1
                v["delivered"] += v["passengers"]
                if task and not v["sim"]:                 # real arrivals count; simulated buses only illustrate
                    add = min(v["passengers"], task["people"] - int(task["evacuated"]))
                    task["evacuated"] = int(task["evacuated"]) + max(0, add)
                    task["status"] = "done" if task["evacuated"] >= task["people"] else "moving"
                    self._log(plan, f"{v['name']}: {v['passengers']} души от {trip['from_name']['bg']} пристигнаха в {shelter[1]['name']['bg']} (GNSS)",
                              f"{v['name']}: {v['passengers']} people from {trip['from_name']['en']} arrived at {shelter[1]['name']['en']} (GNSS)")
                    self.ctx.agents["evacuation"]._totals(plan)
                    self.ctx.agents["evacuation"]._finish(plan)
                v["passengers"], v["trip"] = 0, None
        else:
            trip = v.get("trip")
            target = None
            if trip:
                task = next((t for t in plan["tasks"] if t["town_id"] == trip["from"]), None)
                if task and task["dests"]:
                    target = min(task["dests"], key=lambda d: dist_km(v["lat"], v["lon"], d["lat"], d["lon"]))
            target = target or shelter[1]
            km = dist_km(v["lat"], v["lon"], target["lat"], target["lon"]) * 1.3
            v["state"], v["to"] = "enroute", target["name"]
            v["eta_min"] = round(km / max(v.get("speed_kmh") or 0, 20) * 60)
        # stopped inside the danger zone for more than 10 minutes (not while loading)
        inside = dist_km(v["lat"], v["lon"], plan["lat"], plan["lon"]) <= plan["radius_km"]
        if inside and v["state"] != "loading" and (v.get("speed_kmh") or 0) < 3:
            v.setdefault("stopped_since", now)
            if now - v["stopped_since"] > 600 and "stuck" not in v["alerts"]:
                v["alerts"].append("stuck")
                self._log(plan, f"ВНИМАНИЕ: {v['name']} стои в опасната зона над 10 мин", f"WARNING: {v['name']} stopped inside the danger zone for over 10 min")
        else:
            v.pop("stopped_since", None)
            if "stuck" in v["alerts"]:
                v["alerts"].remove("stuck")
        v["inside"] = inside

    async def handle(self, msg):
        p = msg["payload"]
        if msg["topic"] == "tracking.fix":
            for f in p["fixes"]:
                await self.fix(f)
            self.state.save()
            if not all(f.get("sim") for f in p["fixes"]):
                f = p["fixes"][-1]
                v = self.state.vehicles[f["id"]]
                where = {"loading": ("товари в", "loading at"), "shelter": ("в пункт за настаняване", "at shelter"),
                         "enroute": ("пътува към", "en route to"), "free": ("свободен", "free")}[v["state"]]
                place = v.get("at") or v.get("to") or {"bg": "", "en": ""}
                await self.say("tracking.update", {"id": v["id"]}, f"GNSS: {v['name']} {where[0]} {place['bg']}".strip(),
                               f"GNSS: {v['name']} {where[1]} {place['en']}".strip())
        else:
            v = self.state.vehicles.get(p["id"])
            if v:
                for k in ("name", "kind", "plan_id", "passengers"):
                    if k in p:
                        v[k] = p[k]
                self._where(v, self.state.plans.get(v.get("plan_id")), time.time())
                self.state.save()

    # ---- background: silent vehicles, simulated buses ------------------------------------------
    async def ticker(self):
        while True:
            await asyncio.sleep(2)
            now, stale = time.time(), self.cfg["tracking"]["stale_min"] * 60
            for v in self.state.vehicles.values():
                v["silent"] = now - v.get("ts", 0) > stale
            if self.cfg["tracking"]["simulate"]:
                await self._simulate()

    async def _simulate(self):
        """Exercise only: a few buses per settlement shuttle along the planned routes."""
        st = self.state
        live_ids = set()
        speed = self.cfg["general"]["exercise_speed"]
        for plan in self._plans():
            if not plan["exercise"]:
                continue
            for t in plan["tasks"]:
                if not t["dests"] or t["evacuated"] >= t["people"]:
                    continue
                for k in range(min(3, max(1, math.ceil(t["people"] / 4000)))):
                    vid = f"SIM-{plan['id']}-{t['town_id']}-{k + 1}"
                    live_ids.add(vid)
                    d = t["dests"][k % len(t["dests"])]
                    path = self.sim_paths.setdefault(vid, {"pos": random.random() * 0.3, "dir": 1, "pax": 50})
                    if plan["status"] == "active":
                        km = dist_km(t["lat"], t["lon"], d["lat"], d["lon"]) * 1.3
                        path["pos"] = min(1.0, max(0.0, path["pos"] + path["dir"] * (speed * 2) / max(km, 1)))   # 60 km/h exercise time
                    pos = path["pos"]
                    lat = t["lat"] + (d["lat"] - t["lat"]) * pos + random.uniform(-4e-4, 4e-4)
                    lon = t["lon"] + (d["lon"] - t["lon"]) * pos + random.uniform(-4e-4, 4e-4)
                    await self.fix({"id": vid, "name": f"{t['name']['en'][:10]} {k + 1}", "kind": "bus", "lat": lat, "lon": lon,
                                    "plan_id": plan["id"], "passengers": 50 if path["dir"] == 1 else 0,
                                    "speed_kmh": 60 if plan["status"] == "active" else 0, "accuracy_m": 4, "gnss": "GAL+GPS",
                                    "source": "simulation", "sim": True})
                    if path["pos"] >= 1:          # arrival recorded with passengers on board, then turn back
                        path["dir"] = -1
                    elif path["pos"] <= 0:
                        path["dir"] = 1
        for vid in [v for v in st.vehicles if v.startswith("SIM-") and v not in live_ids]:
            del st.vehicles[vid]
            self.sim_paths.pop(vid, None)
