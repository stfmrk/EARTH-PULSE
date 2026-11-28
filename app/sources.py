"""Data feeds.

Copernicus-derived, no account: GloFAS discharge (CEMS), CAMS air quality and ECMWF-based weather via
Open-Meteo; Sentinel-1/2 scene catalogue of the Copernicus Data Space Ecosystem (CDSE).
CDSE Sentinel Hub Statistical API (OAuth client): Sentinel-1 SAR water, Sentinel-2 NDWI water and NBR burn,
Sentinel-5P SO2. NASA FIRMS (MAP_KEY): VIIRS/MODIS active-fire hotspots. Seismic: EMSC FDSN event service.
In mode=sim every feed is synthetic and labelled as such; a failed live feed is reported, never faked.
"""
import asyncio
import csv
import io
import math
import time
from datetime import datetime, timedelta, timezone

import httpx

from .geo import cell_key
from .model import RIVER_SECTORS

OM_WEATHER = "https://api.open-meteo.com/v1/forecast"
OM_FLOOD = "https://flood-api.open-meteo.com/v1/flood"
OM_AIR = "https://air-quality-api.open-meteo.com/v1/air-quality"
EMSC = "https://www.seismicportal.eu/fdsnws/event/1/query"
CDSE_CAT = "https://catalogue.dataspace.copernicus.eu/odata/v1/Products"
CDSE_TOKEN = "https://identity.dataspace.copernicus.eu/auth/realms/CDSE/protocol/openid-connect/token"
CDSE_STATS = "https://sh.dataspace.copernicus.eu/api/v1/statistics"
SENSOR_COMMUNITY = "https://data.sensor.community/airrohr/v1/filter/country=BG"
METAR = "https://aviationweather.gov/api/data/metar"
FIRMS = "https://firms.modaps.eosdis.nasa.gov/api/area/csv"
BBOX = {"minlat": 40.8, "maxlat": 44.6, "minlon": 21.8, "maxlon": 29.2}   # Bulgaria + margin

# Sentinel-2 L2A: share of water pixels (NDWI > 0.2) and mean NBR (burn index)
EVAL_S2 = """//VERSION=3
function setup(){return{input:[{bands:["B03","B08","B12","dataMask"]}],
 output:[{id:"default",bands:2,sampleType:"FLOAT32"},{id:"dataMask",bands:1}]}}
function evaluatePixel(s){var ndwi=(s.B03-s.B08)/(s.B03+s.B08);var nbr=(s.B08-s.B12)/(s.B08+s.B12);
 return{default:[ndwi>0.2?1:0,nbr],dataMask:[s.dataMask]}}"""
# Sentinel-1 GRD: share of pixels with VV backscatter below ~-18 dB (0.0158 linear) = open water; works through cloud
EVAL_S1 = """//VERSION=3
function setup(){return{input:[{bands:["VV","dataMask"]}],
 output:[{id:"default",bands:1,sampleType:"FLOAT32"},{id:"dataMask",bands:1}]}}
function evaluatePixel(s){return{default:[s.VV<0.0158?1:0],dataMask:[s.dataMask]}}"""
# Sentinel-5P L2: SO2 total column (mol/m2)
EVAL_S5P = """//VERSION=3
function setup(){return{input:[{bands:["SO2","dataMask"]}],
 output:[{id:"default",bands:1,sampleType:"FLOAT32"},{id:"dataMask",bands:1}]}}
function evaluatePixel(s){return{default:[s.SO2],dataMask:[s.dataMask]}}"""
S5P_SECTORS = {"gas_oil", "thermal", "defense", "nuclear", "science"}


def _vals(xs):
    return [x for x in xs if x is not None]


def _sum(xs):
    return float(sum(_vals(xs)))


def _max(xs, d=0.0):
    v = _vals(xs)
    return float(max(v)) if v else d


def _min(xs, d=0.0):
    v = _vals(xs)
    return float(min(v)) if v else d


def _pct(xs, p):
    v = sorted(_vals(xs))
    return float(v[min(len(v) - 1, int(p * len(v)))]) if v else 0.0


def _chunks(xs, n):
    for i in range(0, len(xs), n):
        yield xs[i:i + n]


class Sources:
    def __init__(self, cfg: dict, state):
        self.cfg, self.state = cfg, state
        self.sim = cfg["general"]["mode"] == "sim"
        self.token = {"value": None, "exp": 0}

    # ---- helpers -------------------------------------------------------------------------
    def _status(self, name, ok, detail, count=0, off=False):
        self.state.sources[name] = {"ok": ok, "detail": detail, "count": count, "ts": time.time(), "sim": self.sim, "off": off}

    async def _om(self, client, url, points, params):
        """Open-Meteo multi-location query -> {point_index: json}."""
        out = {}
        for chunk in _chunks(list(enumerate(points)), 40):
            q = dict(params, latitude=",".join(f"{p[1][0]:.3f}" for p in chunk),
                     longitude=",".join(f"{p[1][1]:.3f}" for p in chunk))
            r = await client.get(url, params=q)
            r.raise_for_status()
            data = r.json()
            data = data if isinstance(data, list) else [data]
            for (i, _), d in zip(chunk, data):
                out[i] = d
        return out

    @staticmethod
    def _now_idx(times):
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:00")
        for i, t in enumerate(times):
            if t >= now:
                return i
        return max(0, len(times) - 1)

    # ---- feature extraction --------------------------------------------------------------
    def _weather_features(self, d):
        h = d["hourly"]
        i = self._now_idx(h["time"])

        def win(a, b):
            a, b = max(0, a), max(0, b)
            return {"tmax": _max(h["temperature_2m"][a:b]), "rhmin": _min(h["relative_humidity_2m"][a:b], 100),
                    "wind": _max(h["wind_speed_10m"][a:b]), "gust": _max(h["wind_gusts_10m"][a:b]),
                    "precip": _sum(h["precipitation"][a:b]), "snow": _sum(h["snowfall"][a:b]),
                    "app_max": _max(h["apparent_temperature"][a:b]), "app_min": _min(h["apparent_temperature"][a:b])}
        dry = 0
        for day in range(7):
            if _sum(h["precipitation"][max(0, i - 24 * (day + 1)):max(0, i - 24 * day)]) >= 1.0:
                break
            dry += 1
        return {"now": win(i - 24, i + 1), "h24": win(i, i + 24), "h72": win(i, i + 72), "dry_days": dry,
                "t": h["temperature_2m"][i], "wind_dir": h["wind_direction_10m"][i],
                "precip7d": _sum(h["precipitation"][max(0, i - 168):i])}

    def _air_features(self, d):
        h = d["hourly"]
        i = self._now_idx(h["time"])
        return {"now": {"eaqi": _max(h["european_aqi"][max(0, i - 3):i + 1])}, "h24": {"eaqi": _max(h["european_aqi"][i:i + 24])},
                "h72": {"eaqi": _max(h["european_aqi"][i:i + 72])}, "pm25": h["pm2_5"][i], "pm10": h["pm10"][i],
                "no2": h["nitrogen_dioxide"][i], "so2": h["sulphur_dioxide"][i], "o3": h["ozone"][i]}

    @staticmethod
    def _river_features(d):
        t, v = d["daily"]["time"], d["daily"]["river_discharge"]
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        i = next((k for k, x in enumerate(t) if x >= today), len(t) - 1)
        past = v[:i] or v
        if not _vals(v):
            return None
        return {"q_now": _max(v[max(0, i - 1):i + 1]), "q24": _max(v[i:i + 2]), "q72": _max(v[i:i + 4]),
                "q7d": _max(v[i:]), "q_p50": _pct(past, 0.5), "q_p95": _pct(past, 0.95)}

    # ---- main fetch ----------------------------------------------------------------------
    async def fetch_all(self) -> dict:
        deg = self.cfg["general"]["cell_deg"]
        sites = list(self.state.sites.values())
        cells = sorted({cell_key(s["lat"], s["lon"], deg) for s in sites})
        pts = [tuple(map(float, c.split(","))) for c in cells]
        rivers = [s for s in sites if s["sector"] in RIVER_SECTORS]
        if self.sim:
            return self._simulate(cells, rivers)
        obs = {"cells": {c: {} for c in cells}, "rivers": {}, "quakes": [], "ts": time.time()}
        async with httpx.AsyncClient(timeout=40, headers={"User-Agent": "kriza-agents/1.0"}) as client:
            await asyncio.gather(self._weather(client, cells, pts, obs), self._air(client, cells, pts, obs),
                                 self._rivers(client, rivers, obs), self._quakes(client, obs))
        return obs

    async def _weather(self, client, cells, pts, obs):
        try:
            res = await self._om(client, OM_WEATHER, pts, {
                "hourly": "temperature_2m,relative_humidity_2m,apparent_temperature,precipitation,snowfall,"
                          "wind_speed_10m,wind_gusts_10m,wind_direction_10m",
                "past_days": 7, "forecast_days": 4, "timezone": "GMT"})
            for i, d in res.items():
                obs["cells"][cells[i]]["weather"] = self._weather_features(d)
            self._status("weather", True, "ECMWF/ERA5 via Open-Meteo", len(res))
        except Exception as e:
            self._status("weather", False, f"{type(e).__name__}: {e}"[:160])

    async def _air(self, client, cells, pts, obs):
        try:
            res = await self._om(client, OM_AIR, pts, {
                "hourly": "european_aqi,pm2_5,pm10,nitrogen_dioxide,sulphur_dioxide,ozone",
                "past_days": 1, "forecast_days": 4, "timezone": "GMT"})
            for i, d in res.items():
                obs["cells"][cells[i]]["air"] = self._air_features(d)
            self._status("air", True, "Copernicus CAMS via Open-Meteo", len(res))
        except Exception as e:
            self._status("air", False, f"{type(e).__name__}: {e}"[:160])

    async def _rivers(self, client, rivers, obs):
        params = {"daily": "river_discharge", "past_days": 92, "forecast_days": 7}
        n = 0
        try:
            try:
                res = await self._om(client, OM_FLOOD, [(s["lat"], s["lon"]) for s in rivers], params)
                items = [(rivers[i], d) for i, d in res.items()]
            except httpx.HTTPStatusError:      # one cell without a river fails the batch -> query one by one
                items = []
                for s in rivers:
                    try:
                        r = await client.get(OM_FLOOD, params=dict(params, latitude=s["lat"], longitude=s["lon"]))
                        if r.status_code == 200:
                            items.append((s, r.json()))
                    except httpx.HTTPError:
                        pass
            for s, d in items:
                f = self._river_features(d)
                if f:
                    obs["rivers"][s["id"]] = f
                    n += 1
            self._status("discharge", n > 0, "Copernicus CEMS GloFAS via Open-Meteo", n)
        except Exception as e:
            self._status("discharge", False, f"{type(e).__name__}: {e}"[:160])

    async def _quakes(self, client, obs):
        try:
            start = (datetime.now(timezone.utc) - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%S")
            r = await client.get(EMSC, params=dict(BBOX, format="json", minmag=2.5, start=start, limit=200))
            if r.status_code == 204:
                self._status("seismic", True, "EMSC seismicportal.eu", 0)
                return
            r.raise_for_status()
            for f in r.json().get("features", []):
                p = f.get("properties", {})
                try:
                    t = datetime.fromisoformat(str(p["time"]).replace("Z", "+00:00"))
                    if t.tzinfo is None:
                        t = t.replace(tzinfo=timezone.utc)
                    obs["quakes"].append({"mag": float(p["mag"]), "lat": float(p["lat"]), "lon": float(p["lon"]),
                                          "depth": abs(float(p.get("depth") or 10)), "time": t.timestamp(),
                                          "place": p.get("flynn_region", "")})
                except (KeyError, TypeError, ValueError):
                    continue
            self._status("seismic", True, "EMSC seismicportal.eu", len(obs["quakes"]))
        except Exception as e:
            self._status("seismic", False, f"{type(e).__name__}: {e}"[:160])

    # ---- simulation ----------------------------------------------------------------------
    def _simulate(self, cells, rivers) -> dict:
        hour = int(time.time() // 3600)
        obs = {"cells": {}, "rivers": {}, "quakes": [], "ts": time.time()}
        for k, c in enumerate(cells):
            n = 0.5 + 0.5 * math.sin(hour * 0.7 + k * 1.3)      # deterministic slow wobble 0..1
            win = {"tmax": 9 + 5 * n, "rhmin": 55 + 20 * n, "wind": 10 + 12 * n, "gust": 22 + 25 * n,
                   "precip": 6 * n, "snow": 0.0, "app_max": 7 + 5 * n, "app_min": -2 + 4 * n}
            obs["cells"][c] = {
                "weather": {"now": dict(win), "h24": dict(win), "h72": dict(win, precip=14 * n), "dry_days": int(4 * n),
                            "t": 6 + 5 * n, "wind_dir": (hour * 15 + k * 20) % 360, "precip7d": 12 * n},
                "air": {"now": {"eaqi": 25 + 20 * n}, "h24": {"eaqi": 28 + 22 * n}, "h72": {"eaqi": 30 + 22 * n},
                        "pm25": 8 + 10 * n, "pm10": 14 + 14 * n, "no2": 12 + 15 * n, "so2": 3 + 4 * n, "o3": 40 + 20 * n}}
        for k, s in enumerate(rivers):
            n = 0.5 + 0.5 * math.sin(hour * 0.5 + k)
            q = 20 + 15 * n
            obs["rivers"][s["id"]] = {"q_now": q, "q24": q * 1.05, "q72": q * 1.1, "q7d": q * 1.15, "q_p50": 22, "q_p95": 38}
        for name, n in (("weather", len(cells)), ("air", len(cells)), ("discharge", len(rivers)), ("seismic", 0)):
            self._status(name, True, "SIMULATED feed (mode=sim)", n)
        return obs

    # ---- Copernicus Data Space Ecosystem (satellite) ------------------------------------
    # ---- Copernicus quota accounting (KRIZA's own count; the CDSE dashboard is authoritative) ----
    def _usage(self) -> dict:
        month = datetime.now(timezone.utc).strftime("%Y-%m")
        u = self.state.usage
        if u.get("month") != month:
            u.clear()
            u.update(month=month, requests=0, pu=0.0, stats=0, images=0, paused=0)
        return u

    def count(self, kind: str, resp, est_pu: float):
        u = self._usage()
        hdr = resp.headers.get("x-processunits") if resp is not None else None
        try:
            pu = float(hdr) if hdr else est_pu
        except ValueError:
            pu = est_pu
        u["requests"] += 1
        u["pu"] = round(u["pu"] + pu, 3)
        u[kind] = u.get(kind, 0) + 1
        u["measured"] = bool(hdr) or u.get("measured", False)

    def budget_ok(self, operator=False) -> bool:
        """Routine work stops at budget_stop of the monthly quota; operator requests run until the quota is used up."""
        if self.sim:
            return True
        c, u = self.cfg["cdse"], self._usage()
        share = max(u["requests"] / max(1, c["monthly_requests"]), u["pu"] / max(1, c["monthly_pu"]))
        ok = share < (1.0 if operator else c["budget_stop"])
        if not ok:
            u["paused"] = u.get("paused", 0) + 1
        return ok

    def has_cdse(self) -> bool:
        c = self.cfg["cdse"]
        return bool(c["client_id"] and c["client_secret"])

    async def scenes(self, client, site: dict) -> list:
        """Latest Sentinel-1 and Sentinel-2 acquisitions over a site from the open CDSE catalogue."""
        since = (datetime.now(timezone.utc) - timedelta(days=12)).strftime("%Y-%m-%dT00:00:00.000Z")
        out = []
        for mission in ("SENTINEL-1", "SENTINEL-2"):
            flt = (f"Collection/Name eq '{mission}' and OData.CSC.Intersects(area=geography'SRID=4326;"
                   f"POINT({site['lon']:.4f} {site['lat']:.4f})') and ContentDate/Start gt {since}")
            r = await client.get(CDSE_CAT, params={"$filter": flt, "$orderby": "ContentDate/Start desc", "$top": 2, "$expand": "Attributes"})
            r.raise_for_status()
            for p in r.json().get("value", []):
                cloud = next((a.get("Value") for a in p.get("Attributes") or [] if a.get("Name") == "cloudCover"), None)
                out.append({"mission": mission, "name": p.get("Name"), "id": p.get("Id"),
                            "start": (p.get("ContentDate") or {}).get("Start"), "cloud": cloud})
        return out

    async def _token(self, client):
        if time.time() > self.token["exp"] - 60:
            c = self.cfg["cdse"]
            r = await client.post(CDSE_TOKEN, data={"grant_type": "client_credentials", "client_id": c["client_id"],
                                                    "client_secret": c["client_secret"]})
            r.raise_for_status()
            t = r.json()
            self.token = {"value": t["access_token"], "exp": time.time() + t.get("expires_in", 600)}
        return self.token["value"]

    async def _stats(self, client, site, data: dict, evalscript: str, days: int, step: str, half_deg: float, res: float):
        """Sentinel Hub Statistical API over a box around the site -> [(interval_end, [band means])]."""
        dlon = half_deg / max(0.2, math.cos(math.radians(site["lat"])))
        now = datetime.now(timezone.utc)
        body = {"input": {"bounds": {"bbox": [site["lon"] - dlon, site["lat"] - half_deg, site["lon"] + dlon, site["lat"] + half_deg],
                                     "properties": {"crs": "http://www.opengis.net/def/crs/EPSG/0/4326"}}, "data": [data]},
                "aggregation": {"timeRange": {"from": (now - timedelta(days=days)).strftime("%Y-%m-%dT00:00:00Z"),
                                              "to": now.strftime("%Y-%m-%dT%H:%M:%SZ")},
                                "aggregationInterval": {"of": step}, "evalscript": evalscript, "resx": res, "resy": res},
                "calculations": {"default": {}}}
        r = await client.post(CDSE_STATS, json=body, headers={"Authorization": f"Bearer {await self._token(client)}"})
        r.raise_for_status()
        px = (2 * half_deg / res) ** 2
        bands = {"sentinel-2-l2a": 3, "sentinel-1-grd": 1, "sentinel-5p-l2": 1}.get(data["type"], 3)
        obs = days if data["type"] == "sentinel-5p-l2" else days / 3
        self.count("stats", r, max(0.01, px / 262144 * max(1, bands / 3) * obs * (2 if data["type"] == "sentinel-1-grd" else 1)))
        return self.parse_stats(r.json())

    @staticmethod
    def parse_stats(js: dict) -> list:
        out = []
        for it in js.get("data", []):
            bands = it.get("outputs", {}).get("default", {}).get("bands", {})
            vals = []
            for k in sorted(bands):
                stt = bands[k].get("stats", {})
                ok = stt.get("sampleCount", 0) > stt.get("noDataCount", 0) and stt.get("mean") not in (None, "NaN")
                vals.append(float(stt["mean"]) if ok else None)
            if vals and vals[0] is not None:
                out.append((it["interval"]["to"], vals))
        return out

    @staticmethod
    def _latest_vs_ref(series, idx):
        xs = [(t, v[idx]) for t, v in series if v[idx] is not None]
        if not xs:
            return None, None, None
        ref = sorted(v for _, v in xs[:-1])
        return xs[-1][1], (ref[len(ref) // 2] if ref else None), xs[-1][0]

    async def satellite(self, site: dict, operator=False) -> dict:
        """All satellite products for one site. Each product fails independently and records why."""
        if self.sim:
            return self.sim_satellite(site)
        if self.has_cdse() and not self.budget_ok(operator):
            return {"ts": time.time(), "errors": {k: "paused: monthly Copernicus quota budget reached" for k in ("s1", "s2", "s5p")}}
        rec, errors = {"ts": time.time(), "errors": {}}, {}
        async with httpx.AsyncClient(timeout=60) as client:
            if self.cfg["cdse"]["catalogue"]:
                try:
                    rec["scenes"] = await self.scenes(client, site)
                except Exception as e:
                    errors["catalogue"] = f"{type(e).__name__}: {e}"[:160]
            if self.has_cdse():
                try:
                    ser = await self._stats(client, site, {"type": "sentinel-1-grd",
                                                           "dataFilter": {"acquisitionMode": "IW", "polarization": "DV", "resolution": "HIGH"},
                                                           "processing": {"orthorectify": True, "backCoeff": "SIGMA0_ELLIPSOID"}},
                                            EVAL_S1, 36, "P6D", 0.014, 0.0003)
                    w, ref, d = self._latest_vs_ref(ser, 0)
                    if w is not None:
                        rec["s1"] = {"water": w, "water_ref": ref, "date": d, "series": [{"t": t, "water": v[0]} for t, v in ser]}
                except Exception as e:
                    errors["s1"] = f"{type(e).__name__}: {e}"[:160]
                try:
                    ser = await self._stats(client, site, {"type": "sentinel-2-l2a", "dataFilter": {"maxCloudCoverage": 50}},
                                            EVAL_S2, 30, "P5D", 0.014, 0.0003)
                    w, wref, d = self._latest_vs_ref(ser, 0)
                    nbr, nref, _ = self._latest_vs_ref(ser, 1)
                    if w is not None:
                        rec["s2"] = {"water": w, "water_ref": wref, "nbr": nbr, "nbr_ref": nref, "date": d,
                                     "series": [{"t": t, "water": v[0], "nbr": v[1]} for t, v in ser]}
                except Exception as e:
                    errors["s2"] = f"{type(e).__name__}: {e}"[:160]
                if site["sector"] in S5P_SECTORS:
                    try:
                        ser = await self._stats(client, site, {"type": "sentinel-5p-l2"}, EVAL_S5P, 15, "P1D", 0.1, 0.05)
                        so2, ref, d = self._latest_vs_ref(ser, 0)
                        if so2 is not None:
                            rec["s5p"] = {"so2": so2, "so2_ref": ref, "date": d, "series": [{"t": t, "so2": v[0]} for t, v in ser]}
                    except Exception as e:
                        errors["s5p"] = f"{type(e).__name__}: {e}"[:160]
        rec["errors"] = errors
        return rec

    async def hotspots(self) -> list:
        """Active-fire hotspots (VIIRS/MODIS) over Bulgaria from NASA FIRMS, last 2 days."""
        f = self.cfg["firms"]
        if self.sim:
            return self.sim_hotspots()
        if not f["map_key"]:
            self._status("firms", False, "needs a FIRMS MAP_KEY in config.toml", 0, off=True)
            return []
        area = f"{BBOX['minlon']},{BBOX['minlat']},{BBOX['maxlon']},{BBOX['maxlat']}"
        try:
            async with httpx.AsyncClient(timeout=40) as client:
                r = await client.get(f"{FIRMS}/{f['map_key']}/{f['source']}/{area}/2")
                r.raise_for_status()
            out = self.parse_firms(r.text)
            self._status("firms", True, f"NASA FIRMS {f['source']}", len(out))
            return out
        except Exception as e:
            self._status("firms", False, f"{type(e).__name__}: {e}"[:160])
            return []

    @staticmethod
    def parse_firms(text: str) -> list:
        out = []
        for row in csv.DictReader(io.StringIO(text)):
            try:
                if str(row.get("confidence", "")).lower() in ("l", "low"):
                    continue
                t = datetime.strptime(f"{row['acq_date']} {int(row['acq_time']):04d}", "%Y-%m-%d %H%M").replace(tzinfo=timezone.utc)
                out.append({"lat": float(row["latitude"]), "lon": float(row["longitude"]), "time": t.timestamp(),
                            "frp": float(row.get("frp") or 0), "sat": row.get("satellite", ""), "conf": row.get("confidence", "")})
            except (KeyError, ValueError):
                continue
        return out

    # ---- satellite simulation (mode=sim): reacts to exercise scenarios, satellites only see what is happening now
    def _sc_effect(self, site, hazard):
        best = 0.0
        for sc in self.state.scenarios.values():
            if sc["hazard"] == hazard and sc["stage"] == "occurring":
                d = math.hypot((site["lat"] - sc["lat"]) * 111, (site["lon"] - sc["lon"]) * 111 * math.cos(math.radians(site["lat"])))
                if d <= sc["radius_km"]:
                    best = max(best, 1 - 0.5 * d / sc["radius_km"])
        return best

    def sim_satellite(self, site: dict) -> dict:
        now = datetime.now(timezone.utc)
        days = lambda n: (now - timedelta(days=n)).isoformat()   # noqa: E731
        k = int(site["id"][1:])
        wet = site["sector"] in ("water", "hydro", "port")
        ref = 0.32 if wet else 0.03
        fl, fi, te = self._sc_effect(site, "flood"), self._sc_effect(site, "fire"), self._sc_effect(site, "tech")
        s1_now = min(1.0, ref + 0.004 * (k % 5) + 0.45 * fl)
        rec = {"ts": time.time(), "sim": True, "errors": {},
               "scenes": [{"mission": "SENTINEL-1", "name": f"SIM_S1A_IW_GRDH_{now:%Y%m%d}_{k:03d}", "start": days(0.2), "cloud": None},
                          {"mission": "SENTINEL-2", "name": f"SIM_S2B_MSIL2A_{now:%Y%m%d}_{k:03d}", "start": days(1.1), "cloud": 85 if fl else 12}],
               "s1": {"water": s1_now, "water_ref": ref, "date": days(0.2),
                      "series": [{"t": days(30 - 6 * i), "water": ref + 0.003 * ((k + i) % 4)} for i in range(5)] + [{"t": days(0.2), "water": s1_now}]}}
        nbr_ref, nbr_now = 0.45, 0.45 - 0.55 * fi
        s2_series = [{"t": days(30 - 5 * i), "water": ref + 0.002 * ((k + i) % 3), "nbr": nbr_ref - 0.01 * ((k + i) % 3)} for i in range(6)]
        if fl:   # flood under cloud: Sentinel-2 has no usable pixels, Sentinel-1 radar still sees the water
            rec["s2"] = {"water": s2_series[-1]["water"], "water_ref": ref, "nbr": s2_series[-1]["nbr"], "nbr_ref": nbr_ref, "date": days(6), "series": s2_series, "cloudy": True}
        else:
            s2_series.append({"t": days(1.1), "water": ref, "nbr": nbr_now})
            rec["s2"] = {"water": ref, "water_ref": ref, "nbr": nbr_now, "nbr_ref": nbr_ref, "date": days(1.1), "series": s2_series}
        if site["sector"] in S5P_SECTORS:
            so2_ref = 4e-5
            so2_now = so2_ref + 1.2e-3 * te if site["sector"] in ("gas_oil", "thermal", "defense") else so2_ref
            rec["s5p"] = {"so2": so2_now, "so2_ref": so2_ref, "date": days(0.5),
                          "series": [{"t": days(14 - i), "so2": so2_ref + 1e-5 * ((k + i) % 3)} for i in range(14)] + [{"t": days(0.5), "so2": so2_now}]}
        return rec

    def sim_hotspots(self) -> list:
        out = []
        for sc in self.state.scenarios.values():
            if sc["hazard"] == "fire" and sc["stage"] == "occurring":
                for i, (dy, dx, frp) in enumerate(((0.01, 0.0, 42), (-0.012, 0.015, 18), (0.004, -0.02, 27))):
                    out.append({"lat": sc["lat"] + dy, "lon": sc["lon"] + dx, "time": time.time() - 3600 * (i + 1), "frp": frp,
                                "sat": "N20", "conf": "h", "sim": True})
        self._status("firms", True, "SIMULATED feed (mode=sim)", len(out))
        return out

    # ---- ground (in-situ) feeds ----------------------------------------------------------
    async def fetch_ground(self) -> list:
        g = self.cfg["ground"]
        if self.sim:
            hour = int(time.time() // 3600)
            out = []
            for k, (name, lat, lon) in enumerate((("LBSF", 42.695, 23.406), ("LBWN", 43.232, 27.825), ("LBBG", 42.570, 27.515), ("LBPD", 42.068, 24.851))):
                n = 0.5 + 0.5 * math.sin(hour * 0.6 + k)
                out += [{"type": "wind_gust", "lat": lat, "lon": lon, "value": round(20 + 20 * n, 1), "source": "sim-metar", "station": name, "sim": True},
                        {"type": "pm25", "lat": lat + 0.02, "lon": lon - 0.05, "value": round(8 + 12 * n, 1), "source": "sim-sensor", "station": name, "sim": True, "n": 5}]
            self._status("ground_air", True, "SIMULATED feed (mode=sim)", 4)
            self._status("ground_metar", True, "SIMULATED feed (mode=sim)", 4)
            return out
        out = []
        async with httpx.AsyncClient(timeout=40, headers={"User-Agent": "kriza-agents/1.0 (crisis monitoring)"}) as client:
            if g["sensor_community"]:
                try:
                    r = await client.get(SENSOR_COMMUNITY)
                    r.raise_for_status()
                    cells = {}
                    for m in r.json():
                        loc = m.get("location") or {}
                        if str(loc.get("indoor", 0)) in ("1", "True", "true"):
                            continue
                        try:
                            key = (round(float(loc["latitude"]), 1), round(float(loc["longitude"]), 1))
                            for v in m.get("sensordatavalues", []):
                                if v.get("value_type") in ("P1", "P2"):
                                    cells.setdefault(key, {"P1": [], "P2": []})[v["value_type"]].append(float(v["value"]))
                        except (KeyError, TypeError, ValueError):
                            continue
                    for (lat, lon), c in cells.items():      # median per 0.1 deg cell tames single faulty sensors
                        for vt, typ in (("P2", "pm25"), ("P1", "pm10")):
                            xs = sorted(c[vt])
                            if xs:
                                out.append({"type": typ, "lat": lat, "lon": lon, "value": round(xs[len(xs) // 2], 1), "n": len(xs),
                                            "weight": 1.0 if len(xs) >= 3 else 0.5, "source": "sensor.community", "station": f"{lat},{lon}"})
                    self._status("ground_air", True, "sensor.community citizen PM sensors", len(cells))
                except Exception as e:
                    self._status("ground_air", False, f"{type(e).__name__}: {e}"[:160])
            if g["metar"]:
                try:
                    r = await client.get(METAR, params={"ids": g["metar_ids"], "format": "json"})
                    r.raise_for_status()
                    rows = r.json() if r.text.strip() else []
                    for m in rows:
                        base = {"lat": float(m["lat"]), "lon": float(m["lon"]), "source": "metar", "station": m.get("icaoId", ""),
                                "ts": float(m["obsTime"]) if isinstance(m.get("obsTime"), (int, float)) else time.time()}
                        gust = m.get("wgst") or m.get("wspd")
                        if isinstance(gust, (int, float)):
                            out.append(dict(base, type="wind_gust", value=round(gust * 1.852, 1)))     # knots -> km/h
                        if isinstance(m.get("temp"), (int, float)):
                            out.append(dict(base, type="air_temp", value=m["temp"]))
                    self._status("ground_metar", True, "aviationweather.gov METAR", len(rows))
                except Exception as e:
                    self._status("ground_metar", False, f"{type(e).__name__}: {e}"[:160])
        return out
