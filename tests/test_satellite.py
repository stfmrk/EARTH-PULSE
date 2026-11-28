"""Satellite pipeline in sim mode plus offline parser checks: python tests/test_satellite.py"""
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["KRIZA_MODE"] = "sim"
os.environ["KRIZA_DB"] = os.path.join(tempfile.mkdtemp(), "t.db")

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.model import sat_signals  # noqa: E402
from app.sources import Sources  # noqa: E402

# ---- offline: parsers for live responses (documented shapes) ----
now = datetime.now(timezone.utc)
csv_text = ("latitude,longitude,bright_ti4,scan,track,acq_date,acq_time,satellite,confidence,version,bright_ti5,frp,daynight\n"
            f"42.15,25.90,340.1,0.4,0.4,{now:%Y-%m-%d},{now:%H%M},N,n,2.0NRT,290.2,12.5,D\n"
            f"42.16,25.91,301.0,0.4,0.4,{now:%Y-%m-%d},{now:%H%M},N,l,2.0NRT,280.0,1.1,D\n")
hs = Sources.parse_firms(csv_text)
assert len(hs) == 1 and hs[0]["frp"] == 12.5, hs                    # low-confidence pixel dropped
stats = {"data": [{"interval": {"from": "a", "to": f"2026-11-{d:02d}T00:00:00Z"},
                   "outputs": {"default": {"bands": {"B0": {"stats": {"mean": m, "sampleCount": 100, "noDataCount": nd}}}}}}
                  for d, m, nd in ((10, 0.30, 0), (16, 0.31, 0), (22, 0.0, 100), (27, 0.78, 5))]}
ser = Sources.parse_stats(stats)
assert [round(v[0], 2) for _, v in ser] == [0.30, 0.31, 0.78], ser   # fully masked interval skipped
w, ref, d = Sources._latest_vs_ref(ser, 0)
site = {"id": "s003", "sector": "water", "lat": 42.45, "lon": 23.58}
sig = sat_signals(site, {"s1": {"water": w, "water_ref": ref, "date": now.isoformat()}}, [])
assert sig and sig[0]["src"] == "S1" and sig[0]["v"] == 1.0, sig
old = (now - timedelta(days=20)).isoformat()
assert not sat_signals(site, {"s1": {"water": w, "water_ref": ref, "date": old}}, []), "20-day-old scene must not count"
# November false alarm seen live at Iskar Dam: NBR 0.45 -> 0.26 over a reservoir, no fire weather -> no fire signal
s2 = {"s2": {"water": 0.35, "water_ref": 0.33, "nbr": 0.26, "nbr_ref": 0.45, "date": now.isoformat()}}
assert not [g for g in sat_signals(site, s2, []) if g["hazard"] == "fire"]
land = {"id": "s047", "sector": "thermal", "lat": 42.25, "lon": 26.13}
s2l = {"s2": {"water": 0.02, "water_ref": 0.02, "nbr": 0.26, "nbr_ref": 0.45, "date": now.isoformat()}}
assert not [g for g in sat_signals(land, s2l, [], fire_weather=0.4) if g["hazard"] == "fire"]       # dNBR 0.19: below moderate
s2m = {"s2": {"water": 0.02, "water_ref": 0.02, "nbr": 0.10, "nbr_ref": 0.45, "date": now.isoformat()}}  # dNBR 0.35
assert not [g for g in sat_signals(land, s2m, []) if g["hazard"] == "fire"]                       # no fire weather, no hotspot
assert [g for g in sat_signals(land, s2m, [], fire_weather=0.4) if g["hazard"] == "fire"][0]["v"] > 0
s2h = {"s2": {"water": 0.02, "water_ref": 0.02, "nbr": -0.05, "nbr_ref": 0.45, "date": now.isoformat()}}
assert [g for g in sat_signals(land, s2h, []) if g["hazard"] == "fire"][0]["v"] > 0.5             # high severity on its own
print("parsers ok: FIRMS CSV, Statistical API, S1 water 30% -> 78% =", sig[0]["v"], "| seasonal NBR drop ignored")


def wait(c, cond, what, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        s = c.get("/api/state").json()
        if cond(s):
            return s
        time.sleep(0.3)
    raise AssertionError(f"timeout waiting for: {what}")


with TestClient(app) as c:
    s = wait(c, lambda s: len(s["risk"]) == 151 and s["satellite"]["covered"] == 151, "first cycle with satellite sweep")
    assert all(a["error"] is None for a in s["agents"]), [a for a in s["agents"] if a["error"]]
    for k in ("sentinel_catalogue", "sentinel1", "sentinel2", "sentinel5p", "firms"):
        assert s["sources"][k]["ok"], (k, s["sources"][k])
    assert not s["satellite"]["detections"] and not s["satellite"]["hotspots"] and s["satellite"]["scenes"]
    print("baseline ok: 151 sites covered,", len(s["satellite"]["scenes"]), "recent scenes listed, no detections")

    # forecast stage: model flags it, satellites see nothing yet
    c.post("/api/scenario", json={"key": "flood_iskar", "stage": "forecast"})
    s = wait(c, lambda s: any(a["site_id"] == "s003" and a["horizon"] == "h72" for a in s["alerts"]), "forecast flag")
    assert not s["satellite"]["detections"] and not next(a for a in s["alerts"] if a["site_id"] == "s003")["sat"]

    # occurring: Sentinel-1 radar sees the water through cloud, Sentinel-2 is cloud-covered
    c.post("/api/scenario", json={"key": "flood_iskar", "stage": "occurring"})
    s = wait(c, lambda s: any(d["site_id"] == "s003" and d["src"] == "S1" for d in s["satellite"]["detections"]), "S1 detection")
    a = next(a for a in s["alerts"] if a["site_id"] == "s003")
    assert a["src"] == "S1" and a["sat"] and "Sentinel-1" in a["text"]["en"], a
    assert not any(d["src"] == "S2" and d["site_id"] == "s003" for d in s["satellite"]["detections"])
    d = c.get("/api/site/s003").json()
    assert d["sat"]["s2"].get("cloudy") and len(d["sat"]["s1"]["series"]) >= 5 and d["hazards"]["_src"]["flood"]["now"] == "S1"
    assert "Satellite observations confirm" in s["sitrep"]["en"]
    print("flood ok:", a["text"]["en"])

    # wildfire: VIIRS/MODIS hotspots and a Sentinel-2 burn scar
    c.post("/api/scenario", json={"key": "fire_maritsa", "stage": "occurring"})
    s = wait(c, lambda s: s["satellite"]["hotspots"] and {"FIRMS", "S2"} <= {d["src"] for d in s["satellite"]["detections"] if d["hazard"] == "fire"}, "fire detections")
    print("fire ok:", len(s["satellite"]["hotspots"]), "hotspots,", sum(d["hazard"] == "fire" for d in s["satellite"]["detections"]), "fire detections")

    # industrial accident: Sentinel-5P SO2 over the refinery
    c.post("/api/scenario", json={"key": "chem_burgas", "stage": "occurring"})
    s = wait(c, lambda s: any(d["src"] == "S5P" and d["hazard"] == "tech" for d in s["satellite"]["detections"]), "S5P SO2 detection")
    so2 = next(d for d in s["satellite"]["detections"] if d["src"] == "S5P" and d["hazard"] == "tech")
    print("SO2 ok:", c.get(f"/api/site/{so2['site_id']}").json()["site"]["name"]["en"], f"{so2['from']:.1e} -> {so2['to']:.1e} mol/m2")

    # satellite images: before/after, flood visible on radar, served as PNG, safe file names
    im = c.get("/api/site/s003/imagery", params={"product": "s1_vv"}).json()
    assert im["status"] == "ok" and im["sim"] and im["before"]["date"] < im["after"]["date"], im
    w, s_, e, n = im["bbox"]
    assert abs((n - s_) * 110.57 - 6.7) < 0.1                                          # ~6.7 km square
    a_png, b_png = c.get(im["after"]["url"]), c.get(im["before"]["url"])
    assert a_png.headers["content-type"] == "image/png" and a_png.content[:8] == b"\x89PNG\r\n\x1a\n" and a_png.content != b_png.content
    t2 = c.get("/api/site/s003/imagery", params={"product": "s2_true"}).json()
    assert t2["after"]["cloud"] == 85 and t2["before"]["cloud"] == 8                   # flood under cloud in true colour
    assert c.get("/api/site/s003/imagery", params={"product": "nope"}).status_code == 400
    assert c.get("/api/imagery/..%2F..%2Fconfig.toml").status_code == 404
    assert set(c.get("/api/meta").json()["imagery"]) == {"s2_true", "s2_swir", "s1_vv"}
    print("imagery ok:", im["after"]["file"], len(a_png.content) // 1024, "KB")

    # on-demand request and stand-down
    assert c.post("/api/site/s036/satellite").json()["ok"]
    wait(c, lambda s: any(m["sender"] == "observer" and m["topic"] == "sat.ready" for m in s["bus"]), "on-demand products")
    c.request("DELETE", "/api/scenario")
    s = wait(c, lambda s: not s["satellite"]["detections"] and not s["satellite"]["hotspots"], "satellite signals clear")
    m = c.get("/api/meta").json()
    assert m["sat_sources"] == ["FIRMS", "S1", "S2", "S5P"] and m["wms"] == {"instance": "", "layers": []}

# live mode without credentials: images report what is missing, no network call
import asyncio  # noqa: E402

from app.config import load  # noqa: E402
from app.imagery import Imagery, process_body  # noqa: E402
from app.store import State  # noqa: E402

os.environ["KRIZA_MODE"] = "live"
cfg = load()
cfg["cdse"]["client_id"] = cfg["cdse"]["client_secret"] = ""
st = State(cfg)
img = Imagery(cfg, st, Sources(cfg, st))
r = asyncio.run(img.get(st.sites["s003"], "s2_true"))
assert r["status"] == "off" and "client_id" in r["detail"]["en"], r
body = process_body(st.sites["s003"], "s1_vv", "2026-11-27")
assert body["input"]["data"][0]["type"] == "sentinel-1-grd" and body["input"]["data"][0]["processing"]["orthorectify"]
assert body["input"]["data"][0]["dataFilter"]["timeRange"] == {"from": "2026-11-27T00:00:00Z", "to": "2026-11-27T23:59:59Z"}
print("live without credentials ok:", r["detail"]["en"])
print("ALL OK")
