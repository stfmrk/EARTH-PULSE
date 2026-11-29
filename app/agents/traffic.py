import asyncio
import time
from datetime import datetime, timezone

import httpx

from ..geo import dist_km
from ..sources import BBOX
from ..traffic import (JAM_RATIO, SLOW_RATIO, TT_FIELDS, TT_FLOW, TT_INCIDENTS, TT_TILE, near_segment, parse_datex,
                       parse_flow, parse_incidents, sim_background, sim_flow, sim_scenario, useful_tiles)
from .base import Agent

FRACS = ((0.15, 0.3), (0.6, 0.7))      # sample points along each evacuation route: (position, weight) - town exit, main road
TILE_TTL, TILE_CACHE = 300, 800


class TrafficMonitor(Agent):
    """Agent 11 - road traffic: incidents across the country and live speeds on evacuation routes.

    Road closures become road_closed ground readings, so the Evacuation controller sees blocked routes and re-plans
    around them. Flooding, ice and wind on roads are weak evidence for the hazard model. Every route of an evacuation
    plan gets a live state (free / slow / jam / closed) and a traffic-adjusted ETA.
    """
    name = "traffic"
    title = {"bg": "Пътна обстановка (трафик)", "en": "Road traffic"}
    role = ("You are a traffic police liaison in a crisis operations room. Say which evacuation routes are blocked or "
            "congested and what to do about it (re-plan, traffic control at exits, contraflow). Use only the data given.")
    topics = ("tick", "evac.plan", "evac.update", "traffic.refresh", "scenario.changed")

    def __init__(self, ctx):
        super().__init__(ctx)
        self.real: list = []               # incidents from the last live fetch (TomTom + NAP)
        self.last_sweep = self.last_routes = 0.0
        self.flow_cache: dict = {}
        self.tile_cache: dict = {}
        self.state.traffic = {"incidents": [], "ts": 0, "routes_ts": 0}

    # ---- config / quota --------------------------------------------------------------------
    @property
    def tc(self):
        return self.cfg["traffic"]

    def has_key(self) -> bool:
        return bool(self.tc["tomtom_key"])

    def usage(self) -> dict:
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        u = self.state.tusage
        if u.get("day") != day:
            u.clear()
            u.update(day=day, requests=0, tiles=0, incidents=0, flow=0, paused=0)
        return u

    def _ok(self, n=1, operator=False) -> bool:
        """Routine work stops at budget_stop of the daily free tier; operator refreshes run until it is used up."""
        u = self.usage()
        ok = (u["requests"] + n) / max(1, self.tc["daily_limit"]) <= (1.0 if operator else self.tc["budget_stop"])
        if not ok:
            u["paused"] += 1
        return ok

    def _count(self, kind):
        u = self.usage()
        u["requests"] += 1
        u[kind] += 1

    def _status(self, name, ok, detail, count=0, off=False, sim=False):
        self.state.sources[name] = {"ok": ok, "detail": detail, "count": count, "ts": time.time(), "sim": sim, "off": off}

    # ---- country sweep: incidents ------------------------------------------------------------
    async def _fetch_live(self, operator=False):
        st, out = self.state, []
        if self.ctx.sources.sim:
            self.real = sim_background(int(time.time() // 3600))
            self._status("traffic_incidents", True, "SIMULATED feed (mode=sim)", len(self.real), sim=True)
            return
        async with httpx.AsyncClient(timeout=30, headers={"User-Agent": "kriza-agents/1.0 (crisis monitoring)"}) as client:
            if self.has_key():
                pts = [(s["lat"], s["lon"]) for s in st.sites.values()] + [(t["lat"], t["lon"]) for t in st.towns.values()]
                tl = useful_tiles(BBOX, pts)
                if not self._ok(len(tl), operator):
                    self._status("traffic_incidents", True, "paused: daily TomTom budget reached", len([i for i in self.real if i["source"] == "TomTom"]))
                else:
                    got, err = [], None
                    for t in tl:
                        try:
                            r = await client.get(TT_INCIDENTS, params={"key": self.tc["tomtom_key"], "bbox": ",".join(map(str, t)), "fields": TT_FIELDS,
                                                                       "language": "en-GB", "timeValidityFilter": "present"})
                            self._count("incidents")
                            r.raise_for_status()
                            got += parse_incidents(r.json())
                        except Exception as e:     # one bad tile must not drop the rest
                            err = f"{type(e).__name__}: {e}"[:160]
                    out += got
                    self._status("traffic_incidents", err is None or bool(got), f"TomTom Incident Details v5 ({len(tl)} tiles)" + (f" – {err}" if err else ""), len(got))
            else:
                self._status("traffic_incidents", False, "needs a TomTom key in config.toml [traffic]", 0, off=True)
            n = self.cfg["nap"]
            if n["url"]:
                try:
                    hdr = {n["key_header"]: n["key"]} if n["key"] and n["key_header"] else {}
                    prm = {n["key_param"]: n["key"]} if n["key"] and n["key_param"] else {}
                    r = await client.get(n["url"], headers=hdr, params=prm)
                    r.raise_for_status()
                    got = parse_datex(r.text)
                    out += got
                    self._status("traffic_nap", True, "Bulgarian NAP DATEX II (parser not yet validated on the live feed)", len(got))
                except Exception as e:
                    self._status("traffic_nap", False, f"{type(e).__name__}: {e}"[:160])
        self.real = out

    def _compose(self):
        """Live incidents plus the road events of exercise scenarios, inside Bulgaria, de-duplicated."""
        st = self.state
        towns = list(st.towns.values())
        inc = self.real + [e for sc in st.scenarios.values() for e in sim_scenario(sc, towns)]
        seen, out = set(), []
        for i in inc:
            if i["id"] in seen or not (BBOX["minlat"] <= i["lat"] <= BBOX["maxlat"] and BBOX["minlon"] <= i["lon"] <= BBOX["maxlon"]):
                continue
            seen.add(i["id"])
            out.append(i)
        out.sort(key=lambda i: (-(i["code"] == "road_closed"), -i["magnitude"], -i["delay_s"]))
        st.traffic.update(incidents=out, ts=time.time())
        return out

    def _sync_ground(self, incidents) -> bool:
        """Closures -> road_closed readings (one per ~2 km of closed road); road flooding/ice/wind -> traffic_event."""
        st, g = self.state, self.ctx.agents["ground"]
        want = {}
        for i in incidents:
            base = {"source": i["source"], "station": (i["roads"] or [i["from"]])[0] if (i["roads"] or i["from"]) else "",
                    "note": f"{i['label']['en']}: {i['from']} → {i['to']} {i['desc']}".strip()[:200], "sim": i["sim"]}
            if i["code"] == "road_closed":
                for k, (lat, lon) in enumerate(i["pts"]):
                    want[f"traffic:{i['id']}:{k}"] = dict(base, type="road_closed", lat=lat, lon=lon, value=1)
            if i["hazard"]:
                want[f"traffic:{i['id']}:h"] = dict(base, type="traffic_event", hazard=i["hazard"], lat=i["lat"], lon=i["lon"],
                                                    value=1, weight=self.tc["event_weight"])
        have = {k for k in st.ground if k.startswith("traffic:") and not k.startswith("traffic:flow:")}
        for k in have - set(want):
            del st.ground[k]
        for k, r in want.items():
            g.store(dict(r, id=k))
        return have != set(want)

    async def sweep(self, operator=False, fetch=True):
        if fetch:
            await self._fetch_live(operator)
            self.last_sweep = time.time()
        inc = self._compose()
        changed = self._sync_ground(inc)
        self._tag_routes()
        self.state.save()
        closed = sum(1 for i in inc if i["code"] == "road_closed")
        sim = sum(1 for i in inc if i["sim"])
        await self.say("traffic.ready", {"n": len(inc), "closed": closed},
                       f"Пътна обстановка: {len(inc)} събития, {closed} затворени пътя" + (f" ({sim} симулирани)" if sim else ""),
                       f"Road traffic: {len(inc)} incidents, {closed} road closures" + (f" ({sim} simulated)" if sim else ""))
        if changed:
            await self.say("ground.changed", {"source": "traffic"}, "Затворените пътища са обновени – проверка на маршрутите",
                           "Road closures updated – checking evacuation routes")

    # ---- evacuation routes: live flow ---------------------------------------------------------
    def _plans(self):
        return [p for p in self.state.plans.values() if p["status"] in ("proposed", "active", "paused") and p["mode"] == "evacuate"]

    def _tag_routes(self):
        inc = self.state.traffic["incidents"]
        for p in self._plans():
            for t in p["tasks"]:
                for d in t["dests"]:
                    d["incidents"] = [{"id": i["id"], "code": i["code"], "label": i["label"], "sim": i["sim"]}
                                      for i in inc if near_segment(i, t["lat"], t["lon"], d["lat"], d["lon"])][:4]

    def _log(self, plan, bg, en):
        plan["log"].append({"ts": time.time(), "bg": bg, "en": en})
        del plan["log"][:-30]

    async def routes(self, operator=False):
        plans = self._plans()
        self.last_routes = time.time()
        if not plans:
            return
        st, now, live_n, cap = self.state, time.time(), 0, self.tc["flow_points"] * (3 if operator else 1)
        sim_all = self.ctx.sources.sim
        flow_closed, events = {}, []
        async with httpx.AsyncClient(timeout=20) as client:
            for p in plans:
                live = not (sim_all or p["exercise"])
                tasks = sorted((t for t in p["tasks"] if t["dests"]), key=lambda t: (t["wave"], -t["people"]))
                for t in tasks:
                    for d in t["dests"]:
                        samples = []
                        for frac, w in FRACS:
                            lat, lon = t["lat"] + (d["lat"] - t["lat"]) * frac, t["lon"] + (d["lon"] - t["lon"]) * frac
                            if not live:
                                s = sim_flow(p, t, frac, now)
                            else:
                                key = f"{lat:.3f},{lon:.3f}"
                                hit = self.flow_cache.get(key)
                                s = hit[1] if hit and now - hit[0] < self.tc["flow_cache_min"] * 60 else None
                                if s is None and self.has_key() and live_n < cap and t["evacuated"] < t["people"] and self._ok(1, operator):
                                    try:
                                        r = await client.get(TT_FLOW, params={"key": self.tc["tomtom_key"], "point": f"{lat:.5f},{lon:.5f}", "unit": "KMPH"})
                                        self._count("flow")
                                        live_n += 1
                                        r.raise_for_status()
                                        s = parse_flow(r.json())
                                        self.flow_cache[key] = (now, s)
                                    except Exception as e:
                                        self._status("traffic_flow", False, f"{type(e).__name__}: {e}"[:160])
                                if s and s["closed"]:
                                    flow_closed[f"traffic:flow:{key}"] = (lat, lon)
                            if s:
                                samples.append((s, w))
                        events += self._route_state(p, t, d, samples, now)
                self._plan_summary(p, now)
        if live_n:
            self._status("traffic_flow", True, "TomTom Flow Segment Data v4", live_n)
        elif sim_all or all(p["exercise"] for p in plans):
            self._status("traffic_flow", True, "SIMULATED flow (exercise plans)", sum(len(t["dests"]) for p in plans for t in p["tasks"]), sim=True)
        elif not self.has_key() and not sim_all and any(not p["exercise"] for p in plans):
            self._status("traffic_flow", False, "needs a TomTom key in config.toml [traffic]", 0, off=True)
        changed = self._sync_flow_closures(flow_closed)
        self._tag_routes()
        st.traffic["routes_ts"] = now
        st.save()
        for p, bg, en in events[:5]:
            await self.say("traffic.route", {"plan_id": p["id"]}, bg, en)
        if changed:
            await self.say("ground.changed", {"source": "traffic"}, "Пътен поток: затворен участък на маршрут", "Traffic flow: closed segment on a route")

    def _route_state(self, plan, task, dest, samples, now) -> list:
        old = (dest.get("traffic") or {}).get("state")
        if not samples:
            dest["traffic"], dest["eta_live_min"] = None, None
            return []
        closed = any(s["closed"] for s, _ in samples)
        wsum = sum(w for _, w in samples)
        eff = wsum / sum(w / max(0.1, s["ratio"]) for s, w in samples)                    # weighted harmonic mean of current/free
        speed = wsum / sum(w / max(5.0, s["speed"]) for s, w in samples)                  # route speed now, km/h
        state = "closed" if closed else "jam" if eff < JAM_RATIO else "slow" if eff < SLOW_RATIO else "free"
        dest["traffic"] = {"state": state, "ratio": round(eff, 2), "min_ratio": min(s["ratio"] for s, _ in samples),
                           "speed": round(speed), "samples": [[s["speed"], s["free"]] for s, _ in samples],
                           "closed": closed, "ts": now, "sim": any(s.get("sim") for s, _ in samples), "n": len(samples)}
        dest["eta_live_min"] = None if closed else round(dest["km"] / speed * 60)          # km already includes the road factor
        if state in ("jam", "closed") and old != state and task["evacuated"] < task["people"]:
            sbg = {"jam": "задръстване", "closed": "затворен участък"}[state]
            fr, to = task["name"], dest["name"]
            bg = f"Маршрут {fr['bg']} → {to['bg']}: {sbg}" + ("" if closed else f", скорост {dest['traffic']['speed']} км/ч, ETA ~{dest['eta_live_min']} мин")
            en = f"Route {fr['en']} → {to['en']}: {state}" + ("" if closed else f", speed {dest['traffic']['speed']} km/h, ETA ~{dest['eta_live_min']} min")
            self._log(plan, bg + " (трафик)", en + " (traffic)")
            return [(plan, f"План {plan['id']}: {bg}", f"Plan {plan['id']}: {en}")]
        return []

    @staticmethod
    def _plan_summary(plan, now):
        ds = [d for t in plan["tasks"] if t["evacuated"] < t["people"] for d in t["dests"]]
        tr = [d["traffic"] for d in ds if d.get("traffic")]
        plan["traffic"] = {"ts": now, "routes": len(ds), "checked": len(tr),
                           "free": sum(1 for x in tr if x["state"] == "free"), "slow": sum(1 for x in tr if x["state"] == "slow"),
                           "jam": sum(1 for x in tr if x["state"] == "jam"), "closed": sum(1 for x in tr if x["state"] == "closed"),
                           "incidents": sum(len(d.get("incidents") or []) for d in ds), "sim": any(x["sim"] for x in tr),
                           "worst": min((x["ratio"] for x in tr), default=None)}

    def _sync_flow_closures(self, closed: dict) -> bool:
        st, g = self.state, self.ctx.agents["ground"]
        sampled = {f"traffic:flow:{k}" for k in self.flow_cache}
        changed = False
        for k in [k for k in st.ground if k.startswith("traffic:flow:")]:
            if k in sampled and k not in closed:      # re-sampled and open again
                del st.ground[k]
                changed = True
        for k, (lat, lon) in closed.items():
            changed |= k not in st.ground
            g.store({"id": k, "type": "road_closed", "lat": lat, "lon": lon, "value": 1, "source": "TomTom flow", "note": "roadClosure on flow segment"})
        return changed

    # ---- map tiles (proxy keeps the key on the server) ------------------------------------------
    async def tile(self, kind: str, z: int, x: int, y: int):
        if not self.has_key():
            return None
        key, now = f"{kind}/{z}/{x}/{y}", time.time()
        hit = self.tile_cache.get(key)
        if hit and now - hit[0] < TILE_TTL:
            return hit[1]
        u = self.usage()
        if u["tiles"] >= self.tc["tile_daily_limit"]:
            return None
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.get(TT_TILE[kind].format(z=z, x=x, y=y), params={"key": self.tc["tomtom_key"]})
        u["tiles"] += 1
        if r.status_code != 200 or not r.headers.get("content-type", "").startswith("image"):
            return None
        if len(self.tile_cache) >= TILE_CACHE:
            for k in sorted(self.tile_cache, key=lambda k: self.tile_cache[k][0])[:TILE_CACHE // 4]:
                del self.tile_cache[k]
        self.tile_cache[key] = (now, r.content)
        return r.content

    # ---- loop ------------------------------------------------------------------------------------
    async def handle(self, msg):
        topic = msg["topic"]
        if topic == "tick":
            if time.time() - self.last_sweep >= self.tc["sweep_minutes"] * 60:
                await self.sweep()
        elif topic == "traffic.refresh":
            await self.sweep(operator=True)
            await self.routes(operator=True)
        elif topic == "scenario.changed":
            await self.sweep(fetch=False)
        elif topic in ("evac.plan", "evac.update"):
            self._tag_routes()
            await self.routes()

    async def ticker(self):
        while True:
            await asyncio.sleep(20)
            plans = self._plans()
            if not plans:
                continue
            every = 60 if all(p["exercise"] for p in plans) or self.ctx.sources.sim else self.tc["route_minutes"] * 60
            if time.time() - self.last_routes >= every:
                await self.queue.put({"topic": "evac.update", "payload": {}, "sender": "traffic"})

    def summary(self, lang="en") -> dict:
        inc = self.state.traffic["incidents"]
        by = {}
        for i in inc:
            by[i["code"]] = by.get(i["code"], 0) + 1
        plans = {p["id"]: p.get("traffic") for p in self._plans() if p.get("traffic")}
        return {"incidents": len(inc), "by_type": by, "closures": by.get("road_closed", 0), "evacuation_routes": plans,
                "simulated": sum(1 for i in inc if i["sim"])}

    @staticmethod
    def near(inc: list, lat, lon, km) -> list:
        return [dict(i, km=round(dist_km(lat, lon, i["lat"], i["lon"]), 1)) for i in inc if dist_km(lat, lon, i["lat"], i["lon"]) <= km]
