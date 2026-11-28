"""Hazard and risk model: pure functions, no I/O. All indices are 0..1, scores 0..100."""
import math
import time
from datetime import datetime, timezone

from .geo import dist_km

HAZARDS = ["flood", "fire", "temp", "wind", "snow", "air", "seismic", "tech", "landslide"]
HORIZONS = ["now", "h24", "h72"]

LABELS = {
    "hazards": {
        "flood": {"bg": "наводнение", "en": "flood"}, "fire": {"bg": "пожар", "en": "wildfire"},
        "temp": {"bg": "екстремни температури", "en": "extreme temperature"},
        "wind": {"bg": "буря/силен вятър", "en": "storm wind"}, "snow": {"bg": "снегонавяване", "en": "heavy snow"},
        "air": {"bg": "замърсяване на въздуха", "en": "air pollution"},
        "seismic": {"bg": "земетресение", "en": "earthquake"},
        "tech": {"bg": "техногенна/радиационна авария", "en": "technological/radiological accident"},
        "landslide": {"bg": "свлачище", "en": "landslide"}},
    "sectors": {
        "agri": {"bg": "Земеделие и храни", "en": "Agriculture & food"}, "water": {"bg": "Водни ресурси", "en": "Water"},
        "health": {"bg": "Здравеопазване", "en": "Health"}, "defense": {"bg": "Отбранителна промишленост", "en": "Defence industry"},
        "nuclear": {"bg": "Ядрена енергетика", "en": "Nuclear"}, "thermal": {"bg": "ТЕЦ и въгледобив", "en": "Thermal power & mining"},
        "hydro": {"bg": "Хидроенергетика", "en": "Hydropower"}, "grid": {"bg": "Електропренос", "en": "Power grid"},
        "gas_oil": {"bg": "Газ и нефт", "en": "Gas & oil"}, "rail": {"bg": "Жп и градски транспорт", "en": "Rail & metro"},
        "air": {"bg": "Въздушен транспорт", "en": "Aviation"}, "port": {"bg": "Пристанища", "en": "Ports"},
        "road": {"bg": "Пътна инфраструктура", "en": "Roads"}, "telecom": {"bg": "Телекомуникации", "en": "Telecom"},
        "media": {"bg": "Радио, ТВ, пощи", "en": "Broadcast & post"}, "gov": {"bg": "Държавно управление", "en": "Government"},
        "science": {"bg": "Наука и технологии", "en": "Science"}},
    "levels": [{"bg": "нисък", "en": "low"}, {"bg": "жълт", "en": "yellow"},
               {"bg": "оранжев", "en": "orange"}, {"bg": "червен", "en": "red"}],
    "horizons": {"now": {"bg": "в момента", "en": "now"}, "h24": {"bg": "прогноза до 24 ч", "en": "forecast ≤24 h"},
                 "h72": {"bg": "прогноза до 72 ч", "en": "forecast ≤72 h"}},
}

#                 flood fire temp wind snow  air  seis tech slide
VULN = {
    "agri":    [.50, .40, .30, .30, .40, .20, .50, .60, 0.40],
    "water":   [.95, .20, .20, .20, .20, .05, .90, .30, 0.70],
    "health":  [.60, .50, .60, .30, .50, .50, .80, .80, 0.50],
    "defense": [.50, .90, .40, .30, .30, .10, .80, .90, 0.50],
    "nuclear": [.80, .50, .40, .40, .30, .05, .95, 1.0, 0.60],
    "thermal": [.60, .70, .50, .40, .50, .20, .70, .70, 0.60],
    "hydro":   [.90, .30, .20, .30, .40, .05, .85, .30, 0.80],
    "grid":    [.60, .70, .60, .80, .80, .05, .70, .40, 0.70],
    "gas_oil": [.50, .90, .30, .30, .30, .10, .80, .90, 0.80],
    "rail":    [.70, .40, .50, .50, .80, .10, .70, .40, 0.80],
    "air":     [.60, .40, .30, .80, .80, .30, .60, .40, 0.30],
    "port":    [.70, .40, .20, .80, .40, .10, .60, .60, 0.40],
    "road":    [.50, .30, .30, .40, .70, .10, .50, .30, 0.90],
    "telecom": [.50, .50, .50, .70, .50, .05, .70, .30, 0.60],
    "media":   [.40, .40, .30, .60, .40, .05, .60, .30, 0.40],
    "gov":     [.40, .40, .30, .30, .30, .30, .70, .50, 0.30],
    "science": [.60, .50, .30, .30, .30, .05, .90, 1.0, 0.50],
}
CRIT = {"nuclear": 1.0, "water": .9, "grid": .9, "health": .9, "gas_oil": .85, "thermal": .8, "hydro": .8,
        "telecom": .8, "defense": .8, "science": .8, "gov": .75, "air": .7, "rail": .7, "port": .7,
        "media": .6, "road": .5, "agri": .5}
# sector -> sectors it depends on (used for cascading risk and continuity planning)
DEPENDS = {"telecom": ["grid"], "health": ["grid", "water", "telecom"], "water": ["grid"], "rail": ["grid", "telecom"],
           "air": ["grid", "telecom", "gas_oil"], "port": ["grid"], "gov": ["grid", "telecom"],
           "media": ["grid", "telecom"], "thermal": ["gas_oil"], "nuclear": ["grid", "water"], "gas_oil": ["grid"],
           "road": ["telecom"], "defense": ["grid"], "agri": ["grid"], "science": ["grid"],
           "grid": ["thermal", "nuclear", "hydro"], "hydro": []}
NATECH = {"nuclear", "gas_oil", "defense", "thermal", "science"}   # natural hazard -> technological accident
RIVER_SECTORS = {"water", "hydro", "port", "nuclear"}              # sites that get their own GloFAS discharge query
CASCADE_KM, CASCADE_FACTOR = 60.0, 0.35


def clamp(x, lo=0.0, hi=1.0):
    return max(lo, min(hi, x))


def _g(d, *keys, default=None):
    for k in keys:
        if not isinstance(d, dict):
            return default
        d = d.get(k)
    return default if d is None else d


def intensity(mag, d_km, depth_km) -> float:
    """Rough macroseismic intensity estimate at a site (screening only, not an engineering GMPE)."""
    r = math.sqrt(d_km ** 2 + max(depth_km, 1) ** 2)
    return 1.5 * mag - 3.0 * math.log10(r + 1) + 2.2


# Which inputs are satellite observations (shown as such in the interface)
SAT_SOURCES = {"S1", "S2", "S5P", "FIRMS"}
SOURCE_LABEL = {"ECMWF": "ECMWF", "GloFAS": "GloFAS", "CAMS": "CAMS", "EMSC": "EMSC", "S1": "Sentinel-1", "S2": "Sentinel-2",
                "S5P": "Sentinel-5P", "FIRMS": "VIIRS/MODIS", "ground": "ground", "scenario": "exercise", "derived": "derived"}
HOTSPOT_KM = 5.0


def _age_weight(date_iso, now) -> float:
    """Satellite evidence fades: full weight for 7 days, half to 14 days, then ignored."""
    try:
        t = datetime.fromisoformat(str(date_iso).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return 0.0
    age_d = (now - t) / 86400
    return 1.0 if age_d <= 7 else 0.5 if age_d <= 14 else 0.0


def sat_signals(site: dict, sat: dict | None, hotspots: list, now=None, fire_weather: float = 0.0) -> list:
    """Turn satellite products near a site into hazard signals. Thresholds are screening heuristics."""
    now = now or time.time()
    out = []
    sat = sat or {}
    for key, prod in (("s1", "S1"), ("s2", "S2")):
        p = sat.get(key)
        if p and p.get("water") is not None and p.get("water_ref") is not None:
            v = clamp((p["water"] - p["water_ref"] - 0.05) / 0.25) * _age_weight(p.get("date"), now)
            if v > 0.02:
                out.append({"hazard": "flood", "src": prod, "v": v, "metric": "water", "from": p["water_ref"], "to": p["water"], "date": p.get("date")})
    near = [(dist_km(site["lat"], site["lon"], f["lat"], f["lon"]), f) for f in hotspots]
    near = [(d, f) for d, f in near if d <= HOTSPOT_KM and now - f["time"] <= 48 * 3600]
    p = sat.get("s2")
    # Burn scar (dNBR). Leaf fall, snow, cloud shadow and changing reservoir levels also lower NBR, so it counts only
    # off-water, from moderate severity (dNBR >= 0.27), and with support: fire weather, a hotspot, or high severity (>= 0.44).
    if p and p.get("nbr") is not None and p.get("nbr_ref") is not None and (p.get("water_ref") or 0) < 0.2:
        dnbr = p["nbr_ref"] - p["nbr"]
        supported = fire_weather >= 0.15 or near or dnbr >= 0.44
        v = 0.9 * clamp((dnbr - 0.27) / 0.4) * _age_weight(p.get("date"), now) if supported else 0.0
        if v > 0.02:
            out.append({"hazard": "fire", "src": "S2", "v": v, "metric": "dnbr", "from": p["nbr_ref"], "to": p["nbr"], "date": p.get("date")})
    p = sat.get("s5p")
    if p and p.get("so2") is not None and p.get("so2_ref") is not None:
        a = clamp((p["so2"] - p["so2_ref"] - 2e-4) / 8e-4) * _age_weight(p.get("date"), now)
        if a > 0.02:
            if site["sector"] in NATECH:
                out.append({"hazard": "tech", "src": "S5P", "v": a, "metric": "so2", "from": p["so2_ref"], "to": p["so2"], "date": p.get("date")})
            out.append({"hazard": "air", "src": "S5P", "v": 0.7 * a, "metric": "so2", "from": p["so2_ref"], "to": p["so2"], "date": p.get("date")})
    if near:
        d0 = min(d for d, _ in near)
        frp = max(f.get("frp", 0) for _, f in near)
        v = clamp(0.5 + 0.1 * len(near) + frp / 100) * (1 - 0.5 * d0 / HOTSPOT_KM)
        out.append({"hazard": "fire", "src": "FIRMS", "v": v, "metric": "hotspots", "from": len(near), "to": round(d0, 1),
                    "date": datetime.fromtimestamp(max(f["time"] for _, f in near), timezone.utc).isoformat()})
    return out


def site_hazards(site: dict, cell: dict | None, river: dict | None, quakes: list, sat: dict | None, now=None, hotspots=None):
    """Return ({hazard: {now,h24,h72}, '_src': {hazard: {horizon: source}}, '_sat': [signals]}, missing_inputs)."""
    now = now or time.time()
    h = {k: {"now": 0.0, "h24": 0.0, "h72": 0.0} for k in HAZARDS}
    src = {k: {"now": None, "h24": None, "h72": None} for k in HAZARDS}

    def put(hazard, hz, v, tag):
        if v > h[hazard][hz] + 1e-9:
            h[hazard][hz], src[hazard][hz] = v, tag

    missing = []
    w, a = (cell or {}).get("weather"), (cell or {}).get("air")
    if w:
        for hz in HORIZONS:
            x = w[hz]
            put("flood", hz, 0.85 * clamp(x["precip"] / (160.0 if hz == "h72" else 100.0)), "ECMWF")
            dry = 0.5 + 0.5 * clamp(w.get("dry_days", 0) / 7.0)
            put("fire", hz, clamp((x["tmax"] - 20) / 20) * clamp((60 - x["rhmin"]) / 45) * (0.6 + 0.4 * clamp(x["wind"] / 40)) * dry, "ECMWF")
            put("temp", hz, max(clamp((x["app_max"] - 32) / 12), clamp((-10 - x["app_min"]) / 20)), "ECMWF")
            put("wind", hz, clamp((x["gust"] - 60) / 70), "ECMWF")
            put("snow", hz, clamp(x["snow"] / (80.0 if hz == "h72" else 50.0)), "ECMWF")
    else:
        missing.append("weather")
    if river and river.get("q_p95", 0) > 2:
        base = max(river["q_p95"], 2 * river.get("q_p50", 0))
        for hz, key in (("now", "q_now"), ("h24", "q24"), ("h72", "q72")):
            put("flood", hz, clamp((river[key] / base - 1.0) / 2.0), "GloFAS")
    elif site["sector"] in RIVER_SECTORS and river is None:
        missing.append("discharge")
    if a:
        for hz in HORIZONS:
            put("air", hz, clamp((a[hz]["eaqi"] - 40) / 80), "CAMS")
    else:
        missing.append("air")
    for q in quakes:
        age_h = (now - q["time"]) / 3600
        if age_h > 72 or age_h < 0:
            continue
        v = clamp((intensity(q["mag"], dist_km(site["lat"], site["lon"], q["lat"], q["lon"]), q.get("depth", 10)) - 4) / 5)
        if age_h > 24:
            v *= 0.5
        put("seismic", "now", v, "EMSC")
        put("seismic", "h24", v * 0.5, "EMSC")      # aftershock allowance
        put("seismic", "h72", v * 0.3, "EMSC")
    signals = sat_signals(site, sat, hotspots or [], now, fire_weather=max(h["fire"]["now"], h["fire"]["h24"]))
    for sg in signals:                               # satellites observe the present; fire persists a little
        put(sg["hazard"], "now", sg["v"], sg["src"])
        if sg["src"] == "FIRMS":
            put("fire", "h24", 0.7 * sg["v"], "FIRMS")
            put("fire", "h72", 0.4 * sg["v"], "FIRMS")
    if site["sector"] in NATECH:
        for hz in HORIZONS:
            put("tech", hz, 0.6 * max(h["seismic"][hz], h["flood"][hz]), "derived")
            if site["sector"] in ("gas_oil", "defense"):
                put("tech", hz, 0.5 * h["fire"][hz], "derived")
    h["_src"], h["_sat"] = src, signals
    return h, missing


def apply_scenarios(site: dict, h: dict, scenarios: dict):
    for sc in scenarios.values():
        d = dist_km(site["lat"], site["lon"], sc["lat"], sc["lon"])
        if d <= sc["radius_km"]:
            decay = 1 - 0.5 * d / max(sc["radius_km"], 0.1)
            for hz in HORIZONS:
                v = sc["values"][hz] * decay
                if v > h[sc["hazard"]][hz]:
                    h[sc["hazard"]][hz] = v
                    h["_src"][sc["hazard"]][hz] = "scenario"


def top_source(h: dict, hazard: str, hz: str):
    return (h.get("_src") or {}).get(hazard, {}).get(hz)


def base_score(sector: str, h: dict, hz: str):
    """Combine hazards (noisy-OR), weight by sector vulnerability and criticality."""
    prod, contrib = 1.0, []
    for i, k in enumerate(HAZARDS):
        c = h[k][hz] * VULN[sector][i]
        prod *= 1 - c
        contrib.append((k, c))
    score = 100 * (1 - prod) * (0.7 + 0.3 * CRIT[sector])
    contrib.sort(key=lambda x: -x[1])
    return score, [{"hazard": k, "c": round(c, 3)} for k, c in contrib[:3] if c > 0.02]


def level(score: float, th: dict) -> int:
    return 3 if score >= th["red"] else 2 if score >= th["orange"] else 1 if score >= th["yellow"] else 0


def crisis_radius(hazard: str, sector: str, reservoir_mm3: float | None = None) -> float:
    if hazard == "tech":
        return 30.0 if sector == "nuclear" else 5.0 if sector == "science" else 7.0
    if hazard == "flood":
        if sector in ("water", "hydro"):
            # planning heuristic: a bigger reservoir floods further downstream (15 Mm3 -> 15 km, 650 Mm3 -> 25 km)
            return round(min(30.0, max(10.0, 8 + 6 * math.log10(reservoir_mm3))), 1) if reservoir_mm3 else 20.0
        return 8.0
    return {"fire": 10.0, "seismic": 25.0, "landslide": 2.0}.get(hazard, 0.0)


EVAC_SHARE = {"tech": 1.0, "flood": 0.4, "fire": 0.6, "seismic": 0.2, "landslide": 0.05}
