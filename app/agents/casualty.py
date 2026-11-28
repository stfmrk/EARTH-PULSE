import asyncio

from ..casualty import estimate
from ..model import EVAC_SHARE
from .base import Agent


class CasualtyEstimator(Agent):
    """Agent 9 - estimates possible casualties for each crisis under three courses of action."""
    name = "casualty"
    title = {"bg": "Оценка на възможните жертви", "en": "Casualty estimator"}
    role = ("You are a disaster loss-estimation analyst. Explain a casualty estimate to a duty officer: the three "
            "scenarios, what drives the difference, and the model's limits. Never present the numbers as a forecast.")
    topics = ("risk.ready", "crisis.declared", "crisis.closed", "evac.plan", "evac.update")

    def _one(self, c: dict, plan=None):
        st = self.state
        site = st.sites[c["site_id"]]
        x = max(c.get("intensity", 0), st.hazards.get(c["site_id"], {}).get(c["hazard"], {}).get("now", 0))
        return estimate(st.towns, c["hazard"], site["sector"], c["lat"], c["lon"], c["radius_km"], x, c.get("lead_min", 0),
                        plan, EVAC_SHARE.get(c["hazard"], 0), self.cfg["population"]["elderly_share"])

    def recompute(self):
        st, out = self.state, {}
        for cid, c in st.crises.items():
            if c["status"] in ("proposed", "active"):
                e = self._one(c, st.plans.get(c.get("plan_id")))
                if e:
                    e["exercise"] = c.get("exercise", False)
                    out[cid] = e
        st.casualties = out

    async def handle(self, msg):
        before = set(self.state.casualties)
        self.recompute()
        if set(self.state.casualties) != before or msg["topic"] in ("crisis.declared", "evac.plan"):
            n = len(self.state.casualties)
            await self.say("casualty.ready", {"n": n}, f"Оценка на възможните жертви за {n} кризи (3 сценария)",
                           f"Casualty estimates for {n} crises (3 scenarios)")

    async def ticker(self):
        while True:        # evacuation progress changes the 'current' scenario continuously
            await asyncio.sleep(4)
            if self.state.casualties:
                self.recompute()

    def whatif(self, site_id: str, hazard: str, intensity: float, lead_h: float, radius_km: float | None):
        from ..model import crisis_radius
        site = self.state.sites[site_id]
        r = radius_km or crisis_radius(hazard, site["sector"], site.get("reservoir_mm3"))
        return estimate(self.state.towns, hazard, site["sector"], site["lat"], site["lon"], r, intensity, lead_h * 60, None,
                        EVAC_SHARE.get(hazard, 0), self.cfg["population"]["elderly_share"])
