"""Casualty estimation model. Order-of-magnitude planning figures, not forecasts.

Published bases
  seismic      PAGER empirical model, Jaiswal & Wald (USGS OFR 2009-1136): rate = Phi(ln(MMI/theta)/beta).
               Bulgaria sits in the report's Eastern Europe group; the Romania parameters (17.50, 0.24) are the default.
  flood (dam)  Graham 1999, USBR DSO-99-06: fatality rate by flood severity and warning time.
  flood (other) Jonkman et al. 2008 'remaining zone' lognormal depth function (parameters to be re-checked
               against the paper; reported mortality range there is 0-0.02).
Everything marked basis='assumption' is a placeholder rate with no published calibration.
"""
import math

from .geo import dist_km

PAGER = {"theta": 17.50, "beta": 0.24}
# Graham (1999): severity -> rate for warning <15 min, 15-60 min, >60 min
GRAHAM = {"low": (0.01, 0.007, 0.003), "medium": (0.15, 0.04, 0.03), "high": (0.75, 0.75, 0.75)}
JONKMAN_REMAINING = {"mu": 7.60, "sigma": 2.75}
EXPOSED_SHARE = {"seismic": 1.0, "tech": 1.0, "flood": 0.4, "fire": 0.6, "landslide": 0.05}
INJURY_RATIO = {"seismic": 3, "flood": 2, "fire": 5, "tech": 10, "landslide": 2}       # all assumptions
ASSUMED = {"fire": (0.002, 0.3), "tech": (0.005, 0.3), "landslide": (0.02, 0.2)}        # (rate at x=1, factor if warned)
ELDERLY_BASE = 0.24
METHOD = {
    "seismic": {"basis": "published", "bg": "PAGER (Jaiswal и Wald, USGS OFR 2009-1136), параметри за Румъния", "en": "PAGER (Jaiswal & Wald, USGS OFR 2009-1136), Romania parameters"},
    "flood_dam": {"basis": "published", "bg": "Graham 1999 (USBR DSO-99-06): тежест на вълната × време за предупреждение", "en": "Graham 1999 (USBR DSO-99-06): flood severity × warning time"},
    "flood": {"basis": "published", "bg": "Jonkman и др. 2008, „останала зона“; дълбочината е допускане", "en": "Jonkman et al. 2008 'remaining zone'; depth is assumed"},
    "fire": {"basis": "assumption", "bg": "Допускане – няма калибриран модел", "en": "Assumption – no calibrated model"},
    "tech": {"basis": "assumption", "bg": "Допускане – няма калибриран модел", "en": "Assumption – no calibrated model"},
    "tech_nuclear": {"basis": "exposure", "bg": "Само брой облъчени лица в зоната; остри жертви не се моделират", "en": "Exposed persons in the zone only; acute deaths are not modelled"},
    "landslide": {"basis": "assumption", "bg": "Допускане – няма калибриран модел", "en": "Assumption – no calibrated model"},
}


def phi(z: float) -> float:
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def warn_cat(lead_min: float) -> int:
    return 0 if lead_min < 15 else 1 if lead_min <= 60 else 2


def rate(kind: str, x: float, d_km: float, cat: int):
    """Fatality rate among people still present. x = hazard index 0..1 at the settlement."""
    if x <= 0.02:
        return 0.0
    if kind == "seismic":
        return phi(math.log((4 + 5 * x) / PAGER["theta"]) / PAGER["beta"])
    if kind == "flood_dam":
        sev = "high" if x >= 0.9 and d_km <= 5 else "medium" if x >= 0.5 else "low"
        return GRAHAM[sev][cat]
    if kind == "flood":
        depth = 0.5 + 3.5 * x
        return phi((math.log(depth) - JONKMAN_REMAINING["mu"]) / JONKMAN_REMAINING["sigma"])
    base, warned = ASSUMED[kind]
    return base * x * (warned if cat else 1.0)


def kind_of(hazard: str, sector: str):
    if hazard == "tech":
        return "tech_nuclear" if sector in ("nuclear", "science") else "tech"
    if hazard == "flood":
        return "flood_dam" if sector in ("water", "hydro") else "flood"
    return hazard if hazard in ("seismic", "fire", "landslide") else None


def estimate(towns: dict, hazard: str, sector: str, lat: float, lon: float, radius_km: float, intensity: float,
             lead_min: float = 0, plan: dict | None = None, evac_share: float = 0.0, elderly_default: float = ELDERLY_BASE):
    kind = kind_of(hazard, sector)
    if kind is None:
        return None
    radius = radius_km if radius_km > 0 else 10.0
    tasks = {t["town_id"]: t for t in (plan or {}).get("tasks", [])}
    started = bool(plan) and plan["status"] in ("active", "paused", "completed", "returning")
    scen = {k: {"fatal": 0.0, "present": 0} for k in ("no_action", "current", "full_plan")}
    rows, exposed = [], 0
    for t in towns.values():
        d = dist_km(lat, lon, t["lat"], t["lon"])
        if d > radius:
            continue
        x = intensity * (1 - 0.5 * d / radius)
        par = t["pop"] * EXPOSED_SHARE[hazard]
        frail = 1.0 if kind == "seismic" else 1 + (t.get("elderly", elderly_default) - ELDERLY_BASE)
        task = tasks.get(t["id"])
        out_now = min(par, task["evacuated"]) if task and started else 0
        out_full = min(par, task["people"] - task["unassigned"]) if task else min(par, t["pop"] * evac_share)
        present = {"no_action": par, "current": par - out_now, "full_plan": par - out_full}
        cats = {"no_action": 0, "current": warn_cat(lead_min), "full_plan": 2}
        exposed += par
        row = {"town_id": t["id"], "name": t["name"], "x": round(x, 2), "exposed": int(par)}
        for k in scen:
            scen[k]["present"] += int(present[k])
            if kind != "tech_nuclear":
                f = present[k] * rate(kind, x, d, cats[k]) * frail
                scen[k]["fatal"] += f
                row[k] = round(f, 1)
        rows.append(row)
    spread = 3.0 if METHOD[kind]["basis"] == "published" else 5.0
    out = {"kind": kind, "hazard": hazard, "method": METHOD[kind], "radius_km": radius, "intensity": round(intensity, 2),
           "lead_min": round(lead_min), "exposed": int(exposed), "mitigable": kind != "seismic", "scenarios": {},
           "towns": sorted(rows, key=lambda r: -r.get("no_action", r["exposed"]))[:8]}
    for k, v in scen.items():
        s = {"present": v["present"]}
        if kind != "tech_nuclear":
            s["fatal"] = {"lo": round(v["fatal"] / spread), "mid": round(v["fatal"]), "hi": round(v["fatal"] * spread)}
            s["injured"] = round(v["fatal"] * INJURY_RATIO[hazard])
        out["scenarios"][k] = s
    if kind != "tech_nuclear":
        out["saved_now"] = out["scenarios"]["no_action"]["fatal"]["mid"] - out["scenarios"]["current"]["fatal"]["mid"]
        out["saved_full"] = out["scenarios"]["no_action"]["fatal"]["mid"] - out["scenarios"]["full_plan"]["fatal"]["mid"]
    return out
