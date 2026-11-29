"""End-to-end smoke test in sim mode: python tests/smoke.py"""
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
    s = wait(c, lambda s: len(s["risk"]) == 151 and s["sitrep"]["en"], "first cycle")
    assert all(a["error"] is None for a in s["agents"]), s["agents"]
    assert len(s["agents"]) == 11
    assert not s["crises"] and max(r["lvl"] for r in s["risk"].values()) <= 1, "baseline should be calm"
    print("baseline ok:", s["sitrep"]["en"])

    # 1) forecast stage -> early flag, no crisis yet
    c.post("/api/scenario", json={"key": "nuclear_kozloduy", "stage": "forecast"})
    s = wait(c, lambda s: any(a["level"] == 3 for a in s["alerts"]), "forecast red flag")
    assert all(a["horizon"] == "h72" for a in s["alerts"] if a["level"] == 3), "flag must be forecast-based"
    assert not s["crises"], "no crisis before it happens"
    print("early warning ok:", s["alerts"][0]["text"]["en"])

    # 2) occurring -> crisis proposed, operator declares, plan drafted
    c.post("/api/scenario", json={"key": "nuclear_kozloduy", "stage": "occurring"})
    s = wait(c, lambda s: s["crises"], "crisis proposal")
    cid = s["crises"][0]["id"]
    assert s["crises"][0]["status"] == "proposed" and not s["plans"]
    c.post(f"/api/crisis/{cid}/declare")
    s = wait(c, lambda s: s["plans"], "evacuation plan")
    p = s["plans"][0]
    assert p["status"] == "proposed" and p["mode"] == "evacuate" and p["radius_km"] == 30 and p["people"] > 10000
    assert all(d["people"] > 0 for t in p["tasks"] for d in t["dests"])
    print(f"plan ok: {p['people']} people, {len(p['tasks'])} settlements, shortfall {p['shortfall']}, plume to {p['plume_to']}")

    s = wait(c, lambda s: cid in s["casualties"], "casualty estimate")
    ce = s["casualties"][cid]
    assert ce["kind"] == "tech_nuclear" and ce["lead_min"] == 72 * 60, ce["lead_min"]   # scenario began at forecast stage
    assert ce["scenarios"]["no_action"]["present"] == ce["exposed"] == 20600 and ce["scenarios"]["full_plan"]["present"] == p["shortfall"]
    print("casualty (exposure) ok:", {k: v["present"] for k, v in ce["scenarios"].items()})

    # 3) approve, pause/resume, expand, run to completion
    pid = p["id"]
    c.post(f"/api/evac/{pid}/approve")
    s = wait(c, lambda s: s["plans"][0]["evacuated"] > 0, "progress")
    c.post(f"/api/evac/{pid}/pause")
    s = wait(c, lambda s: s["plans"][0]["status"] == "paused", "pause")
    e1 = s["plans"][0]["evacuated"]
    time.sleep(2.5)
    assert c.get("/api/state").json()["plans"][0]["evacuated"] == e1, "paused plan must not progress"
    c.post(f"/api/evac/{pid}/expand", json={"radius_km": 45})
    s = wait(c, lambda s: s["plans"][0]["radius_km"] == 45, "expand")
    assert s["plans"][0]["evacuated"] >= e1 - 1 and s["plans"][0]["people"] > p["people"], "expand keeps progress, adds people"
    c.post(f"/api/evac/{pid}/resume")
    s = wait(c, lambda s: s["plans"][0]["status"] == "completed", "completion", timeout=120)
    assert s["plans"][0]["evacuated"] == s["plans"][0]["people"]
    print("evacuation ok:", s["plans"][0]["log"][-1]["en"])
    assert s["continuity"]["sectors"]["nuclear"]["status"] == "critical" and s["continuity"]["sites"]

    # 4) stand down
    c.post(f"/api/evac/{pid}/return"); c.post(f"/api/crisis/{cid}/close"); c.request("DELETE", "/api/scenario")
    s = wait(c, lambda s: not s["alerts"] and not s["crises"], "stand-down")
    r = c.post("/api/ask", json={"q": "status?", "lang": "en"}).json()
    assert r["text"]
    d = c.get("/api/site/s036").json()
    assert d["history"] and d["sat"]["scenes"]
    print("stand-down ok; LLM used:", r["ai"])
print("ALL OK")
