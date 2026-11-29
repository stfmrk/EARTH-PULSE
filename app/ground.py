"""Ground (in-situ) data layer: reading types, thresholds and their effect on hazard indices.

A reading is {id, type, lat, lon, value, ts, source, station, weight?, hazard?, note?}.
Thresholds are screening defaults - replace them with the station's own alarm levels where known.
"""
import time

from .geo import dist_km

# type: hazard it informs, value at index 0 (lo) and index 1 (hi), influence radius km, time-to-live h
TYPES = {
    "pm25":             {"hazard": "air", "lo": 25, "hi": 150, "km": 15, "ttl": 3, "unit": "µg/m³", "bg": "ФПЧ2.5", "en": "PM2.5"},
    "pm10":             {"hazard": "air", "lo": 50, "hi": 300, "km": 15, "ttl": 3, "unit": "µg/m³", "bg": "ФПЧ10", "en": "PM10"},
    "radiation":        {"hazard": "tech", "lo": 0.3, "hi": 5.0, "km": 30, "ttl": 6, "unit": "µSv/h", "bg": "Радиационен фон", "en": "Gamma dose rate"},
    "river_level":      {"hazard": "flood", "lo": 70, "hi": 130, "km": 20, "ttl": 6, "unit": "% flood stage", "bg": "Ниво на река/язовир", "en": "River/dam level"},
    "rain_1h":          {"hazard": "flood", "lo": 15, "hi": 60, "km": 15, "ttl": 2, "unit": "mm/h", "bg": "Валеж за 1 ч", "en": "Rain 1 h"},
    "wind_gust":        {"hazard": "wind", "lo": 60, "hi": 130, "km": 30, "ttl": 2, "unit": "km/h", "bg": "Порив на вятъра", "en": "Wind gust"},
    "air_temp":         {"hazard": "temp", "lo": 35, "hi": 45, "km": 30, "ttl": 2, "unit": "°C", "bg": "Температура", "en": "Air temperature"},
    "ground_motion":    {"hazard": "landslide", "lo": 2, "hi": 50, "km": 3, "ttl": 24, "unit": "mm/day", "bg": "Движение на склон", "en": "Slope movement"},
    "structural":       {"hazard": "tech", "lo": 0.3, "hi": 1.0, "km": 1, "ttl": 6, "unit": "0-1", "bg": "Структурен мониторинг", "en": "Structural monitoring"},
    "fire_detect":      {"hazard": "fire", "lo": 0, "hi": 1, "km": 5, "ttl": 2, "unit": "0/1", "bg": "Детектор за пожар/дим", "en": "Fire/smoke detector"},
    "flood_detect":     {"hazard": "flood", "lo": 0, "hi": 1, "km": 5, "ttl": 3, "unit": "0/1", "bg": "Детектор за наводнение", "en": "Flood detector"},
    "citizen_report":   {"hazard": None, "lo": 0, "hi": 1, "km": 5, "ttl": 3, "unit": "0-1", "bg": "Сигнал от граждани", "en": "Citizen report"},
    "traffic_event":    {"hazard": None, "lo": 0, "hi": 1, "km": 5, "ttl": 6, "unit": "0/1", "bg": "Пътно събитие (наводнен/заледен път, вятър)", "en": "Road event (flooding/ice/wind)"},
    "road_closed":      {"hazard": None, "lo": 0, "hi": 1, "km": 3, "ttl": 24, "unit": "0/1", "bg": "Затворен път", "en": "Road closed"},
    "power_outage":     {"hazard": None, "lo": 0, "hi": 1, "km": 10, "ttl": 12, "unit": "customers", "bg": "Прекъснато електрозахранване", "en": "Power outage"},
    "shelter_capacity": {"hazard": None, "lo": 0, "hi": 1, "km": 5, "ttl": 720, "unit": "places", "bg": "Капацитет за настаняване", "en": "Shelter capacity"},
}
CITIZEN_WEIGHT = 0.5      # unverified reports count half until an institution's sensor confirms
HAZARD_FROM_READING = ("citizen_report", "traffic_event")   # these readings carry their own hazard


def index(r: dict) -> float:
    """Reading -> 0..1 hazard index."""
    t = TYPES[r["type"]]
    v = float(r["value"])
    if r["type"] == "air_temp":
        return max(0.0, min(1.0, max((v - 35) / 10, (-15 - v) / 20)))
    return max(0.0, min(1.0, (v - t["lo"]) / (t["hi"] - t["lo"])))


def hazard_of(r: dict):
    return r.get("hazard") if r["type"] in HAZARD_FROM_READING else TYPES[r["type"]]["hazard"]


def active(readings: dict, now=None) -> list:
    now = now or time.time()
    return [r for r in readings.values() if now - r["ts"] <= TYPES[r["type"]]["ttl"] * 3600]


def apply_ground(site: dict, h: dict, readings: list) -> list:
    """Raise the 'now' hazard of a site from nearby ground readings. Returns the readings that mattered."""
    used = []
    for r in readings:
        hz = hazard_of(r)
        if hz not in h:
            continue
        km = TYPES[r["type"]]["km"]
        d = dist_km(site["lat"], site["lon"], r["lat"], r["lon"])
        if d > km:
            continue
        v = index(r) * float(r.get("weight", 1.0)) * (1 - 0.5 * d / km)
        if v > h[hz]["now"] + 0.01:
            h[hz]["now"] = v
            if "_src" in h:
                h["_src"][hz]["now"] = "ground"
            used.append(r["id"])
    return used
