import time

from ..geo import dist_km
from ..model import CASCADE_FACTOR, CASCADE_KM, DEPENDS, HORIZONS, SAT_SOURCES, base_score, level, top_source
from .base import Agent


class RiskAssessor(Agent):
    """Agent 3 - risk = hazard x vulnerability x criticality, plus cascading effects between sectors."""
    name = "risk"
    title = {"bg": "Оценител на риска", "en": "Risk assessor"}
    role = ("You are a critical-infrastructure risk assessor. Explain to a duty officer why a site has its risk "
            "score, naming the driving hazards and dependencies. Be concise, max 6 sentences, no speculation.")
    topics = ("hazard.ready",)

    async def handle(self, msg):
        st, th = self.state, self.cfg["thresholds"]
        base, drivers = {}, {}
        for sid, site in st.sites.items():
            base[sid], drivers[sid] = {}, {}
            for hz in HORIZONS:
                base[sid][hz], drivers[sid][hz] = base_score(site["sector"], st.hazards[sid], hz)
                for d in drivers[sid][hz]:
                    d["src"] = top_source(st.hazards[sid], d["hazard"], hz)
        risk = {}
        for sid, site in st.sites.items():
            rec, casc = {}, None
            for hz in HORIZONS:
                up, up_id = 0.0, None
                for oid, other in st.sites.items():
                    if oid != sid and other["sector"] in DEPENDS.get(site["sector"], []) and base[oid][hz] > up \
                            and dist_km(site["lat"], site["lon"], other["lat"], other["lon"]) <= CASCADE_KM:
                        up, up_id = base[oid][hz], oid
                rec[hz] = round(100 * (1 - (1 - base[sid][hz] / 100) * (1 - CASCADE_FACTOR * up / 100)), 1)
                if up_id and rec[hz] - base[sid][hz] >= 3 and (casc is None or up > casc["score"]):
                    casc = {"from": up_id, "score": round(up, 1), "add": round(rec[hz] - base[sid][hz], 1)}
            lv = {hz: level(rec[hz], th) for hz in HORIZONS}
            top = max(lv.values())
            horizon = next(hz for hz in HORIZONS if lv[hz] == top)
            risk[sid] = {"now": rec["now"], "h24": rec["h24"], "h72": rec["h72"], "fc": max(rec["h24"], rec["h72"]),
                         "lvl_now": lv["now"], "lvl": top, "horizon": horizon, "drivers": drivers[sid][horizon],
                         "drivers_now": drivers[sid]["now"], "cascade": casc, "missing": st.hazards[sid].get("_missing", []),
                         "ground": st.hazards[sid].get("_ground", []),
                         "sat": any(d.get("src") in SAT_SOURCES for d in drivers[sid]["now"])}
        st.risk = risk
        st.add_history()
        elevated = sorted((s for s, r in risk.items() if r["lvl"] >= 2), key=lambda s: -max(risk[s]["now"], risk[s]["fc"]))
        stale = [s for s in elevated if time.time() - st.sat.get(s, {}).get("ts", 0) > 6 * 3600]
        if stale:
            await self.say("sat.request", {"site_ids": stale},
                           f"Заявка към Наблюдателя: Sentinel продукти за {min(8, len(stale))} обекта",
                           f"Request to Observer: Sentinel products for {min(8, len(stale))} sites")
        n = [sum(1 for r in risk.values() if r["lvl"] == k) for k in range(4)]
        await self.say("risk.ready", {"levels": n}, f"Риск: червен {n[3]}, оранжев {n[2]}, жълт {n[1]}, нисък {n[0]}",
                       f"Risk: red {n[3]}, orange {n[2]}, yellow {n[1]}, low {n[0]}")
