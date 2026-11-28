"""Satellite images of a site: Sentinel-2 true colour, Sentinel-2 SWIR (fire/burn) and Sentinel-1 radar.

Live: the newest suitable scene is found in the open CDSE catalogue (date, cloud cover), then rendered for a
~6.7 km square around the site by the CDSE Sentinel Hub Process API (needs the OAuth client in [cdse]).
"before" is the clearest scene 14-60 days ago, "after" the newest scene of the last 12 days.
Simulation: synthetic pictures that follow the exercise scenarios, stamped SIMULATION on the image itself.
Images are cached on disk under data/imagery and served by /api/imagery/<file>.
"""
import asyncio
import hashlib
import json
import math
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from .config import ROOT

CDSE_PROCESS = "https://sh.dataspace.copernicus.eu/api/v1/process"
CDSE_CAT = "https://catalogue.dataspace.copernicus.eu/odata/v1/Products"
SAFE = re.compile(r"^[a-z0-9_]+\.png$")

PRODUCTS = {
    "s2_true": {"mission": "SENTINEL-2", "type": "sentinel-2-l2a", "name_has": "MSIL2A",
                "label": {"bg": "Sentinel-2 · естествени цветове", "en": "Sentinel-2 · true colour"},
                "read": {"bg": "Както би го видял човек. Облаците закриват земята.", "en": "As the eye would see it. Clouds hide the ground."},
                "evalscript": """//VERSION=3
function setup(){return{input:["B02","B03","B04","dataMask"],output:{bands:4}}}
function evaluatePixel(s){return[2.5*s.B04,2.5*s.B03,2.5*s.B02,s.dataMask]}"""},
    "s2_swir": {"mission": "SENTINEL-2", "type": "sentinel-2-l2a", "name_has": "MSIL2A",
                "label": {"bg": "Sentinel-2 · инфрачервен (пожари)", "en": "Sentinel-2 · SWIR (fire)"},
                "read": {"bg": "Растителност – зелено, изгоряла площ – тъмнокафяво/червено, активен огън – ярко оранжево. Вижда през дим.",
                         "en": "Vegetation green, burn scars dark brown-red, active fire bright orange. Sees through smoke."},
                "evalscript": """//VERSION=3
function setup(){return{input:["B04","B8A","B12","dataMask"],output:{bands:4}}}
function evaluatePixel(s){return[2.5*s.B12,2.5*s.B8A,2.5*s.B04,s.dataMask]}"""},
    "s1_vv": {"mission": "SENTINEL-1", "type": "sentinel-1-grd", "name_has": "_GRD",
              "label": {"bg": "Sentinel-1 · радар", "en": "Sentinel-1 · radar"},
              "read": {"bg": "Радар: вижда през облаци и нощем. Водата е черна, градовете – ярки.",
                       "en": "Radar: sees through cloud and at night. Water is black, towns are bright."},
              "evalscript": """//VERSION=3
function setup(){return{input:["VV","dataMask"],output:{bands:4}}}
function evaluatePixel(s){var db=10*Math.log(Math.max(s.VV,1e-5))/Math.LN10;var v=Math.min(1,Math.max(0,(db+25)/25));
 return[v,v,v,s.dataMask]}"""},
}
HAZARD_PRODUCT = {"flood": "s1_vv", "fire": "s2_swir"}     # best product to look at for a detection
HALF_KM = 3.35                                             # half side of the square around the site
SIZE = 512


def bbox(site: dict) -> list:
    dlat = HALF_KM / 110.57
    dlon = HALF_KM / (111.32 * max(0.2, math.cos(math.radians(site["lat"]))))
    return [round(site["lon"] - dlon, 5), round(site["lat"] - dlat, 5), round(site["lon"] + dlon, 5), round(site["lat"] + dlat, 5)]


def process_body(site: dict, product: str, day: str) -> dict:
    """Process API request for one product on one acquisition day (YYYY-MM-DD)."""
    p = PRODUCTS[product]
    data = {"type": p["type"], "dataFilter": {"timeRange": {"from": f"{day}T00:00:00Z", "to": f"{day}T23:59:59Z"},
                                              "mosaickingOrder": "leastCC" if p["mission"] == "SENTINEL-2" else "mostRecent"}}
    if p["mission"] == "SENTINEL-1":
        data["dataFilter"].update(acquisitionMode="IW", polarization="DV", resolution="HIGH")
        data["processing"] = {"orthorectify": True, "backCoeff": "SIGMA0_ELLIPSOID"}
    return {"input": {"bounds": {"bbox": bbox(site), "properties": {"crs": "http://www.opengis.net/def/crs/EPSG/0/4326"}}, "data": [data]},
            "output": {"width": SIZE, "height": SIZE, "responses": [{"identifier": "default", "format": {"type": "image/png"}}]},
            "evalscript": p["evalscript"]}


class Imagery:
    def __init__(self, cfg: dict, state, sources):
        self.cfg, self.state, self.sources = cfg, state, sources
        self.dir = ROOT / "data" / "imagery"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.index_path = self.dir / "index.json"
        self.index = json.loads(self.index_path.read_text()) if self.index_path.exists() else {}
        self.lock = asyncio.Semaphore(2)
        self.max_cloud = float(cfg.get("imagery", {}).get("max_cloud", 40))

    def path(self, name: str) -> Path | None:
        return self.dir / name if SAFE.match(name or "") and (self.dir / name).exists() else None

    def _save_index(self):
        self.index_path.write_text(json.dumps(self.index, ensure_ascii=False))

    # ---- public -------------------------------------------------------------------------
    async def get(self, site: dict, product: str, refresh=False, cached_only=False) -> dict:
        key = f"{site['id']}_{product}"
        sim = self.sources.sim
        if sim:
            tag = self._sim_tag(site)
            rec = self.index.get(key)
            if rec and rec.get("tag") == tag and not refresh and all(self.path(rec[p]["file"]) for p in ("before", "after") if rec.get(p)):
                return dict(rec, status="ok")
            return await asyncio.to_thread(self._sim_render, site, product, tag)    # cheap, so cached_only is ignored
        if not self.sources.has_cdse():
            return {"status": "off", "detail": {"bg": "Нужни са данни за достъп до Copernicus Data Space (client_id / client_secret в config.toml).",
                                                "en": "Needs Copernicus Data Space credentials (client_id / client_secret in config.toml)."}}
        rec = self.index.get(key)
        fresh = rec and time.time() - rec.get("ts", 0) < 6 * 3600
        if rec and (fresh or cached_only) and not refresh:
            return dict(rec, status="ok")
        if cached_only:
            return {"status": "none"}
        if not self.sources.budget_ok(operator=True):
            return {"status": "error", "detail": {"bg": "Месечната квота на Copernicus е изчерпана (по сметката на KRIZA).",
                                                  "en": "The monthly Copernicus quota is used up (by KRIZA's count)."}}
        async with self.lock:
            try:
                rec = await self._live(site, product)
            except Exception as e:
                return {"status": "error", "detail": {"bg": f"{type(e).__name__}: {e}"[:200], "en": f"{type(e).__name__}: {e}"[:200]}}
        self.index[key] = rec
        self._save_index()
        return dict(rec, status="ok" if rec.get("after") or rec.get("before") else "none")

    async def prefetch(self, site_ids: list):
        """Render the most useful image for sites that just became elevated, so the operator finds it ready."""
        for sid in site_ids[:4]:
            r = self.state.risk.get(sid, {})
            hz = (r.get("drivers") or [{}])[0].get("hazard")
            try:
                await self.get(self.state.sites[sid], HAZARD_PRODUCT.get(hz, "s2_true"))
            except Exception:
                pass

    # ---- live ---------------------------------------------------------------------------
    async def _scenes(self, client, site, mission, name_has, frm, to):
        flt = (f"Collection/Name eq '{mission}' and OData.CSC.Intersects(area=geography'SRID=4326;"
               f"POINT({site['lon']:.4f} {site['lat']:.4f})') and ContentDate/Start gt {frm:%Y-%m-%dT%H:%M:%S.000Z} "
               f"and ContentDate/Start lt {to:%Y-%m-%dT%H:%M:%S.000Z}")
        r = await client.get(CDSE_CAT, params={"$filter": flt, "$orderby": "ContentDate/Start desc", "$top": 20, "$expand": "Attributes"})
        r.raise_for_status()
        out = []
        for p in r.json().get("value", []):
            if name_has not in (p.get("Name") or ""):
                continue
            cloud = next((a.get("Value") for a in p.get("Attributes") or [] if a.get("Name") == "cloudCover"), None)
            out.append({"name": p.get("Name"), "start": (p.get("ContentDate") or {}).get("Start"), "cloud": cloud})
        return out

    def _pick(self, scenes, optical, newest):
        ok = [s for s in scenes if not optical or s["cloud"] is None or s["cloud"] <= self.max_cloud]
        if not ok:
            return None
        if newest or not optical:
            return ok[0]
        return min(ok, key=lambda s: s["cloud"] if s["cloud"] is not None else 100)

    async def _live(self, site, product):
        p = PRODUCTS[product]
        optical = p["mission"] == "SENTINEL-2"
        now = datetime.now(timezone.utc)
        rec = {"site_id": site["id"], "product": product, "bbox": bbox(site), "ts": time.time(), "sim": False}
        async with httpx.AsyncClient(timeout=90) as client:
            windows = {"after": (now - timedelta(days=12), now, True), "before": (now - timedelta(days=60), now - timedelta(days=14), False)}
            for phase, (frm, to, newest) in windows.items():
                scene = self._pick(await self._scenes(client, site, p["mission"], p["name_has"], frm, to), optical, newest)
                if not scene:
                    rec[phase] = None
                    continue
                day = scene["start"][:10]
                r = await client.post(CDSE_PROCESS, json=process_body(site, product, day),
                                      headers={"Authorization": f"Bearer {await self.sources._token(client)}", "Accept": "image/png"})
                r.raise_for_status()
                bands = 2 if product == "s1_vv" else 4
                self.sources.count("images", r, max(0.005, bands / 3 * (2 if product == "s1_vv" else 1)))
                name = f"{site['id']}_{product}_{phase}_{day.replace('-', '')}.png"
                (self.dir / name).write_bytes(r.content)
                rec[phase] = {"file": name, "date": scene["start"], "cloud": scene["cloud"], "scene": scene["name"]}
        return rec

    # ---- simulation ---------------------------------------------------------------------
    def _sim_tag(self, site) -> str:
        fx = [round(self.sources._sc_effect(site, h), 2) for h in ("flood", "fire", "tech")]
        return hashlib.md5(json.dumps(fx).encode()).hexdigest()[:8]

    def _sim_render(self, site, product, tag):
        try:
            from .sim_imagery import render
        except ImportError as e:
            return {"status": "off", "detail": {"bg": f"Симулираните снимки изискват numpy и pillow ({e.name}).",
                                                "en": f"Simulated images need numpy and pillow ({e.name})."}}
        fl, fi, te = (self.sources._sc_effect(site, h) for h in ("flood", "fire", "tech"))
        now = datetime.now(timezone.utc)
        rec = {"site_id": site["id"], "product": product, "bbox": bbox(site), "ts": time.time(), "sim": True, "tag": tag}
        for phase, age_d in (("before", 20.0), ("after", 0.2 if product == "s1_vv" else 1.1)):
            active = phase == "after"
            cloud = 85 if (active and fl and product != "s1_vv") else (8 if phase == "before" else 12)
            png = render(site, product, flood=fl if active else 0, fire=fi if active else 0, smoke=te if active else 0,
                         cloud=cloud if product == "s2_true" else 0)
            name = f"{site['id']}_{product}_{phase}_sim{tag}.png"
            (self.dir / name).write_bytes(png)
            rec[phase] = {"file": name, "date": (now - timedelta(days=age_d)).isoformat(),
                          "cloud": None if product == "s1_vv" else cloud,
                          "scene": f"SIMULATION_{PRODUCTS[product]['mission']}_{(now - timedelta(days=age_d)):%Y%m%d}"}
        self.index[f"{site['id']}_{product}"] = rec
        self._save_index()
        return dict(rec, status="ok")
