import math


def dist_km(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(a))


def bearing(lat1, lon1, lat2, lon2) -> float:
    p1, p2, dl = math.radians(lat1), math.radians(lat2), math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360) % 360


def angle_diff(a, b) -> float:
    return abs((a - b + 180) % 360 - 180)


COMPASS = {"bg": ["С", "СИ", "И", "ЮИ", "Ю", "ЮЗ", "З", "СЗ"], "en": ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]}


def compass(deg: float) -> dict:
    i = int((deg + 22.5) // 45) % 8
    return {"bg": COMPASS["bg"][i], "en": COMPASS["en"][i]}


def cell_key(lat, lon, deg) -> str:
    return f"{round(lat / deg) * deg:.2f},{round(lon / deg) * deg:.2f}"


def seg_dist_km(plat, plon, alat, alon, blat, blon) -> float:
    """Distance from point P to segment A-B (flat-earth approximation, fine at these scales)."""
    k = math.cos(math.radians(plat))
    ax, ay = (alon - plon) * 111.32 * k, (alat - plat) * 110.57
    bx, by = (blon - plon) * 111.32 * k, (blat - plat) * 110.57
    dx, dy = bx - ax, by - ay
    ln = dx * dx + dy * dy
    t = 0.0 if ln == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / ln))
    return math.hypot(ax + t * dx, ay + t * dy)
