"""Road traffic: live incidents and speeds for monitoring and evacuation control.

Sources
- TomTom Traffic API (free key, freemium: 2 500 non-tile + 50 000 tile requests per day)
  * Incident Details v5 - accidents, jams, closures, roadworks, flooding/ice/wind on roads. bbox max 10 000 km2.
  * Flow Segment Data v4 - current vs free-flow speed and roadClosure of the road segment nearest to a point.
  * Raster flow / incident tiles - map layer, proxied by KRIZA so the key stays on the server.
- Bulgarian National Access Point (sipbg.gov.bg, DATEX II) - optional; endpoint and key come with registration.
  The parser below is tolerant (DATEX II v2 and v3 tag names) but has NOT been tested against the live feed.
In mode=sim and for exercise plans every value is synthetic and labelled as such.
"""
import hashlib
import math
import re
import time
import xml.etree.ElementTree as ET

from .geo import dist_km, seg_dist_km

TT_INCIDENTS = "https://api.tomtom.com/traffic/services/5/incidentDetails"
TT_FLOW = "https://api.tomtom.com/traffic/services/4/flowSegmentData/absolute/10/json"
TT_TILE = {"flow": "https://api.tomtom.com/traffic/map/4/tile/flow/relative0/{z}/{x}/{y}.png",
           "incidents": "https://api.tomtom.com/traffic/map/4/tile/incidents/s3/{z}/{x}/{y}.png"}
TT_FIELDS = ("{incidents{type,geometry{type,coordinates},properties{id,iconCategory,magnitudeOfDelay,"
             "events{description,code,iconCategory},startTime,endTime,from,to,length,delay,roadNumbers}}}")
MAX_BBOX_KM2 = 10000

# TomTom iconCategory -> code, label, hazard it is evidence of (on the road itself)
ICONS = {
    0: ("unknown", "Събитие", "Event", None),
    1: ("accident", "Пътнотранспортно произшествие", "Accident", None),
    2: ("fog", "Мъгла", "Fog", None),
    3: ("danger", "Опасни условия", "Dangerous conditions", None),
    4: ("rain", "Дъжд", "Rain", None),
    5: ("ice", "Заледяване", "Ice", "snow"),
    6: ("jam", "Задръстване", "Jam", None),
    7: ("lane_closed", "Затворена лента", "Lane closed", None),
    8: ("road_closed", "Затворен път", "Road closed", None),
    9: ("roadworks", "Ремонт на пътя", "Road works", None),
    10: ("wind", "Силен вятър", "Wind", "wind"),
    11: ("flooding", "Наводнен път", "Flooding", "flood"),
    14: ("broken_down", "Аварирало МПС", "Broken-down vehicle", None),
}
CODES = {v[0]: k for k, v in ICONS.items()}
MAGNITUDE = {0: ("неизвестно", "unknown"), 1: ("малко", "minor"), 2: ("умерено", "moderate"), 3: ("голямо", "major"), 4: ("неопределено", "indefinite")}
JAM_RATIO = 0.4          # current / free-flow speed below this = jam on an evacuation route
SLOW_RATIO = 0.7


def label(code: str) -> dict:
    c = ICONS[CODES.get(code, 0)]
    return {"bg": c[1], "en": c[2]}


# ---- geometry ------------------------------------------------------------------------------
def bbox_km2(minlon, minlat, maxlon, maxlat) -> float:
    return 111.32 * math.cos(math.radians(minlat)) * (maxlon - minlon) * 110.57 * (maxlat - minlat)


def tiles(minlon, minlat, maxlon, maxlat, dlon=1.0, dlat=0.9) -> list:
    """Split a bbox into tiles under the 10 000 km2 limit of Incident Details."""
    out, lat = [], minlat
    while lat < maxlat - 1e-9:
        lon, la2 = minlon, min(maxlat, lat + dlat)
        while lon < maxlon - 1e-9:
            lo2 = min(maxlon, lon + dlon)
            out.append((round(lon, 4), round(lat, 4), round(lo2, 4), round(la2, 4)))
            lon = lo2
        lat = la2
    assert all(bbox_km2(*t) <= MAX_BBOX_KM2 for t in out)
    return out


def useful_tiles(bbox: dict, points: list, margin=0.2) -> list:
    """Country tiles that contain at least one site or settlement (skips the sea and neighbouring countries)."""
    return [t for t in tiles(bbox["minlon"], bbox["minlat"], bbox["maxlon"], bbox["maxlat"])
            if any(t[0] - margin <= lon <= t[2] + margin and t[1] - margin <= lat <= t[3] + margin for lat, lon in points)]


def sample_line(coords: list, step_km=2.0, cap=10) -> list:
    """[(lat, lon)] points every step_km along a polyline, at most cap points (always includes both ends)."""
    if len(coords) == 1:
        return coords
    pts, acc = [coords[0]], 0.0
    for (a, b), (c, d) in zip(coords, coords[1:]):
        seg = dist_km(a, b, c, d)
        pos = step_km - acc                      # distance into this segment of the next sample
        while pos < seg:
            f = pos / seg
            pts.append((a + (c - a) * f, b + (d - b) * f))
            pos += step_km
        acc = (acc + seg) % step_km if seg else acc
    if pts[-1] != coords[-1]:
        pts.append(coords[-1])
    if len(pts) > cap:
        k = (len(pts) - 1) / (cap - 1)
        pts = [pts[round(i * k)] for i in range(cap)]
    return pts


def near_segment(inc: dict, alat, alon, blat, blon, km=2.0) -> bool:
    return any(seg_dist_km(lat, lon, alat, alon, blat, blon) <= km for lat, lon in inc["pts"])


# ---- TomTom parsers --------------------------------------------------------------------------
def parse_incidents(js: dict, source="TomTom") -> list:
    out = []
    for f in js.get("incidents") or []:
        p, g = f.get("properties") or {}, f.get("geometry") or {}
        raw = g.get("coordinates") or []
        if g.get("type") == "Point":
            coords = [(raw[1], raw[0])] if len(raw) >= 2 else []
        else:
            coords = [(c[1], c[0]) for c in raw if isinstance(c, (list, tuple)) and len(c) >= 2]
        if not coords:
            continue
        cat = int(p.get("iconCategory") or 0)
        code = ICONS.get(cat, ICONS[0])[0]
        events = p.get("events") or []
        mid = coords[len(coords) // 2]
        out.append({
            "id": f"{source.lower()}:{p.get('id') or hashlib.md5(str(coords[:3]).encode()).hexdigest()[:12]}",
            "source": source, "code": code, "label": label(code), "hazard": ICONS.get(cat, ICONS[0])[3],
            "magnitude": int(p.get("magnitudeOfDelay") or 0), "delay_s": int(p.get("delay") or 0),
            "length_m": int(p.get("length") or 0), "from": p.get("from") or "", "to": p.get("to") or "",
            "roads": p.get("roadNumbers") or [], "start": p.get("startTime"), "end": p.get("endTime"),
            "desc": "; ".join(e.get("description", "") for e in events if e.get("description"))[:200],
            "lat": mid[0], "lon": mid[1], "line": [[round(a, 5), round(b, 5)] for a, b in coords[:200]],
            "pts": sample_line(coords), "sim": False,
        })
    return out


def parse_flow(js: dict) -> dict | None:
    f = js.get("flowSegmentData")
    if not f or not f.get("freeFlowSpeed"):
        return None
    cur, free = float(f.get("currentSpeed") or 0), float(f["freeFlowSpeed"])
    coords = (f.get("coordinates") or {}).get("coordinate") or []
    return {"speed": round(cur), "free": round(free), "ratio": round(min(1.0, cur / free), 2) if free else 1.0,
            "closed": bool(f.get("roadClosure")), "confidence": f.get("confidence"), "frc": f.get("frc"),
            "tt": f.get("currentTravelTime"), "tt_free": f.get("freeFlowTravelTime"),
            "road": [[round(c["latitude"], 5), round(c["longitude"], 5)] for c in coords[:: max(1, len(coords) // 30)]]}


# ---- DATEX II (Bulgarian NAP) - tolerant, untested against the live feed ---------------------------
DATEX_MAP = (   # (substring of situationRecord type or management type, code)
    ("roadclosed", "road_closed"), ("carriagewayclosures", "road_closed"), ("roadorcarriagewayorlanemanagement", "lane_closed"),
    ("accident", "accident"), ("maintenanceworks", "roadworks"), ("roadworks", "roadworks"), ("constructionworks", "roadworks"),
    ("abnormaltraffic", "jam"), ("vehicleobstruction", "broken_down"), ("flooding", "flooding"), ("poorenvironment", "danger"),
    ("weatherrelatedroadconditions", "ice"), ("ice", "ice"), ("snow", "ice"), ("wind", "wind"), ("fog", "fog"),
)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_datex(xml_text: str, source="NAP") -> list:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    out = []
    for rec in root.iter():
        if _local(rec.tag) != "situationRecord":
            continue
        typ = next((v for k, v in rec.attrib.items() if _local(k) == "type"), "")
        text = " ".join([typ] + [(e.text or "") for e in rec.iter() if _local(e.tag) in
                        ("roadOrCarriagewayOrLaneManagementType", "roadMaintenanceType", "accidentType", "abnormalTrafficType",
                         "poorEnvironmentType", "weatherRelatedRoadConditionType", "obstructionType", "environmentalObstructionType")]).lower()
        code = next((c for k, c in DATEX_MAP if k in text.replace(" ", "")), "unknown")
        lats = [float(e.text) for e in rec.iter() if _local(e.tag) == "latitude" and e.text and re.match(r"^-?\d+(\.\d+)?$", e.text.strip())]
        lons = [float(e.text) for e in rec.iter() if _local(e.tag) == "longitude" and e.text and re.match(r"^-?\d+(\.\d+)?$", e.text.strip())]
        coords = list(zip(lats, lons))
        if not coords:
            continue
        rid = rec.attrib.get("id") or hashlib.md5(ET.tostring(rec)[:400]).hexdigest()[:12]
        comment = next((e.text for e in rec.iter() if _local(e.tag) == "value" and e.text and len(e.text.strip()) > 3), "")
        start = next((e.text for e in rec.iter() if _local(e.tag) == "overallStartTime"), None)
        end = next((e.text for e in rec.iter() if _local(e.tag) == "overallEndTime"), None)
        mid = coords[len(coords) // 2]
        out.append({"id": f"{source.lower()}:{rid}", "source": source, "code": code, "label": label(code),
                    "hazard": ICONS[CODES.get(code, 0)][3], "magnitude": 4 if code == "road_closed" else 0, "delay_s": 0,
                    "length_m": 0, "from": "", "to": "", "roads": [], "start": start, "end": end, "desc": (comment or "").strip()[:200],
                    "lat": mid[0], "lon": mid[1], "line": [[round(a, 5), round(b, 5)] for a, b in coords[:200]],
                    "pts": sample_line(coords), "sim": False})
    return out


# ---- simulation (mode=sim and exercises) -----------------------------------------------------------
def _h(*parts) -> float:
    return int(hashlib.md5("|".join(map(str, parts)).encode()).hexdigest()[:8], 16) / 0xFFFFFFFF


BACKGROUND = (   # sim mode: a few everyday events on the main motorways
    ("roadworks", 42.585, 23.255, 42.553, 23.191, "A6 Struma", 2),
    ("jam", 42.664, 23.380, 42.681, 23.300, "Sofia ring road", 2),
    ("accident", 42.305, 24.570, 42.295, 24.640, "A1 Trakia", 3),
    ("roadworks", 43.205, 27.600, 43.215, 27.700, "A2 Hemus", 1),
)


def sim_background(hour: int) -> list:
    out = []
    for i, (code, a, b, c, d, road, mag) in enumerate(BACKGROUND):
        if code != "roadworks" and _h(hour, i) < 0.4:
            continue
        coords = [(a, b), ((a + c) / 2, (b + d) / 2), (c, d)]
        out.append({"id": f"sim:bg{i}", "source": "simulation", "code": code, "label": label(code), "hazard": None,
                    "magnitude": mag, "delay_s": 300 * mag, "length_m": int(dist_km(a, b, c, d) * 1000), "from": road, "to": "",
                    "roads": [road.split()[0]], "start": None, "end": None, "desc": "SIMULATION", "lat": coords[1][0], "lon": coords[1][1],
                    "line": [list(x) for x in coords], "pts": coords, "sim": True})
    return out


SC_EVENTS = {"flood": ("flooding", "road_closed"), "fire": ("road_closed",), "wind": ("wind", "broken_down"),
             "snow": ("ice", "jam"), "seismic": ("road_closed", "jam"), "landslide": ("road_closed",), "tech": ("road_closed",)}


def sim_scenario(sc: dict, towns: list) -> list:
    """Exercise: road events a scenario at stage 'occurring' would cause - e.g. a flooded and closed road near the dam."""
    if sc["stage"] != "occurring" or sc["hazard"] not in SC_EVENTS:
        return []
    near = sorted(towns, key=lambda t: dist_km(sc["lat"], sc["lon"], t["lat"], t["lon"]))[:4]
    out = []
    for i, code in enumerate(SC_EVENTS[sc["hazard"]]):
        t = near[i % len(near)]
        f = 0.35 + 0.3 * _h(sc["id"], i)                 # somewhere between the hazard and the settlement
        lat, lon = sc["lat"] + (t["lat"] - sc["lat"]) * f, sc["lon"] + (t["lon"] - sc["lon"]) * f
        coords = [(lat - 0.004, lon - 0.006), (lat, lon), (lat + 0.004, lon + 0.006)]
        out.append({"id": f"sim:{sc['id']}:{i}", "source": "simulation", "code": code, "label": label(code),
                    "hazard": ICONS[CODES[code]][3], "magnitude": 4 if code == "road_closed" else 3, "delay_s": 1800,
                    "length_m": 1200, "from": t["name"]["en"], "to": "", "roads": [], "start": None, "end": None,
                    "desc": f"SIMULATION – {sc['name']['en']}", "lat": lat, "lon": lon, "line": [list(x) for x in coords],
                    "pts": coords, "sim": True, "scenario": sc["id"]})
    return out


def sim_flow(plan: dict, task: dict, frac: float, now=None) -> dict:
    """Exercise flow: the exit roads of settlements being evacuated slow down while the plan is active."""
    now = now or time.time()
    base = 0.85 + 0.15 * _h(task["town_id"], int(now // 900))
    if plan["status"] == "active" and task["evacuated"] < task["people"]:
        surge = min(1.0, task["people"] / 6000) * (1.0 if frac < 0.3 else 0.5)
        base -= 0.55 * surge * (0.7 + 0.3 * _h(task["town_id"], frac))
    free = 90 if frac > 0.3 else 50
    ratio = round(max(0.1, min(1.0, base)), 2)
    return {"speed": round(free * ratio), "free": free, "ratio": ratio, "closed": False, "confidence": 1, "frc": "FRC2",
            "tt": None, "tt_free": None, "road": [], "sim": True}
