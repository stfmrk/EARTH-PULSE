import time

from ..geo import dist_km
from ..model import CRIT, DEPENDS, LABELS
from .base import Agent

GROUP = {"nuclear": "nuclear", "science": "nuclear", "thermal": "power", "hydro": "power", "grid": "power",
         "gas_oil": "fuel", "water": "water", "health": "health", "telecom": "comms", "media": "comms",
         "rail": "transport", "air": "transport", "port": "transport", "road": "transport",
         "gov": "admin", "agri": "admin", "defense": "industry"}
ACTIONS = {
    "nuclear": {"bg": ["Проверка на резервното електрозахранване и охлаждането", "Готовност по аварийния план, уведомяване на АЯР"],
                "en": ["Verify backup power and cooling", "Emergency-plan readiness, notify the nuclear regulator"]},
    "power": {"bg": ["Преразпределение на товара към резервни мощности и захранвания", "Позициониране на аварийни екипи и мобилни генератори"],
              "en": ["Re-dispatch load to reserve units and feeders", "Pre-position repair crews and mobile generators"]},
    "fuel": {"bg": ["Понижаване на налягането / секциониране на участъка", "Превключване към алтернативен маршрут на доставки"],
             "en": ["Reduce pressure / isolate the section", "Switch to an alternative supply route"]},
    "water": {"bg": ["Контролирано изпускане и наблюдение на стената", "Предупреждение на населените места по течението"],
              "en": ["Controlled release and dam monitoring", "Warn downstream settlements"]},
    "health": {"bg": ["Активиране на резервно захранване и запаси", "Пренасочване на пациенти към резервна болница"],
               "en": ["Activate backup power and stocks", "Divert patients to the backup hospital"]},
    "comms": {"bg": ["Прехвърляне на трафика към резервни възли", "Зареждане на акумулатори/генератори на ключови сайтове"],
              "en": ["Reroute traffic to backup nodes", "Top up batteries/generators at key sites"]},
    "transport": {"bg": ["Ограничаване на движението и пренасочване", "Осигуряване на коридори за евакуация и аварийни екипи"],
                  "en": ["Restrict and reroute traffic", "Keep corridors open for evacuation and response crews"]},
    "admin": {"bg": ["Преминаване към резервна работна площадка / дистанционна работа", "Защита на критични регистри и архиви"],
              "en": ["Move to alternate site / remote operations", "Protect critical registers and archives"]},
    "industry": {"bg": ["Спиране на опасните процеси и обезопасяване на складовете", "Ограничаване на достъпа, готовност на противопожарните екипи"],
                 "en": ["Stop hazardous processes and secure storage", "Restrict access, fire teams on standby"]},
}


class ContinuityPlanner(Agent):
    """Agent 6 - keeps essential services running: backups, dependants, restoration priorities."""
    name = "continuity"
    title = {"bg": "Непрекъсваемост на услугите", "en": "Service continuity"}
    role = ("You are a business-continuity planner for national critical infrastructure. Given impacted sites, backups "
            "and dependants, state the restoration priorities and the 3 most important actions. Max 7 sentences.")
    topics = ("risk.ready",)

    async def handle(self, msg):
        st = self.state
        impacted = []
        for sid, r in st.risk.items():
            if r["lvl"] < 2:
                continue
            site = st.sites[sid]
            same = sorted((dist_km(site["lat"], site["lon"], o["lat"], o["lon"]), oid) for oid, o in st.sites.items()
                          if oid != sid and o["sector"] == site["sector"] and st.risk[oid]["lvl"] <= 1)
            deps = sorted(((CRIT[o["sector"]], oid) for oid, o in st.sites.items()
                           if site["sector"] in DEPENDS.get(o["sector"], [])
                           and dist_km(site["lat"], site["lon"], o["lat"], o["lon"]) <= 60), reverse=True)
            impacted.append({"site_id": sid, "level": r["lvl"], "horizon": r["horizon"],
                             "priority": round(max(r["now"], r["fc"]) * CRIT[site["sector"]], 1),
                             "backups": [{"site_id": oid, "km": round(d)} for d, oid in same[:2]],
                             "dependants": [oid for _, oid in deps[:5]], "dependants_n": len(deps),
                             "actions": ACTIONS[GROUP[site["sector"]]]})
        impacted.sort(key=lambda x: -x["priority"])
        sectors = {}
        for sec in LABELS["sectors"]:
            ids = [s for s, x in st.sites.items() if x["sector"] == sec]
            hi = sum(1 for s in ids if st.risk[s]["lvl"] >= 2)
            red_now = sum(1 for s in ids if st.risk[s]["lvl_now"] == 3)
            top = max((st.risk[s]["lvl"] for s in ids), default=0)
            status = "critical" if red_now or (ids and hi / len(ids) >= 0.5) else "degraded" if hi else "watch" if top == 1 else "ok"
            sectors[sec] = {"n": len(ids), "impacted": hi, "status": status}
        st.continuity = {"sites": impacted, "sectors": sectors, "ts": time.time()}
        bad = [s for s, v in sectors.items() if v["status"] in ("critical", "degraded")]
        await self.say("continuity.ready", {"impacted": len(impacted)},
                       f"Непрекъсваемост: {len(impacted)} засегнати обекта, {len(bad)} сектора под натиск",
                       f"Continuity: {len(impacted)} impacted sites, {len(bad)} sectors under stress")
