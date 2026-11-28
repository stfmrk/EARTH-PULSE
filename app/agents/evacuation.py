import asyncio
import math
import time

from ..geo import angle_diff, bearing, cell_key, compass, dist_km, seg_dist_km
from ..ground import TYPES, active
from ..model import EVAC_SHARE, LABELS
from .base import Agent

SHELTER_SHARE = 0.08     # share of a host town's population it can shelter (planning assumption)
ROAD_FACTOR, SPEED_KMH = 1.3, 40.0
ADVICE = {
    "tech": {"bg": "Затворете прозорци и вентилация. Вземете документи, лекарства, вода. Движете се перпендикулярно на вятъра, по указания маршрут. Не използвайте местни храни и вода.",
             "en": "Close windows and ventilation. Take documents, medicines, water. Move crosswind along the assigned route. Do not consume local food or water."},
    "flood": {"bg": "Напуснете ниските части и се придвижете към високи места. Изключете ток и газ. Не преминавайте през течаща вода.",
              "en": "Leave low-lying areas for higher ground. Switch off electricity and gas. Never cross flowing water."},
    "fire": {"bg": "Напуснете района срещу посоката на дима. Затворете врати и прозорци, оставете осветлението включено. Не се връщайте без разрешение.",
             "en": "Leave away from the smoke. Close doors and windows, leave lights on. Do not return until cleared."},
    "seismic": {"bg": "Излезте на открито, далеч от сгради и електропроводи. Очаквайте вторични трусове. Не използвайте асансьори.",
                "en": "Move to open ground away from buildings and power lines. Expect aftershocks. Do not use lifts."},
    "landslide": {"bg": "Напуснете незабавно сградите в свлачищната зона. Движете се встрани от посоката на свличане. Не се връщайте за вещи.",
                  "en": "Leave buildings in the slide zone immediately. Move sideways out of the slide path. Do not go back for belongings."},
    "shelter": {"bg": "Не се изисква евакуация. Останете на закрито, следете официалните съобщения, осигурете вода, храна и лекарства за 72 часа.",
                "en": "No evacuation required. Stay indoors, follow official channels, keep 72 hours of water, food and medicines."},
}


class EvacuationController(Agent):
    """Agent 5 - builds, runs and adapts evacuation plans once a crisis is declared."""
    name = "evacuation"
    title = {"bg": "Контрол на евакуацията", "en": "Evacuation controller"}
    role = ("You are a civil-protection evacuation planner. Write a clear operational briefing for the evacuation "
            "plan given: priorities, routes, shelters, bottlenecks, what to do next. Max 8 sentences. Use only the data given.")
    topics = ("crisis.declared", "crisis.closed", "evac.command", "risk.ready", "ground.changed")

    # ---- planning ------------------------------------------------------------------------
    def _allocated(self, skip=None) -> dict:
        used = {}
        for p in self.state.plans.values():
            if p["id"] != skip and p["status"] in ("proposed", "active", "paused", "completed"):
                for t in p["tasks"]:
                    for d in t["dests"]:
                        used[d["town_id"]] = used.get(d["town_id"], 0) + d["people"]
        return used

    def _tasks(self, plan, old=None):
        st, lat, lon, radius, hz = self.state, plan["lat"], plan["lon"], plan["radius_km"], plan["hazard"]
        share = EVAC_SHARE.get(hz, 0)
        done = {t["town_id"]: t["evacuated"] for t in (old or [])}
        zone = sorted(((dist_km(lat, lon, t["lat"], t["lon"]), t) for t in st.towns.values()), key=lambda x: x[0])
        zone = [(d, t) for d, t in zone if d <= radius]
        zone_ids = {t["id"] for _, t in zone}
        used = self._allocated(skip=plan["id"])
        ground = active(st.ground)
        closures = [r for r in ground if r["type"] == "road_closed" and r["value"] > 0]
        reported = {}                         # shelter capacity reported from the ground overrides the planning assumption
        for r in ground:
            if r["type"] == "shelter_capacity":
                near = min(st.towns.values(), key=lambda t: dist_km(t["lat"], t["lon"], r["lat"], r["lon"]))
                if dist_km(near["lat"], near["lon"], r["lat"], r["lon"]) <= TYPES["shelter_capacity"]["km"]:
                    reported[near["id"]] = int(r["value"])
        elderly = self.cfg["population"]["elderly_share"]
        cap, plan["blocked"] = {}, 0
        for t in st.towns.values():
            d = dist_km(lat, lon, t["lat"], t["lon"])
            if t["id"] in zone_ids or d < radius * 1.3:
                continue
            if plan.get("plume_to") is not None and d < radius * 3 and angle_diff(bearing(lat, lon, t["lat"], t["lon"]), plan["plume_to"]) < 40:
                continue                      # never shelter people downwind of a release
            c = reported.get(t["id"], int(t["pop"] * SHELTER_SHARE)) - used.get(t["id"], 0)
            if c > 0:
                cap[t["id"]] = c
        tasks, shortfall = [], 0
        for d, town in zone:
            people = int(town["pop"] * share)
            left, dests = people, []
            for tid in sorted(cap, key=lambda x: dist_km(town["lat"], town["lon"], st.towns[x]["lat"], st.towns[x]["lon"])):
                if left <= 0 or len(dests) >= 5:
                    break
                if cap[tid] <= 0:
                    continue
                host = st.towns[tid]
                if any(seg_dist_km(c["lat"], c["lon"], town["lat"], town["lon"], host["lat"], host["lon"]) <= TYPES["road_closed"]["km"]
                       and dist_km(c["lat"], c["lon"], town["lat"], town["lon"]) > 1.0 for c in closures):
                    continue                  # route crosses a reported road closure
                n = min(left, cap[tid])
                cap[tid] -= n
                left -= n
                km = dist_km(town["lat"], town["lon"], host["lat"], host["lon"]) * ROAD_FACTOR
                dests.append({"town_id": tid, "name": host["name"], "people": n, "km": round(km, 1),
                              "dir": compass(bearing(town["lat"], town["lon"], host["lat"], host["lon"])),
                              "eta_min": round(km / SPEED_KMH * 60), "lat": host["lat"], "lon": host["lon"]})
            shortfall += left
            ev = min(done.get(town["id"], 0), people)
            tasks.append({"town_id": town["id"], "name": town["name"], "lat": town["lat"], "lon": town["lon"],
                          "km_from_center": round(d, 1), "wave": 1 if d <= radius / 2 else 2, "people": people,
                          "evacuated": ev, "unassigned": left, "priority": int(people * town.get("elderly", elderly)), "rate_h": max(600, int(people * 0.25)), "dests": dests,
                          "status": "done" if people and ev >= people else "pending"})
        plan["tasks"], plan["shortfall"] = tasks, shortfall
        self._totals(plan)

    @staticmethod
    def _totals(plan):
        plan["people"] = sum(t["people"] for t in plan["tasks"])
        plan["evacuated"] = int(sum(t["evacuated"] for t in plan["tasks"]))
        left_h = [(t["people"] - t["evacuated"]) / t["rate_h"] for t in plan["tasks"] if t["people"]]
        plan["eta_h"] = round(max(left_h), 1) if left_h else 0

    def _build(self, crisis) -> dict:
        st, hz = self.state, crisis["hazard"]
        shelter = crisis["radius_km"] <= 0 or hz not in EVAC_SHARE
        plan = {"id": st.next_id("plan"), "crisis_id": crisis["id"], "hazard": hz, "lat": crisis["lat"], "lon": crisis["lon"],
                "radius_km": crisis["radius_km"], "mode": "shelter" if shelter else "evacuate", "status": "proposed",
                "created": time.time(), "exercise": crisis.get("exercise", False), "plume_to": None, "tasks": [],
                "advice": ADVICE["shelter" if shelter else hz], "log": [], "ai": {}, "suggest_radius": None, "blocked": 0}
        if hz == "tech":
            cell = st.obs["cells"].get(cell_key(plan["lat"], plan["lon"], self.cfg["general"]["cell_deg"]), {})
            wd = (cell.get("weather") or {}).get("wind_dir")
            if wd is not None:
                plan["plume_to"] = (wd + 180) % 360
        if not shelter:
            self._tasks(plan)
        else:
            plan.update(people=0, evacuated=0, shortfall=0, eta_h=0)
        return plan

    def _log(self, plan, bg, en):
        plan["log"].append({"ts": time.time(), "bg": bg, "en": en})
        del plan["log"][:-30]

    # ---- message handling ----------------------------------------------------------------
    async def handle(self, msg):
        st, p, topic = self.state, msg["payload"], msg["topic"]
        if topic == "crisis.declared":
            crisis = st.crises[p["crisis_id"]]
            plan = self._build(crisis)
            st.plans[plan["id"]] = plan
            crisis["plan_id"] = plan["id"]
            self._log(plan, "Планът е изготвен, чака одобрение от оператор", "Plan drafted, awaiting operator approval")
            st.save()
            await self.say("evac.plan", {"plan_id": plan["id"]},
                           f"План {plan['id']}: {plan['people']} души от {len(plan['tasks'])} населени места, радиус {plan['radius_km']:.0f} км"
                           + (f", недостиг на места {plan['shortfall']}" if plan["shortfall"] else ""),
                           f"Plan {plan['id']}: {plan['people']} people from {len(plan['tasks'])} settlements, radius {plan['radius_km']:.0f} km"
                           + (f", shelter shortfall {plan['shortfall']}" if plan["shortfall"] else ""))
        elif topic == "crisis.closed":
            for plan in st.plans.values():
                if plan["crisis_id"] == p["crisis_id"] and plan["status"] in ("proposed", "paused"):
                    plan["status"] = "cancelled"
                    self._log(plan, "Кризата е закрита – планът е отменен", "Crisis closed – plan cancelled")
            st.save()
        elif topic == "evac.command":
            await self._command(st.plans[p["plan_id"]], p["action"], p.get("args") or {})
        elif topic == "risk.ready":
            self._suggest()
        elif topic == "ground.changed":
            self._blocked()

    async def _command(self, plan, action, args):
        s, ok = plan["status"], True
        if action == "approve" and s == "proposed":
            plan.update(status="active", approved=time.time())
            self._log(plan, "Одобрен от оператор – евакуацията започва (вълна 1)", "Approved by operator – evacuation started (wave 1)")
        elif action == "pause" and s == "active":
            plan["status"] = "paused"
            self._log(plan, "Спряна временно", "Paused")
        elif action == "resume" and s == "paused":
            plan["status"] = "active"
            self._log(plan, "Продължена", "Resumed")
        elif action == "cancel" and s in ("proposed", "active", "paused"):
            plan["status"] = "cancelled"
            self._log(plan, "Отменен от оператор", "Cancelled by operator")
        elif action == "complete" and s in ("active", "paused"):
            plan.update(status="completed", completed=time.time())
            self._log(plan, "Обявен за завършен от оператор", "Marked complete by operator")
        elif action == "return" and s == "completed":
            plan["status"] = "returning"
            self._log(plan, "Разрешено завръщане на населението", "Return of population authorised")
        elif action == "close" and s in ("returning", "completed", "cancelled"):
            plan["status"] = "closed"
            self._log(plan, "Планът е закрит", "Plan closed")
        elif action == "expand" and s in ("proposed", "active", "paused") and plan["mode"] == "evacuate":
            r = float(args.get("radius_km") or plan.get("suggest_radius") or plan["radius_km"] * 1.5)
            old = plan["radius_km"]
            plan.update(radius_km=round(r, 1), suggest_radius=None)
            self._tasks(plan, old=plan["tasks"])
            self.state.crises[plan["crisis_id"]]["radius_km"] = plan["radius_km"]
            self._log(plan, f"Зоната е разширена от {old:.0f} на {r:.0f} км – планът е преизчислен",
                      f"Zone expanded from {old:.0f} to {r:.0f} km – plan recomputed")
        elif action == "replan" and s in ("proposed", "active", "paused") and plan["mode"] == "evacuate":
            self._tasks(plan, old=plan["tasks"])
            self._log(plan, "Планът е преизчислен по актуалните наземни данни (затворени пътища, капацитет)",
                      "Plan recomputed from current ground data (road closures, shelter capacity)")
        elif action == "progress" and s in ("active", "paused"):
            for t in plan["tasks"]:
                if t["town_id"] == args.get("town_id"):
                    t["evacuated"] = max(0, min(t["people"], int(args.get("evacuated", 0))))
                    t["status"] = "done" if t["evacuated"] >= t["people"] else "moving"
                    self._log(plan, f"{t['name']['bg']}: отчетени {t['evacuated']} евакуирани", f"{t['name']['en']}: {t['evacuated']} evacuated reported")
            self._totals(plan)
            self._finish(plan)
        else:
            ok = False
        self.state.save()
        if ok:
            await self.say("evac.update", {"plan_id": plan["id"]}, f"План {plan['id']}: {plan['log'][-1]['bg']}",
                           f"Plan {plan['id']}: {plan['log'][-1]['en']}")

    def _finish(self, plan):
        if plan["status"] == "active" and plan["tasks"] and all(t["evacuated"] >= t["people"] for t in plan["tasks"]):
            plan.update(status="completed", completed=time.time())
            self._log(plan, "Всички вълни са завършени", "All waves completed")
            return True
        return False

    def _blocked(self):
        """Count plan routes that now cross a reported road closure; the operator then re-plans."""
        closures = [r for r in active(self.state.ground) if r["type"] == "road_closed" and r["value"] > 0]
        for plan in self.state.plans.values():
            if plan["status"] in ("proposed", "active", "paused"):
                plan["blocked"] = sum(1 for t in plan["tasks"] for d in t["dests"] if t["evacuated"] < t["people"] and any(
                    seg_dist_km(c["lat"], c["lon"], t["lat"], t["lon"], d["lat"], d["lon"]) <= TYPES["road_closed"]["km"]
                    and dist_km(c["lat"], c["lon"], t["lat"], t["lon"]) > 1.0 for c in closures))

    def _suggest(self):
        """Continuation: if the red zone outgrows the plan, suggest a wider radius to the operator."""
        st = self.state
        for plan in st.plans.values():
            if plan["status"] not in ("proposed", "active", "paused") or plan["mode"] != "evacuate":
                continue
            far = 0.0
            for sid, r in st.risk.items():
                if r["lvl_now"] == 3 and r["drivers_now"] and r["drivers_now"][0]["hazard"] == plan["hazard"]:
                    d = dist_km(plan["lat"], plan["lon"], st.sites[sid]["lat"], st.sites[sid]["lon"])
                    if plan["radius_km"] < d <= plan["radius_km"] * 2.5:
                        far = max(far, d)
            plan["suggest_radius"] = math.ceil(far + 3) if far else None

    # ---- exercise auto-progress ----------------------------------------------------------
    async def ticker(self):
        """In exercises people 'move' automatically; in real operations progress is reported by the operator."""
        step = 2.0
        while True:
            await asyncio.sleep(step)
            minutes = step * self.cfg["general"]["exercise_speed"]
            for plan in list(self.state.plans.values()):
                if plan["status"] != "active" or not plan["exercise"] or not plan["tasks"]:
                    continue
                w1 = [t for t in plan["tasks"] if t["wave"] == 1]
                w1_done = not w1 or sum(t["evacuated"] for t in w1) >= 0.6 * sum(t["people"] for t in w1)
                for t in plan["tasks"]:
                    if t["evacuated"] < t["people"] and (t["wave"] == 1 or w1_done):
                        t["evacuated"] = min(t["people"], t["evacuated"] + t["rate_h"] / 60 * minutes)
                        t["status"] = "done" if t["evacuated"] >= t["people"] else "moving"
                self._totals(plan)
                if self._finish(plan):
                    self.state.save()
                    await self.say("evac.update", {"plan_id": plan["id"]}, f"План {plan['id']}: евакуацията е завършена ({plan['evacuated']} души)",
                                   f"Plan {plan['id']}: evacuation complete ({plan['evacuated']} people)")

    async def briefing(self, plan_id: str, lang: str) -> dict:
        plan = self.state.plans[plan_id]
        hz = LABELS["hazards"][plan["hazard"]][lang]
        rows = "; ".join(f"{t['name'][lang]} {int(t['evacuated'])}/{t['people']} -> " +
                         ", ".join(f"{d['name'][lang]} {d['people']} ({d['km']} km {d['dir'][lang]})" for d in t["dests"])
                         for t in plan["tasks"][:12])
        fb = (f"План {plan['id']} ({hz}): статус {plan['status']}, радиус {plan['radius_km']} км, евакуирани {plan['evacuated']}/{plan['people']}, "
              f"оставащо време ~{plan['eta_h']} ч, недостиг на места {plan['shortfall']}. {plan['advice']['bg']}" if lang == "bg" else
              f"Plan {plan['id']} ({hz}): status {plan['status']}, radius {plan['radius_km']} km, evacuated {plan['evacuated']}/{plan['people']}, "
              f"time remaining ~{plan['eta_h']} h, shelter shortfall {plan['shortfall']}. {plan['advice']['en']}")
        text, ai = await self.think(f"{fb}\nPlume heading (deg): {plan['plume_to']}. Suggested wider radius: {plan['suggest_radius']}. "
                                    f"Exercise: {plan['exercise']}.\nSettlements -> shelters: {rows}", lang, fb)
        return {"text": text, "ai": ai}
