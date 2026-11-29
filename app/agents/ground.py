import time

from ..geo import dist_km
from ..ground import HAZARD_FROM_READING, TYPES, active, hazard_of, index
from .base import Agent


class GroundSensing(Agent):
    """Agent 8 - ground (in-situ) data: open station feeds plus readings pushed by sensors, institutions, citizens."""
    name = "ground"
    title = {"bg": "Наземни данни (сензори)", "en": "Ground data (in-situ sensors)"}
    role = ("You are an in-situ monitoring analyst. Compare ground sensor readings with satellite/model data and say "
            "plainly whether the ground truth confirms, contradicts or adds to the picture.")
    topics = ("tick", "ground.push")

    def _expire(self):
        keep = {r["id"] for r in active(self.state.ground)}
        for k in [k for k in self.state.ground if k not in keep]:
            del self.state.ground[k]

    def store(self, r: dict) -> dict:
        rid = r.get("id") or f"{r.get('source', 'manual')}:{r.get('station') or f'{r['lat']:.3f},{r['lon']:.3f}'}:{r['type']}"
        rec = {"id": rid, "type": r["type"], "lat": float(r["lat"]), "lon": float(r["lon"]), "value": float(r["value"]),
               "ts": float(r.get("ts") or time.time()), "source": r.get("source", "manual"), "station": r.get("station", ""),
               "weight": float(r.get("weight", 0.5 if r["type"] == "citizen_report" else 1.0)), "note": str(r.get("note", ""))[:200],
               "sim": bool(r.get("sim", False)), "n": int(r.get("n", 1))}
        if r["type"] in HAZARD_FROM_READING:
            rec["hazard"] = r.get("hazard")
        rec["index"] = round(index(rec), 3)
        self.state.ground[rid] = rec
        return rec

    async def handle(self, msg):
        st = self.state
        if msg["topic"] == "tick":
            for r in await self.ctx.sources.fetch_ground():
                self.store(r)
            self._expire()
            hot = sum(1 for r in st.ground.values() if hazard_of(r) and r["index"] > 0.2)
            await self.say("ground.ready", {"n": len(st.ground)}, f"Наземни данни: {len(st.ground)} показания, {hot} над прага",
                           f"Ground data: {len(st.ground)} readings, {hot} above threshold")
        else:
            recs = [self.store(r) for r in msg["payload"]["readings"]]
            self._expire()
            st.save()
            r = recs[0]
            near = min(st.sites.values(), key=lambda s: dist_km(s["lat"], s["lon"], r["lat"], r["lon"]))
            t = TYPES[r["type"]]
            await self.say("ground.changed", {"ids": [x["id"] for x in recs]},
                           f"Ново наземно показание: {t['bg']} = {r['value']:g} {t['unit']} близо до {near['name']['bg']}" + (f" (+{len(recs) - 1})" if len(recs) > 1 else ""),
                           f"New ground reading: {t['en']} = {r['value']:g} {t['unit']} near {near['name']['en']}" + (f" (+{len(recs) - 1})" if len(recs) > 1 else ""))
