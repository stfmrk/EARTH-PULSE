"""GNSS tracking of evacuation vehicles, energy-site data and Copernicus quota: python tests/test_tracking.py"""
import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["KRIZA_MODE"] = "sim"
os.environ["KRIZA_DB"] = os.path.join(tempfile.mkdtemp(), "t.db")

from fastapi.testclient import TestClient  # noqa: E402

import app.main as M  # noqa: E402
from app.main import app  # noqa: E402
from app.model import crisis_radius  # noqa: E402

sites = {s["id"]: s for s in json.load(open(os.path.join(os.path.dirname(__file__), "..", "data", "sites.json"), encoding="utf-8"))}
assert sites["s036"]["geo"] == "verified" and sites["s036"]["plant"]["capacity_mw"] == 2000
assert sites["s003"]["reservoir_mm3"] == 655.3 and sites["s003"]["geo"] == "approx"          # volume only, not moved
assert crisis_radius("flood", "water", 655.3) == 24.9 and crisis_radius("flood", "water", None) == 20.0
print("energy sites ok: Kozloduy", sites["s036"]["plant"]["source"], "| Iskar reservoir", sites["s003"]["reservoir_mm3"], "Mm3")


def wait(c, cond, what, timeout=40):
    end = time.time() + timeout
    while time.time() < end:
        s = c.get("/api/state").json()
        if cond(s):
            return s
        time.sleep(0.3)
    raise AssertionError(f"timeout waiting for: {what}")


with TestClient(app) as c:
    wait(c, lambda s: len(s["risk"]) == 151, "first cycle")
    cid = c.post("/api/crisis", json={"site_id": "s036", "hazard": "tech"}).json()["id"]
    s = wait(c, lambda s: s["plans"], "plan")
    plan = s["plans"][0]
    c.post(f"/api/evac/{plan['id']}/approve")
    s = wait(c, lambda s: any(v["id"].startswith("SIM-") for v in s["vehicles"]), "simulated buses")
    sims = [v for v in s["vehicles"] if v["sim"]]
    assert all(v["plan_id"] == plan["id"] and v["gnss"] == "GAL+GPS" for v in sims)
    print("simulated buses ok:", len(sims), "on the routes")
    c.post(f"/api/evac/{plan['id']}/pause")                    # freeze the exercise ticker; only real arrivals may count
    s = wait(c, lambda s: s["plans"][0]["status"] == "paused", "pause")
    task = next(t for t in s["plans"][0]["tasks"] if t["dests"] and t["evacuated"] < t["people"] - 60)
    dest, before = task["dests"][0], task["evacuated"]

    # a real bus, reporting like Traccar Client (OsmAnd protocol, speed in knots)
    assert c.get("/api/tracking/osmand", params={"id": "BUS-7", "lat": 1}).status_code == 400
    r = c.get("/api/tracking/osmand", params={"id": "BUS-7", "lat": task["lat"], "lon": task["lon"], "timestamp": int(time.time()),
                                              "speed": 0, "bearing": 90, "accuracy": 5, "batt": 81, "passengers": 48, "name": "Bus 7"})
    assert r.status_code == 200 and r.text == "OK"
    s = wait(c, lambda s: any(v["id"] == "BUS-7" and v["state"] == "loading" for v in s["vehicles"]), "loading")
    v = next(v for v in s["vehicles"] if v["id"] == "BUS-7")
    assert v["plan_id"] == plan["id"] and v["passengers"] == 48 and not v["sim"]
    mid = {"lat": (task["lat"] + dest["lat"]) / 2, "lon": (task["lon"] + dest["lon"]) / 2}
    c.post("/api/tracking", json={"id": "BUS-7", **mid, "speed_kmh": 55})
    s = wait(c, lambda s: next(v for v in s["vehicles"] if v["id"] == "BUS-7")["state"] == "enroute", "en route")
    v = next(v for v in s["vehicles"] if v["id"] == "BUS-7")
    assert v["to"]["en"] == dest["name"]["en"] and v["eta_min"] > 0
    # newer Traccar Client JSON body (speed in m/s)
    c.post("/api/tracking/osmand", json={"device_id": "BUS-7", "location": {"timestamp": "2026-11-28T14:00:00Z",
           "coords": {"latitude": dest["lat"], "longitude": dest["lon"], "speed": 0.5, "heading": 10, "accuracy": 6}, "battery": {"level": 0.8}}})
    s = wait(c, lambda s: next(t for t in s["plans"][0]["tasks"] if t["town_id"] == task["town_id"])["evacuated"] == int(before) + 48, "tracked arrival")
    assert "(GNSS)" in s["plans"][0]["log"][-1]["en"]
    print("tracked trip ok:", s["plans"][0]["log"][-1]["en"])

    # a team stopped inside the danger zone for >10 min raises an alert
    c.post("/api/tracking", json={"id": "TEAM-2", "kind": "team", "lat": plan["lat"] + 0.05, "lon": plan["lon"], "speed_kmh": 0,
                                  "plan_id": plan["id"]})
    wait(c, lambda s: any(v["id"] == "TEAM-2" for v in s["vehicles"]), "team")
    M.ctx.state.vehicles["TEAM-2"]["stopped_since"] = time.time() - 700
    c.post("/api/tracking", json={"id": "TEAM-2", "lat": plan["lat"] + 0.05, "lon": plan["lon"], "speed_kmh": 0})
    s = wait(c, lambda s: "stuck" in next(v for v in s["vehicles"] if v["id"] == "TEAM-2")["alerts"], "stuck alert")
    assert "danger zone" in s["plans"][0]["log"][-1]["en"]
    print("danger-zone alert ok")

    # operator edits, silent vehicles, token, delete
    c.post("/api/tracking/BUS-7", json={"name": "Bus 7 (Vratsa)", "passengers": 30})
    wait(c, lambda s: next(v for v in s["vehicles"] if v["id"] == "BUS-7")["name"] == "Bus 7 (Vratsa)", "rename")
    M.ctx.state.vehicles["BUS-7"]["ts"] = time.time() - 3600
    wait(c, lambda s: next(v for v in s["vehicles"] if v["id"] == "BUS-7").get("silent"), "silent")
    M.ctx.cfg["tracking"]["token"] = "s3cret"
    assert c.post("/api/tracking", json={"id": "X", "lat": 42, "lon": 23}).status_code == 401
    assert c.post("/api/tracking?token=s3cret", json={"id": "X", "lat": 42, "lon": 23}).status_code == 200
    assert c.get("/api/tracking/osmand/wrong", params={"id": "Y", "lat": 42, "lon": 23}).status_code == 401
    assert c.get("/api/tracking/osmand/s3cret", params={"id": "Y", "lat": 42, "lon": 23}).text == "OK"
    M.ctx.cfg["tracking"]["token"] = ""
    assert c.delete("/api/tracking/X").json()["ok"]

    # Copernicus quota accounting and the budget guard
    src = M.ctx.sources
    src.sim = False
    M.ctx.state.usage.clear()

    class R:
        headers = {"x-processunits": "1.5"}
    for _ in range(3):
        src.count("images", R(), 1.0)
    u = M.ctx.state.usage
    assert u["requests"] == 3 and u["pu"] == 4.5 and u["measured"]
    M.ctx.cfg["cdse"]["monthly_requests"] = 3.6   # 3 of 3.6 = 83 %
    assert not src.budget_ok() and src.budget_ok(operator=True)        # routine work paused at 80%, operator still allowed
    src.count("images", None, 0.2)
    assert not src.budget_ok(operator=True)
    src.sim = True
    st = c.get("/api/state").json()["usage"]
    assert st["limits"]["monthly_pu"] == 30000
    print("quota ok:", {k: u[k] for k in ("month", "requests", "pu", "paused")})
print("ALL OK")
