"""Shared situational state plus SQLite persistence."""
import json
import sqlite3
import time
from pathlib import Path

from .config import ROOT

PERSISTED = ("alerts", "crises", "plans", "scenarios", "counters", "ground", "vehicles", "usage", "tusage")


class State:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.sites = {s["id"]: s for s in json.loads((ROOT / "data/sites.json").read_text(encoding="utf-8"))}
        self.towns = {t["id"]: t for t in json.loads((ROOT / "data/settlements.json").read_text(encoding="utf-8"))}
        self.obs: dict = {"cells": {}, "rivers": {}, "quakes": [], "hotspots": [], "ts": 0}
        self.sat: dict = {}          # site_id -> satellite products / statistics
        self.sat_detections: list = []   # satellite signals above threshold, strongest first
        self.hazards: dict = {}      # site_id -> {hazard: {now,h24,h72}}
        self.risk: dict = {}         # site_id -> risk record
        self.alerts: dict = {}       # site_id -> alert
        self.crises: dict = {}
        self.plans: dict = {}
        self.continuity: dict = {"sites": [], "sectors": {}, "ts": 0}
        self.scenarios: dict = {}
        self.ground: dict = {}       # reading id -> ground (in-situ) reading
        self.casualties: dict = {}   # crisis id -> casualty estimate
        self.vehicles: dict = {}     # vehicle id -> live GNSS position and trip state
        self.usage: dict = {}        # Copernicus Sentinel Hub requests / processing units this month
        self.traffic: dict = {"incidents": [], "ts": 0, "routes_ts": 0}   # road incidents (live + exercise)
        self.tusage: dict = {}       # TomTom requests today (free tier is per day)
        self.sources: dict = {}
        self.sitrep: dict = {"bg": "", "en": "", "ts": 0, "ai": {}}
        self.counters: dict = {"alert": 0, "crisis": 0, "plan": 0, "scenario": 0}
        self.cycle = {"n": 0, "started": 0, "finished": 0, "running": False}
        path = Path(cfg["general"]["db"])
        if not path.is_absolute():
            path = ROOT / path
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("create table if not exists kv(k text primary key, v text)")
        self.db.execute("create table if not exists risk_history(ts real, site text, now real, fc real)")
        self.db.execute("create index if not exists ix_hist on risk_history(site, ts)")
        self.db.commit()
        for k in PERSISTED:
            row = self.db.execute("select v from kv where k=?", (k,)).fetchone()
            if row:
                getattr(self, k).update(json.loads(row[0]))

    def next_id(self, kind: str) -> str:
        self.counters[kind] = self.counters.get(kind, 0) + 1
        return f"{kind[0].upper()}{self.counters[kind]:04d}"

    def save(self):
        for k in PERSISTED:
            self.db.execute("insert or replace into kv(k,v) values(?,?)",
                            (k, json.dumps(getattr(self, k), ensure_ascii=False)))
        self.db.commit()

    def add_history(self):
        ts = time.time()
        self.db.executemany("insert into risk_history values(?,?,?,?)",
                            [(ts, sid, r["now"], r["fc"]) for sid, r in self.risk.items()])
        self.db.execute("delete from risk_history where ts < ?", (ts - 30 * 86400,))
        self.db.commit()

    def history(self, site_id: str, limit: int = 200):
        rows = self.db.execute("select ts, now, fc from risk_history where site=? order by ts desc limit ?",
                               (site_id, limit)).fetchall()
        return [{"ts": r[0], "now": r[1], "fc": r[2]} for r in reversed(rows)]

    def exercise(self) -> bool:
        return bool(self.scenarios) or self.cfg["general"]["mode"] == "sim"
