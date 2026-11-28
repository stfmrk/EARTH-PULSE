import asyncio
import time

from ..geo import dist_km
from ..model import LABELS, SAT_SOURCES, SOURCE_LABEL, crisis_radius
from .base import Agent


class EarlyWarning(Agent):
    """Agent 4 - raises, updates and clears flags (including forecast-based ones) and proposes crises."""
    name = "warning"
    title = {"bg": "Ранно предупреждение", "en": "Early warning"}
    role = ("You are an early-warning duty officer. Write a short alert bulletin (max 5 sentences): what is "
            "expected, when, which facility, and 2-3 preparatory actions. Use only the facts given.")
    topics = ("risk.ready",)

    def _text(self, site, r):
        hz = r["drivers"][0]["hazard"] if r["drivers"] else None
        src = r["drivers"][0].get("src") if r["drivers"] else None
        score = r["now"] if r["horizon"] == "now" else r[r["horizon"]]
        out = {}
        for lg in ("bg", "en"):
            lvl = LABELS["levels"][r["lvl"]][lg]
            hzt = LABELS["hazards"][hz][lg] if hz else ("каскаден ефект" if lg == "bg" else "cascading effect")
            out[lg] = (f"{site['name'][lg]}: {lvl} риск ({score:.0f}/100) – {hzt}, {LABELS['horizons'][r['horizon']][lg]}"
                       if lg == "bg" else
                       f"{site['name'][lg]}: {lvl} risk ({score:.0f}/100) – {hzt}, {LABELS['horizons'][r['horizon']][lg]}")
            if src in SAT_SOURCES:
                out[lg] += (" · потвърдено от " if lg == "bg" else " · confirmed by ") + SOURCE_LABEL[src]
        return hz, src, score, out

    async def _enrich(self, alert, site, r):
        for lg in ("bg", "en"):
            facts = (f"Facility: {site['name'][lg]} (sector {LABELS['sectors'][site['sector']][lg]}). "
                     f"Risk now {r['now']}, 24h {r['h24']}, 72h {r['h72']} of 100. Level {LABELS['levels'][r['lvl']]['en']}. "
                     f"Horizon: {r['horizon']}. Drivers with data source: {r['drivers']}. Cascade: {r['cascade']}. "
                     f"Satellite evidence: {self.state.hazards[site['id']].get('_sat')}. "
                     f"Exercise: {self.state.exercise()}.")
            text, ai = await self.think(facts, lg, "")
            if ai:
                alert.setdefault("ai", {})[lg] = text

    async def handle(self, msg):
        st, now = self.state, time.time()
        new = upd = cleared = enrich = 0
        for sid, r in st.risk.items():
            site, a = st.sites[sid], st.alerts.get(sid)
            if r["lvl"] == 0:
                if a and a["status"] == "open":
                    a["calm"] = a.get("calm", 0) + 1
                    if a["calm"] >= (1 if st.exercise() else 2):
                        a.update(status="cleared", updated=now)
                        cleared += 1
                continue
            hz, src, score, text = self._text(site, r)
            if not a or a["status"] != "open":
                a = st.alerts[sid] = {"id": st.next_id("alert"), "site_id": sid, "opened": now, "status": "open", "ai": {}}
                new += 1
                fresh = True
            else:
                fresh = a["level"] != r["lvl"] or a["horizon"] != r["horizon"]
                upd += fresh
            fresh = fresh or a.get("src") != src
            a.update(level=r["lvl"], horizon=r["horizon"], hazard=hz, src=src, sat=src in SAT_SOURCES, score=round(score, 1),
                     text=text, calm=0, exercise=st.exercise())
            if fresh:
                a["updated"] = now
                if r["lvl"] >= 2 and enrich < 2:
                    enrich += 1
                    asyncio.create_task(self._enrich(a, site, r))
        proposed = await self._crises(now)
        st.save()
        if new or upd or cleared or proposed:
            open_n = sum(1 for a in st.alerts.values() if a["status"] == "open")
            await self.say("alert.changed", {"new": new, "updated": upd, "cleared": cleared},
                           f"Флагове: {new} нови, {upd} променени, {cleared} свалени (активни {open_n})",
                           f"Flags: {new} new, {upd} changed, {cleared} cleared ({open_n} open)")

    async def _crises(self, now) -> int:
        st, n = self.state, 0
        red = sorted((s for s, r in st.risk.items() if r["lvl_now"] == 3 and r["drivers_now"]), key=lambda s: -st.risk[s]["now"])
        for sid in red:
            site, hz = st.sites[sid], st.risk[sid]["drivers_now"][0]["hazard"]
            match = None
            for c in st.crises.values():
                recent = c["status"] in ("proposed", "active") or \
                    (c["status"] in ("dismissed", "closed") and now - c.get("closed", 0) < (600 if st.exercise() else 6 * 3600))
                if recent and c["hazard"] == hz and dist_km(site["lat"], site["lon"], c["lat"], c["lon"]) <= max(40.0, c["radius_km"]):
                    match = c
                    break
            if match:
                if sid not in match["sites"] and match["status"] in ("proposed", "active"):
                    match["sites"].append(sid)
                continue
            a = st.alerts.get(sid) or {}
            lead = (now - a.get("opened", now)) / 60
            for sc in st.scenarios.values():      # exercises: notional lead time of the stage the scenario started at
                if sc["hazard"] == hz and dist_km(site["lat"], site["lon"], sc["lat"], sc["lon"]) <= sc["radius_km"]:
                    lead = max(lead, sc.get("lead_h", 0) * 60)
            cid = st.next_id("crisis")
            st.crises[cid] = {"lead_min": round(lead),"id": cid, "hazard": hz, "site_id": sid, "sites": [sid], "lat": site["lat"], "lon": site["lon"],
                              "radius_km": crisis_radius(hz, site["sector"], site.get("reservoir_mm3")), "status": "proposed", "opened": now,
                              "score": st.risk[sid]["now"], "exercise": st.exercise(),
                              "intensity": round(st.hazards[sid][hz]["now"], 3),
                              "src": st.risk[sid]["drivers_now"][0].get("src"), "sat": st.risk[sid]["sat"]}
            n += 1
            await self.say("crisis.proposed", {"crisis_id": cid},
                           f"ПРЕДЛОЖЕНИЕ ЗА КРИЗА {cid}: {LABELS['hazards'][hz]['bg']} при {site['name']['bg']}",
                           f"CRISIS PROPOSED {cid}: {LABELS['hazards'][hz]['en']} at {site['name']['en']}")
        return n
