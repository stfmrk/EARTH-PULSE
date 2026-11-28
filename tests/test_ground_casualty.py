"""Ground data + casualty estimation in sim mode: python tests/test_ground_casualty.py"""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["KRIZA_MODE"] = "sim"
os.environ["KRIZA_DB"] = os.path.join(tempfile.mkdtemp(), "t.db")

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


def wait(c, cond, what, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        s = c.get("/api/state").json()
        if cond(s):
            return s
        time.sleep(0.3)
    raise AssertionError(f"timeout waiting for: {what}")


with TestClient(app) as c:
    s = wait(c, lambda s: len(s["risk"]) == 151 and s["sitrep"]["en"] and s["ground"], "first cycle with ground feed")
    assert all(a["error"] is None for a in s["agents"]), [a for a in s["agents"] if a["error"]]
    assert s["sources"]["ground_air"]["ok"] and s["sources"]["ground_metar"]["ok"] and not s["alerts"]

    # ground reading raises a flag with no satellite/model signal: radiation monitor at Kozloduy NPP (s036)
    assert c.post("/api/ground", json={"type": "nope", "lat": 1, "lon": 1, "value": 1}).status_code == 400
    c.post("/api/ground", json={"type": "radiation", "site_id": "s036", "value": 4.0, "source": "AYAR", "station": "KZ-1"})
    s = wait(c, lambda s: any(a["site_id"] == "s036" and a["level"] >= 2 and a["horizon"] == "now" for a in s["alerts"]), "flag from ground reading")
    d = c.get("/api/site/s036").json()
    assert d["risk"]["ground"] and d["ground"][0]["type"] == "radiation" and d["hazards"]["tech"]["now"] > 0.7
    print("ground -> flag ok:", next(a["text"]["en"] for a in s["alerts"] if a["site_id"] == "s036"))
    c.delete("/api/ground", params={"id": "AYAR:KZ-1:radiation"})
    wait(c, lambda s: not any(a["site_id"] == "s036" for a in s["alerts"]), "flag cleared after reading removed")

    # citizen report counts half; landslide sensor drives the new hazard
    c.post("/api/ground", json=[{"type": "citizen_report", "site_id": "s122", "value": 1, "hazard": "fire"},
                                {"type": "ground_motion", "site_id": "s055", "value": 60, "source": "lorawan", "station": "slope-7"}])
    wait(c, lambda s: len(s["ground"]) >= 10, "batch stored")
    time.sleep(1)
    assert abs(c.get("/api/site/s122").json()["hazards"]["fire"]["now"] - 0.5) < 0.01
    assert c.get("/api/site/s055").json()["hazards"]["landslide"]["now"] == 1.0

    # dam-break crisis at Iskar Dam (s003): casualty scenarios, road closure, re-plan, reported shelter capacity
    cid = c.post("/api/crisis", json={"site_id": "s003", "hazard": "flood"}).json()["id"]
    s = wait(c, lambda s: s["plans"] and cid in s["casualties"], "plan + casualty estimate")
    p, ce = s["plans"][0], s["casualties"][cid]
    f = {k: v["fatal"]["mid"] for k, v in ce["scenarios"].items()}
    assert ce["kind"] == "flood_dam" and ce["method"]["basis"] == "published"
    assert f["no_action"] == f["current"] > 100 and f["full_plan"] < f["no_action"], f      # manual crisis: no lead time yet
    assert all(t["priority"] == int(t["people"] * 0.24) for t in p["tasks"])
    t0 = p["tasks"][0]
    d0 = t0["dests"][0]
    mid = {"lat": (t0["lat"] + d0["lat"]) / 2, "lon": (t0["lon"] + d0["lon"]) / 2}
    c.post("/api/ground", json=dict(mid, type="road_closed", value=1, source="API", station="r1"))
    s = wait(c, lambda s: s["plans"][0]["blocked"] > 0, "blocked route detected")
    c.post(f"/api/evac/{p['id']}/replan")
    s = wait(c, lambda s: s["plans"][0]["blocked"] == 0 and "ground data" in s["plans"][0]["log"][-1]["en"], "re-plan avoids closure")
    assert d0["town_id"] not in [d["town_id"] for d in s["plans"][0]["tasks"][0]["dests"]]
    print(f"road closure ok: {t0['name']['en']} rerouted away from {d0['name']['en']}")
    c.post(f"/api/evac/{p['id']}/approve")
    s = wait(c, lambda s: s["casualties"][cid]["scenarios"]["current"]["fatal"]["mid"] < f["no_action"] * 0.8, "current estimate falls as people leave", 60)
    print("casualty ok:", f, "-> current", s["casualties"][cid]["scenarios"]["current"]["fatal"]["mid"], "| saved_full", ce["saved_full"])
    assert "Casualty estimate" in s["sitrep"]["en"]

    # what-if: warning time matters for a dam break; earthquake is not mitigable by evacuation
    a = c.post("/api/casualty/whatif", json={"site_id": "s003", "hazard": "flood", "lead_h": 0}).json()
    b = c.post("/api/casualty/whatif", json={"site_id": "s003", "hazard": "flood", "lead_h": 24}).json()
    assert b["scenarios"]["current"]["fatal"]["mid"] < a["scenarios"]["current"]["fatal"]["mid"] / 3
    q = c.post("/api/casualty/whatif", json={"site_id": "s151", "hazard": "seismic", "intensity": 0.9}).json()
    assert q["supported"] and not q["mitigable"] and q["scenarios"]["no_action"]["fatal"]["mid"] > 100
    assert c.post("/api/casualty/whatif", json={"site_id": "s003", "hazard": "snow"}).json() == {"supported": False}
    print("what-if ok: dam no warning", a["scenarios"]["current"]["fatal"]["mid"], "vs 24 h warning", b["scenarios"]["current"]["fatal"]["mid"],
          "| Sofia quake", q["scenarios"]["no_action"]["fatal"])
print("ALL OK")
