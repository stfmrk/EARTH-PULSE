import asyncio
import json
import time

from ..model import LABELS, SOURCE_LABEL, crisis_radius
from .base import Agent

STAGES = {"forecast": {"now": 0.10, "h24": 0.35, "h72": 0.92}, "imminent": {"now": 0.40, "h24": 0.92, "h72": 0.95},
          "occurring": {"now": 0.96, "h24": 0.95, "h72": 0.90}}
SCENARIOS = {
    "flood_iskar": {"hazard": "flood", "site": "Iskar Dam", "radius_km": 25, "name": {"bg": "Наводнение – яз. Искър", "en": "Flood – Iskar Dam"}},
    "quake_sofia": {"hazard": "seismic", "site": "Presidency", "radius_km": 45, "name": {"bg": "Земетресение – София", "en": "Earthquake – Sofia"}},
    "fire_maritsa": {"hazard": "fire", "site": "Maritsa Iztok Complex", "radius_km": 15, "name": {"bg": "Пожар – Марица изток", "en": "Wildfire – Maritsa Iztok"}},
    "nuclear_kozloduy": {"hazard": "tech", "site": "Kozloduy NPP", "radius_km": 10, "name": {"bg": "Радиационна авария – АЕЦ Козлодуй", "en": "Radiological accident – Kozloduy NPP"}},
    "chem_burgas": {"hazard": "tech", "site": "Lukoil Neftohim Burgas", "radius_km": 8, "name": {"bg": "Промишлена авария – Нефтохим Бургас", "en": "Industrial accident – Neftohim Burgas"}},
    "storm_varna": {"hazard": "wind", "site": "Port of Varna", "radius_km": 35, "name": {"bg": "Буря – Варна", "en": "Storm – Varna"}},
}


class Coordinator(Agent):
    """Agent 7 - schedules monitoring cycles, keeps the common picture, routes operator decisions."""
    name = "coordinator"
    title = {"bg": "Координатор (оперативен щаб)", "en": "Coordinator (operations room)"}
    role = ("You are the coordinator of a national crisis operations room for Bulgarian critical infrastructure. "
            "You receive a JSON situation picture produced by specialist agents. Answer the duty officer briefly and "
            "concretely, using only that data. If data is missing or simulated (exercise), say so. "
            "Decisions to declare a crisis or evacuate always belong to the human operator.")
    topics = ("risk.ready", "crisis.proposed", "continuity.ready", "evac.plan", "evac.update", "crisis.closed", "crisis.declared", "casualty.ready")

    async def scheduler(self):
        await asyncio.sleep(1)
        while True:
            await self.trigger()
            await asyncio.sleep(max(1, self.cfg["general"]["cycle_minutes"]) * 60)

    async def trigger(self):
        c = self.state.cycle
        if c["running"] and time.time() - c["started"] < 300:
            return False
        c.update(n=c["n"] + 1, started=time.time(), running=True)
        await self.say("tick", {"n": c["n"]}, f"Цикъл {c['n']}: събиране на данни", f"Cycle {c['n']}: collect data")
        return True

    async def handle(self, msg):
        st, topic = self.state, msg["topic"]
        if topic == "risk.ready":
            st.cycle.update(finished=time.time(), running=False)
        elif topic == "crisis.proposed" and self.cfg["general"]["auto_declare"]:
            await self.declare(msg["payload"]["crisis_id"], auto=True)
        if topic != "risk.ready" and st.risk and st.continuity["ts"]:
            self._sitrep()

    # ---- common operating picture --------------------------------------------------------
    def picture(self, lang="en") -> dict:
        st = self.state
        top = sorted(st.risk.items(), key=lambda kv: -max(kv[1]["now"], kv[1]["fc"]))[:8]
        return {
            "exercise": st.exercise(), "mode": self.cfg["general"]["mode"],
            "levels_now": [sum(1 for r in st.risk.values() if r["lvl_now"] == k) for k in range(4)],
            "levels_with_forecast": [sum(1 for r in st.risk.values() if r["lvl"] == k) for k in range(4)],
            "top_risks": [{"site": st.sites[s]["name"][lang], "sector": LABELS["sectors"][st.sites[s]["sector"]][lang],
                           "now": r["now"], "h24": r["h24"], "h72": r["h72"],
                           "drivers": [LABELS["hazards"][d["hazard"]][lang] for d in r["drivers"]]} for s, r in top],
            "crises": [{"id": c["id"], "hazard": LABELS["hazards"][c["hazard"]][lang], "at": st.sites[c["site_id"]]["name"][lang],
                        "status": c["status"], "radius_km": c["radius_km"]} for c in st.crises.values() if c["status"] in ("proposed", "active")],
            "evacuations": [{"id": p["id"], "status": p["status"], "mode": p["mode"], "evacuated": p["evacuated"], "people": p["people"],
                             "eta_h": p["eta_h"], "shelter_shortfall": p["shortfall"]} for p in st.plans.values()
                            if p["status"] in ("proposed", "active", "paused", "completed", "returning")],
            "sectors_under_stress": {LABELS["sectors"][k][lang]: v["status"] for k, v in st.continuity["sectors"].items() if v["status"] != "ok"},
            "casualty_estimates": [{"crisis": cid, "method": c["method"][lang], "exposed": c["exposed"],
                                    **{k: (v.get("fatal") or {"present": v["present"]}) for k, v in c["scenarios"].items()}}
                                   for cid, c in st.casualties.items()],
            "ground_readings": len(st.ground),
            "satellite_detections": [{"site": st.sites[d["site_id"]]["name"][lang], "hazard": LABELS["hazards"][d["hazard"]][lang],
                                      "satellite": SOURCE_LABEL[d["src"]], "metric": d["metric"], "before": d["from"], "after": d["to"],
                                      "observed": d["date"]} for d in st.sat_detections[:10]],
            "fire_hotspots_48h": len(st.obs.get("hotspots", [])),
            "road_traffic": self.ctx.agents["traffic"].summary(lang) if "traffic" in self.ctx.agents else {},
            "feeds": {k: ("ok" if v["ok"] else "FAILED") + (" (simulated)" if v.get("sim") else "") for k, v in st.sources.items()},
        }

    def _sitrep(self):
        st, p = self.state, {lg: self.picture(lg) for lg in ("bg", "en")}
        n, nf = p["en"]["levels_now"], p["en"]["levels_with_forecast"]
        bad = [k for k, v in st.sources.items() if not v["ok"]]
        bg = [("УЧЕНИЕ. " if st.exercise() else "") + f"В момента: червен {n[3]}, оранжев {n[2]}, жълт {n[1]}. С прогноза до 72 ч: червен {nf[3]}, оранжев {nf[2]}, жълт {nf[1]}."]
        en = [("EXERCISE. " if st.exercise() else "") + f"Now: red {n[3]}, orange {n[2]}, yellow {n[1]}. Including 72 h forecast: red {nf[3]}, orange {nf[2]}, yellow {nf[1]}."]
        if nf[3] + nf[2] + nf[1]:
            bg.append("Водещи: " + "; ".join(f"{t['site']} ({max(t['now'], t['h24'], t['h72']):.0f})" for t in p["bg"]["top_risks"][:3]) + ".")
            en.append("Top: " + "; ".join(f"{t['site']} ({max(t['now'], t['h24'], t['h72']):.0f})" for t in p["en"]["top_risks"][:3]) + ".")
        for lg, out in (("bg", bg), ("en", en)):
            for c in p[lg]["crises"]:
                out.append((f"Криза {c['id']} ({c['hazard']}, {c['at']}): " + ("чака решение на оператора." if c["status"] == "proposed" else "активна.")) if lg == "bg"
                           else (f"Crisis {c['id']} ({c['hazard']}, {c['at']}): " + ("awaiting operator decision." if c["status"] == "proposed" else "active.")))
            for e in p[lg]["evacuations"]:
                if e["mode"] == "evacuate":
                    out.append(f"Евакуация {e['id']}: {e['status']}, {e['evacuated']}/{e['people']} души." if lg == "bg"
                               else f"Evacuation {e['id']}: {e['status']}, {e['evacuated']}/{e['people']} people.")
        if st.sat_detections:
            parts = {"bg": [], "en": []}
            for d in st.sat_detections[:3]:
                nm = st.sites[d["site_id"]]["name"]
                if d["metric"] == "water":
                    parts["bg"].append(f"{SOURCE_LABEL[d['src']]}: водна площ {d['from'] * 100:.0f}% → {d['to'] * 100:.0f}% при {nm['bg']}")
                    parts["en"].append(f"{SOURCE_LABEL[d['src']]}: water extent {d['from'] * 100:.0f}% → {d['to'] * 100:.0f}% at {nm['en']}")
                elif d["metric"] == "hotspots":
                    parts["bg"].append(f"VIIRS/MODIS: {d['from']} огнища на {d['to']} км от {nm['bg']}")
                    parts["en"].append(f"VIIRS/MODIS: {d['from']} fire hotspots {d['to']} km from {nm['en']}")
                elif d["metric"] == "dnbr":
                    parts["bg"].append(f"Sentinel-2: изгоряла площ при {nm['bg']}")
                    parts["en"].append(f"Sentinel-2: burn scar at {nm['en']}")
                else:
                    parts["bg"].append(f"Sentinel-5P: повишен SO2 над {nm['bg']}")
                    parts["en"].append(f"Sentinel-5P: elevated SO2 over {nm['en']}")
            n = len({d["site_id"] for d in st.sat_detections})
            bg.append(f"Сателитни наблюдения потвърждават опасност при {n} обекта. " + "; ".join(parts["bg"]) + ".")
            en.append(f"Satellite observations confirm a hazard at {n} sites. " + "; ".join(parts["en"]) + ".")
        tr = p["en"].get("road_traffic") or {}
        for pid, x in (tr.get("evacuation_routes") or {}).items():
            if x and (x["jam"] or x["closed"]):
                bg.append(f"Маршрути на {pid}: {x['closed']} затворени, {x['jam']} в задръстване, {x['slow']} бавни от {x['checked']} проверени" + (" (симулация)." if x["sim"] else "."))
                en.append(f"Routes of {pid}: {x['closed']} closed, {x['jam']} jammed, {x['slow']} slow of {x['checked']} checked" + (" (simulated)." if x["sim"] else "."))
        if tr.get("closures"):
            bg.append(f"Затворени пътища в страната: {tr['closures']}.")
            en.append(f"Road closures nationwide: {tr['closures']}.")
        for cid, c in st.casualties.items():
            sc = c["scenarios"]
            if "fatal" in sc["current"]:
                bg.append(f"Оценка на жертвите {cid} (модел): без действия ~{sc['no_action']['fatal']['mid']}, при текущото състояние ~{sc['current']['fatal']['mid']}, при изпълнен план ~{sc['full_plan']['fatal']['mid']}.")
                en.append(f"Casualty estimate {cid} (model): no action ~{sc['no_action']['fatal']['mid']}, current state ~{sc['current']['fatal']['mid']}, full plan ~{sc['full_plan']['fatal']['mid']}.")
            else:
                bg.append(f"Облъчени лица в зоната {cid}: {sc['current']['present']} от {c['exposed']}.")
                en.append(f"Persons still exposed in zone {cid}: {sc['current']['present']} of {c['exposed']}.")
        if bad:
            bg.append("ВНИМАНИЕ: липсват данни от " + ", ".join(bad) + " – оценката е непълна.")
            en.append("WARNING: no data from " + ", ".join(bad) + " – assessment is incomplete.")
        st.sitrep.update(bg=" ".join(bg), en=" ".join(en), ts=time.time())

    # ---- operator decisions --------------------------------------------------------------
    async def declare(self, cid: str, auto=False):
        c = self.state.crises[cid]
        if c["status"] != "proposed":
            return False
        c.update(status="active", declared=time.time(), auto=auto)
        self.state.save()
        who = ("автоматично" if auto else "от оператор", "automatically" if auto else "by operator")
        await self.say("crisis.declared", {"crisis_id": cid}, f"КРИЗА {cid} ОБЯВЕНА {who[0]} – задача към Евакуация и Непрекъсваемост",
                       f"CRISIS {cid} DECLARED {who[1]} – tasking Evacuation and Continuity")
        return True

    async def end(self, cid: str, status: str):
        c = self.state.crises[cid]
        if c["status"] not in ("proposed", "active"):
            return False
        c.update(status=status, closed=time.time())
        self.state.save()
        await self.say("crisis.closed", {"crisis_id": cid}, f"Криза {cid}: {'отхвърлена' if status == 'dismissed' else 'закрита'}",
                       f"Crisis {cid}: {status}")
        return True

    async def manual_crisis(self, site_id: str, hazard: str):
        st, site = self.state, self.state.sites[site_id]
        cid = st.next_id("crisis")
        st.crises[cid] = {"id": cid, "hazard": hazard, "site_id": site_id, "sites": [site_id], "lat": site["lat"], "lon": site["lon"],
                          "radius_km": crisis_radius(hazard, site["sector"], site.get("reservoir_mm3")), "status": "proposed", "opened": time.time(),
                          "score": st.risk.get(site_id, {}).get("now", 0), "exercise": st.exercise(), "manual": True, "lead_min": 0,
                          "intensity": max(0.9, st.hazards.get(site_id, {}).get(hazard, {}).get("now", 0))}
        await self.declare(cid)
        return cid

    async def scenario(self, key: str, stage: str, site_id=None, hazard=None, radius_km=None):
        st = self.state
        if key in SCENARIOS:
            sc = SCENARIOS[key]
            site = next(s for s in st.sites.values() if s["name"]["en"] == sc["site"])
            hazard, radius_km, name = sc["hazard"], sc["radius_km"], sc["name"]
        else:
            site = st.sites[site_id]
            radius_km = float(radius_km or 10)
            name = {lg: f"{LABELS['hazards'][hazard][lg]} – {site['name'][lg]}" for lg in ("bg", "en")}
        lead_h = 0
        for old in [k for k, v in st.scenarios.items() if v["key"] == key and v["site_id"] == site["id"]]:
            lead_h = max(lead_h, st.scenarios[old].get("lead_h", 0), {"forecast": 72, "imminent": 24, "occurring": 0}[st.scenarios[old]["stage"]])
            del st.scenarios[old]
        sid = st.next_id("scenario")
        st.scenarios[sid] = {"id": sid, "key": key, "name": name, "hazard": hazard, "site_id": site["id"], "lat": site["lat"],
                             "lon": site["lon"], "radius_km": radius_km, "stage": stage, "values": STAGES[stage], "started": time.time(), "lead_h": lead_h}
        st.save()
        await self.say("scenario.changed", {"id": sid}, f"УЧЕНИЕ: {name['bg']} [{stage}]", f"EXERCISE: {name['en']} [{stage}]")
        return sid

    async def clear_scenarios(self, sid=None):
        st = self.state
        for k in ([sid] if sid else list(st.scenarios)):
            st.scenarios.pop(k, None)
        st.save()
        await self.say("scenario.changed", {}, "Учебните сценарии са премахнати", "Exercise scenarios cleared")

    # ---- LLM interfaces ------------------------------------------------------------------
    async def ask(self, question: str, lang: str) -> dict:
        ctx = json.dumps(self.picture(lang), ensure_ascii=False)
        fb = self.state.sitrep[lang] + ("\n\n(Локалният LLM не е достъпен – това е автоматичната сводка.)" if lang == "bg"
                                        else "\n\n(Local LLM unavailable – this is the rule-based summary.)")
        text, ai = await self.think(f"Situation picture:\n{ctx}\n\nDuty officer asks: {question}", lang, fb)
        return {"text": text, "ai": ai}

    async def sitrep_ai(self, lang: str) -> dict:
        ctx = json.dumps(self.picture(lang), ensure_ascii=False)
        text, ai = await self.think(f"Situation picture:\n{ctx}\n\nWrite a situation report: overall status, top threats with "
                                    "lead time, crises and evacuations, sectors under stress, recommended decisions for the "
                                    "next 6 hours. Max 10 sentences.", lang, self.state.sitrep[lang])
        if ai:
            self.state.sitrep["ai"][lang] = {"text": text, "ts": time.time()}
        return {"text": text, "ai": ai}
