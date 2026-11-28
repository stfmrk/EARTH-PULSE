from ..geo import cell_key
from ..ground import active, apply_ground
from ..model import apply_scenarios, site_hazards
from .base import Agent


class HazardAnalyst(Agent):
    """Agent 2 - turns raw observations and forecasts into hazard indices per site and horizon."""
    name = "hazard"
    title = {"bg": "Анализатор на опасностите", "en": "Hazard analyst"}
    role = ("You are a natural-hazards analyst (hydrology, meteorology, seismology, air quality). "
            "Explain hazard indices briefly and factually; never invent measurements.")
    topics = ("obs.ready", "scenario.changed", "ground.changed", "sat.ready")

    async def handle(self, msg):
        st, deg = self.state, self.cfg["general"]["cell_deg"]
        out, gaps, readings, confirmed = {}, 0, active(st.ground), 0
        for sid, site in st.sites.items():
            cell = st.obs["cells"].get(cell_key(site["lat"], site["lon"], deg))
            h, missing = site_hazards(site, cell, st.obs["rivers"].get(sid), st.obs["quakes"], st.sat.get(sid),
                                      hotspots=st.obs.get("hotspots", []))
            used = apply_ground(site, h, readings)
            confirmed += bool(used)
            apply_scenarios(site, h, st.scenarios)
            h["_ground"] = used
            h["_missing"] = missing
            gaps += bool(missing)
            out[sid] = h
        st.hazards = out
        st.sat_detections = sorted(({"site_id": sid, **sg} for sid, h in out.items() for sg in h["_sat"] if sg["v"] >= 0.25),
                                   key=lambda d: -d["v"])
        sat_n = len({d["site_id"] for d in st.sat_detections})
        ex = f", учение: {len(st.scenarios)} сценария" if st.scenarios else ""
        ex_en = f", exercise: {len(st.scenarios)} scenario(s)" if st.scenarios else ""
        await self.say("hazard.ready", {"gaps": gaps}, f"Индекси на опасност за {len(out)} обекта (сателитни сигнали: {sat_n}, наземни: {confirmed}, липсващи данни: {gaps}){ex}",
                       f"Hazard indices for {len(out)} sites (satellite signals: {sat_n}, ground: {confirmed}, data gaps: {gaps}){ex_en}")
