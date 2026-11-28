import time

from ..geo import dist_km
from .base import Agent

PRODUCTS = {"sentinel1": "s1", "sentinel2": "s2", "sentinel5p": "s5p"}


class Observer(Agent):
    """Agent 1 - Earth observation: Copernicus feeds every cycle, a routine Sentinel sweep, on-demand Sentinel
    products for elevated sites, and VIIRS/MODIS fire hotspots."""
    name = "observer"
    title = {"bg": "Наблюдател (сателитни данни)", "en": "Observer (satellite data)"}
    role = "You are an Earth-observation analyst working with Copernicus Sentinel, GloFAS and CAMS data."
    topics = ("ground.ready", "sat.request", "scenario.changed")

    def _sweep_ids(self) -> list:
        """Routine coverage: in simulation every site, live the N least recently observed sites of the sweep sectors."""
        st = self.state
        if self.ctx.sources.sim:
            return list(st.sites)
        c = self.cfg["cdse"]
        secs = {x.strip() for x in str(c["sweep_sectors"]).split(",") if x.strip()}
        ids = sorted((s for s, x in st.sites.items() if x["sector"] in secs), key=lambda s: st.sat.get(s, {}).get("ts", 0))
        return ids[:max(0, int(c["sweep_per_cycle"]))]

    async def _satellite(self, ids: list, operator=False) -> int:
        st, src = self.state, self.ctx.sources
        errors, done = {}, 0
        for sid in ids:
            rec = await src.satellite(st.sites[sid], operator)
            merged = dict(st.sat.get(sid, {}))
            merged.update(rec)                    # a product that failed now keeps its last good value
            st.sat[sid] = merged
            for k, v in rec.get("errors", {}).items():
                errors.setdefault(k, v)
            done += 1
        if not ids:
            return 0
        now = time.time()
        n_scenes = sum(len(x.get("scenes", [])) for x in st.sat.values())
        st.sources["sentinel_catalogue"] = {"ok": "catalogue" not in errors, "detail": errors.get("catalogue") or
                                            ("SIMULATED feed (mode=sim)" if src.sim else "CDSE catalogue, Sentinel-1/2 scenes"),
                                            "count": n_scenes, "ts": now, "sim": src.sim, "off": not self.cfg["cdse"]["catalogue"], "sat": True}
        for name, key in PRODUCTS.items():
            have = sum(1 for x in st.sat.values() if x.get(key))
            if not (src.sim or src.has_cdse()):
                st.sources[name] = {"ok": False, "off": True, "detail": "needs CDSE client_id / client_secret in config.toml",
                                    "count": 0, "ts": now, "sim": False, "sat": True}
            else:
                st.sources[name] = {"ok": key not in errors, "off": False, "count": have, "ts": now, "sim": src.sim, "sat": True,
                                    "detail": errors.get(key) or ("SIMULATED feed (mode=sim)" if src.sim else "CDSE Sentinel Hub Statistical API")}
        return done

    async def handle(self, msg):
        st, topic = self.state, msg["topic"]
        if topic == "ground.ready":
            obs = await self.ctx.sources.fetch_all()
            obs["hotspots"] = await self.ctx.sources.hotspots()
            st.obs = obs
            n = await self._satellite(self._sweep_ids())
            src = st.sources
            ok = sum(1 for s in src.values() if s["ok"])
            await self.say("obs.ready", {"ts": obs["ts"]},
                           f"Данни: {ok}/{len(src)} източника · сателитен обзор на {n} обекта · {len(obs['hotspots'])} огнища (VIIRS/MODIS) · {len(obs['rivers'])} реки (GloFAS)",
                           f"Data: {ok}/{len(src)} feeds · satellite sweep of {n} sites · {len(obs['hotspots'])} fire hotspots (VIIRS/MODIS) · {len(obs['rivers'])} rivers (GloFAS)")
        elif topic == "sat.request":
            ids = msg["payload"].get("site_ids", [])[:8]
            n = await self._satellite(ids, operator=msg["sender"] == "operator")
            if self.ctx.imagery and self.cfg["imagery"]["prefetch"] and msg["sender"] != "operator" and self.ctx.sources.budget_ok():
                await self.ctx.imagery.prefetch(ids)
            await self.say("sat.ready", {"n": n}, f"Sentinel-1/2/5P продукти за {n} обекта с повишен риск",
                           f"Sentinel-1/2/5P products for {n} elevated-risk sites")
        elif topic == "scenario.changed" and self.ctx.sources.sim:
            st.obs["hotspots"] = self.ctx.sources.sim_hotspots()
            ids = [s for s, x in st.sites.items()
                   if any(dist_km(x["lat"], x["lon"], sc["lat"], sc["lon"]) <= sc["radius_km"] * 1.5 for sc in st.scenarios.values())
                   or st.sat.get(s, {}).get("sim")]
            n = await self._satellite(ids)
            await self.say("sat.ready", {"n": n}, f"Симулирани сателитни наблюдения за {n} обекта",
                           f"Simulated satellite observations for {n} sites")
