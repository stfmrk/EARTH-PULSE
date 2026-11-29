"""Road traffic agent: parsers, tiling, exercise simulation, closures -> evacuation routes: python tests/test_traffic.py"""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["KRIZA_MODE"] = "sim"
os.environ["KRIZA_DB"] = os.path.join(tempfile.mkdtemp(), "t.db")
os.environ.pop("TOMTOM_API_KEY", None)

from fastapi.testclient import TestClient  # noqa: E402

import app.main as M  # noqa: E402
from app.main import app  # noqa: E402
from app.sources import BBOX  # noqa: E402
from app.traffic import bbox_km2, parse_datex, parse_flow, parse_incidents, sample_line, tiles  # noqa: E402

# ---- parsers (shapes as documented by TomTom Incident Details v5 / Flow Segment Data v4) ----------
inc = parse_incidents({"incidents": [
    {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[23.30, 42.60], [23.32, 42.62], [23.34, 42.64], [23.36, 42.66]]},
     "properties": {"id": "abc", "iconCategory": 8, "magnitudeOfDelay": 4, "events": [{"description": "Closed", "code": 401, "iconCategory": 8}],
                    "from": "Pernik", "to": "Sofia", "length": 8000, "delay": 0, "roadNumbers": ["A6"]}},
    {"type": "Feature", "geometry": {"type": "Point", "coordinates": [24.75, 42.15]},
     "properties": {"id": "f1", "iconCategory": 11, "magnitudeOfDelay": 3, "events": [{"description": "Flooding"}]}},
    {"type": "Feature", "geometry": {"type": "LineString", "coordinates": []}, "properties": {"id": "empty"}}]})
assert [i["code"] for i in inc] == ["road_closed", "flooding"]
assert inc[0]["id"] == "tomtom:abc" and inc[0]["roads"] == ["A6"] and inc[0]["lat"] == 42.64 and len(inc[0]["pts"]) >= 2
assert inc[1]["hazard"] == "flood" and inc[1]["lat"] == 42.15 and inc[1]["lon"] == 24.75
fl = parse_flow({"flowSegmentData": {"frc": "FRC0", "currentSpeed": 30, "freeFlowSpeed": 120, "currentTravelTime": 400,
                                     "freeFlowTravelTime": 100, "confidence": 0.9, "roadClosure": False,
                                     "coordinates": {"coordinate": [{"latitude": 42.1, "longitude": 24.1}, {"latitude": 42.2, "longitude": 24.2}]}}})
assert fl["ratio"] == 0.25 and fl["speed"] == 30 and not fl["closed"] and fl["road"][0] == [42.1, 24.1]
assert parse_flow({"flowSegmentData": {"freeFlowSpeed": 0}}) is None
dx = parse_datex("""<d2:d2LogicalModel xmlns:d2="http://datex2.eu/schema/2/2_0" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
 <d2:payloadPublication><d2:situation id="S1"><d2:situationRecord id="R1" xsi:type="d2:MaintenanceWorks">
  <d2:validity><d2:validityTimeSpecification><d2:overallStartTime>2026-11-28T08:00:00Z</d2:overallStartTime></d2:validityTimeSpecification></d2:validity>
  <d2:generalPublicComment><d2:comment><d2:values><d2:value lang="bg">Ремонт на пътя Ботевград - Мездра</d2:value></d2:values></d2:comment></d2:generalPublicComment>
  <d2:groupOfLocations><d2:locationForDisplay><d2:latitude>42.95</d2:latitude><d2:longitude>23.80</d2:longitude></d2:locationForDisplay></d2:groupOfLocations>
 </d2:situationRecord><d2:situationRecord id="R2" xsi:type="d2:RoadOrCarriagewayOrLaneManagement">
  <d2:roadOrCarriagewayOrLaneManagementType>roadClosed</d2:roadOrCarriagewayOrLaneManagementType>
  <d2:groupOfLocations><d2:locationForDisplay><d2:latitude>43.1</d2:latitude><d2:longitude>24.1</d2:longitude></d2:locationForDisplay></d2:groupOfLocations>
 </d2:situationRecord></d2:situation></d2:payloadPublication></d2:d2LogicalModel>""")
assert [(d["code"], d["lat"]) for d in dx] == [("roadworks", 42.95), ("road_closed", 43.1)] and "Ботевград" in dx[0]["desc"]
assert parse_datex("not xml") == []
tl = tiles(BBOX["minlon"], BBOX["minlat"], BBOX["maxlon"], BBOX["maxlat"])
assert all(bbox_km2(*t) <= 10000 for t in tl)
assert len(sample_line([(42.0, 23.0), (42.5, 23.0)], cap=5)) == 5
print("parsers ok:", len(tl), "country tiles, max", round(max(bbox_km2(*t) for t in tl)), "km2")


def wait(c, cond, what, timeout=40):
    end = time.time() + timeout
    while time.time() < end:
        s = c.get("/api/state").json()
        if cond(s):
            return s
        time.sleep(0.3)
    raise AssertionError(f"timeout waiting for: {what}")


with TestClient(app) as c:
    s = wait(c, lambda s: len(s["risk"]) == 151 and s["traffic"]["ts"], "first cycle + traffic sweep")
    assert len(s["agents"]) == 11 and all(a["error"] is None for a in s["agents"]), s["agents"]
    tr = s["traffic"]
    assert tr["sim"] and not tr["tomtom"] and all(i["sim"] for i in tr["incidents"])
    assert s["sources"]["traffic_incidents"]["sim"]
    assert c.get("/api/traffic/tile/flow/8/146/94.png").status_code == 404       # no key -> no tiles
    assert c.get("/api/traffic/tile/bad/8/1/1.png").status_code == 400
    print("sim sweep ok:", len(tr["incidents"]), "background incidents")

    # exercise flood at Iskar Dam: the scenario closes and floods roads -> road_closed + traffic_event readings
    c.post("/api/scenario", json={"key": "flood_iskar", "stage": "occurring"})
    s = wait(c, lambda s: any(i.get("scenario") for i in s["traffic"]["incidents"]), "scenario road events")
    codes = {i["code"] for i in s["traffic"]["incidents"] if i.get("scenario")}
    assert codes == {"flooding", "road_closed"}, codes
    s = wait(c, lambda s: any(r["id"].startswith("traffic:") and r["type"] == "road_closed" for r in s["ground"])
             and any(r["type"] == "traffic_event" and r["hazard"] == "flood" for r in s["ground"]), "ground readings")
    print("scenario road events ok:", sorted(codes))

    cid = c.post("/api/crisis", json={"site_id": "s003", "hazard": "flood"}).json()["id"]
    s = wait(c, lambda s: s["plans"], "plan")
    plan = s["plans"][0]
    c.post(f"/api/evac/{plan['id']}/approve")
    s = wait(c, lambda s: (s["plans"][0].get("traffic") or {}).get("checked"), "route traffic")
    p = s["plans"][0]
    ds = [d for t in p["tasks"] for d in t["dests"] if d.get("traffic")]
    assert ds and all(d["traffic"]["sim"] and d["traffic"]["state"] in ("free", "slow", "jam") for d in ds)
    assert all(abs(d["eta_live_min"] - d["km"] / d["traffic"]["speed"] * 60) <= 2 and len(d["traffic"]["samples"]) == 2 for d in ds)
    assert p["traffic"]["checked"] == len(ds)
    print("route flow ok:", p["traffic"])

    # a live-style closure right on one evacuation route -> the controller counts it as blocked; replan avoids it
    c.post(f"/api/evac/{plan['id']}/pause")
    task = next(t for t in p["tasks"] if t["dests"] and t["evacuated"] < t["people"])
    d = task["dests"][0]
    mid = ((task["lat"] + d["lat"]) / 2, (task["lon"] + d["lon"]) / 2)
    ag = M.ctx.agents["traffic"]
    ag.real = parse_incidents({"incidents": [{"geometry": {"type": "Point", "coordinates": [mid[1], mid[0]]},
                                              "properties": {"id": "closure-1", "iconCategory": 8, "magnitudeOfDelay": 4}}]})
    c.portal.call(M.ctx.bus.publish, "scenario.changed", "test", {}, None)
    s = wait(c, lambda s: s["plans"][0]["blocked"] >= 1, "blocked route")
    p = s["plans"][0]
    hit = next(dd for t in p["tasks"] if t["town_id"] == task["town_id"] for dd in t["dests"] if dd["town_id"] == d["town_id"])
    assert any(i["id"] == "tomtom:closure-1" for i in hit["incidents"])
    c.post(f"/api/evac/{plan['id']}/replan")
    s = wait(c, lambda s: s["plans"][0]["blocked"] == 0, "replan around closure")
    t2 = next(t for t in s["plans"][0]["tasks"] if t["town_id"] == task["town_id"])
    assert d["town_id"] not in [x["town_id"] for x in t2["dests"]]
    assert "closure" in s["sitrep"]["en"].lower() or "closed" in s["sitrep"]["en"].lower(), s["sitrep"]["en"]
    print("closure -> blocked -> replan ok")

    # closure gone -> readings removed
    ag.real = []
    c.post("/api/traffic/refresh")
    s = wait(c, lambda s: not any(r["id"].startswith("traffic:tomtom:") for r in s["ground"]), "closure cleared")
    site = c.get("/api/site/s003").json()
    assert "traffic" in site
    c.delete("/api/scenario")
    s = wait(c, lambda s: not any(i.get("scenario") for i in s["traffic"]["incidents"]), "scenario events cleared")
    assert not any(r["id"].startswith("traffic:sim:S") for r in s["ground"])
    print("cleanup ok; usage", s["traffic"]["usage"])

# ---- live mode without a key: reported as off, nothing faked ------------------------------------
os.environ["KRIZA_MODE"] = "live"
os.environ["KRIZA_DB"] = os.path.join(tempfile.mkdtemp(), "t2.db")
ag_cls = M.TrafficMonitor
from app.agents.base import Ctx  # noqa: E402
from app.bus import Bus  # noqa: E402
from app.config import load  # noqa: E402
from app.sources import Sources  # noqa: E402
from app.store import State  # noqa: E402
import asyncio  # noqa: E402

cfg = load()
cfg["nap"]["url"] = ""
st = State(cfg)
ctx = Ctx(cfg, Bus(), st, None, Sources(cfg, st))
from app.agents.ground import GroundSensing  # noqa: E402
ctx.agents = {"ground": GroundSensing(ctx)}
ctx.agents["traffic"] = ag_cls(ctx)
asyncio.run(ctx.agents["traffic"]._fetch_live())
assert st.sources["traffic_incidents"]["off"] and ctx.agents["traffic"].real == []
print("live without key ok:", st.sources["traffic_incidents"]["detail"])
print("ALL OK")
