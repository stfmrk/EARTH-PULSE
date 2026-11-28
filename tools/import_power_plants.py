"""Correct KRIZA energy-site coordinates and attach capacity / reservoir data from open power plant databases.

Sources (first match wins, in this order):
  --jrc-ppdb   JRC Open Power Plants Database (JRC-PPDB-OPEN), units CSV from https://zenodo.org/records/3574566
  --jrc-hydro  JRC hydro power plant database, https://github.com/energy-modelling-toolkit/hydro-power-database
  --wri        WRI Global Power Plant Database, https://github.com/wri/global-power-plant-database

Matching is a curated table (Bulgarian, English and database spellings differ too much for fuzzy matching).
A site is moved only when the plant really is that site; for dams the power station must sit at the dam (<= 3 km).
Cascades are placed at their first-listed (representative) station and list all members. Run:

    python tools/import_power_plants.py --jrc-hydro data/sources/jrc_hydro_BG.csv --wri data/sources/wri_gppd_BG.csv
    python tools/import_power_plants.py ... --dry-run      # show the changes only
"""
import argparse
import csv
import io
import json
import math
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITES = ROOT / "data" / "sites.json"

# site id -> how to find it. "plant": move + capacity. "cascade": move to first member + sum. "dam": volume, move only if <= 3 km.
MATCH = {
    "s036": {"kind": "plant", "names": [r"^kozloduy"], "fuel": "Nuclear"},
    "s047": {"kind": "plant", "names": [r"maritsa\W*i[tz]+ok\W*2", r"maritsa east 2"]},
    "s048": {"kind": "plant", "names": [r"maritsa\W*i[tz]+ok\W*3", r"maritsa east 3", r"contourglobal"]},
    "s049": {"kind": "plant", "names": [r"aes\W*galabovo", r"maritsa east 1"]},
    "s050": {"kind": "plant", "names": [r"^brikel"]},
    "s052": {"kind": "plant", "names": [r"bobov\W*dol"]},
    "s055": {"kind": "cascade", "names": [r"chaira", r"belmeken", r"sestrimo", r"momina\W*klis"]},
    "s056": {"kind": "cascade", "names": [r"orphey|orfeus|orfei", r"teshel", r"devin", r"tsankov", r"krichim|vacha"]},
    "s057": {"kind": "cascade", "names": [r"peshtera", r"aleko", r"\bbatak\b"]},
    "s058": {"kind": "cascade", "names": [r"studen\W*kladenets", r"kardzhali|kardjali", r"ivailovgrad|ivaylovgrad"]},
    "s004": {"kind": "dam", "names": [r"kardzhali|kardjali"]},
    "s006": {"kind": "dam", "names": [r"ivailovgrad|ivaylovgrad"]},
    "s019": {"kind": "dam", "names": [r"beli\W*iskar"]},
    "s003": {"kind": "dam", "names": [r"pasarel"], "via": True},     # Pasarel HPP draws on the Iskar reservoir
}
NAME_COLS = ("name_p", "name_g", "name", "plant_name", "unit_name")
LAT_COLS, LON_COLS = ("lat", "latitude"), ("lon", "longitude", "lng")
CAP_COLS = ("installed_capacity_MW", "capacity_p", "capacity_g", "capacity_mw", "capacity")
BG = {"BG", "BGR", "Bulgaria"}


def dist_km(a, b, c, d):
    p1, p2 = math.radians(a), math.radians(c)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(d - b) / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


def pick(row, cols):
    for c in cols:
        if row.get(c) not in (None, ""):
            return row[c]
    return None


def load(path: str, label: str) -> list:
    p = Path(path)
    if p.suffix == ".zip":
        z = zipfile.ZipFile(p)
        name = next((n for n in z.namelist() if n.lower().endswith(".csv") and "unit" in n.lower()), None) or \
            next(n for n in z.namelist() if n.lower().endswith(".csv"))
        text = z.read(name).decode("utf-8-sig")
    else:
        text = p.read_text(encoding="utf-8-sig")
    out = []
    for r in csv.DictReader(io.StringIO(text)):
        country = r.get("country") or r.get("country_code") or r.get("country_g") or r.get("country_p") or ""
        if country and country not in BG:
            continue
        name, lat, lon = pick(r, NAME_COLS), pick(r, LAT_COLS), pick(r, LON_COLS)
        if not name or lat is None or lon is None:
            continue
        try:
            out.append({"name": name, "lat": float(lat), "lon": float(lon), "mw": float(pick(r, CAP_COLS) or 0), "src": label,
                        "id": r.get("id") or r.get("gppd_idnr") or r.get("eic_p") or "", "fuel": r.get("primary_fuel") or r.get("type_g") or r.get("type") or "",
                        "volume": float(r["volume_Mm3"]) if r.get("volume_Mm3") not in (None, "") else None})
        except ValueError:
            continue
    return out


def find(db, patterns, fuel=None):
    hits = []
    for pat in patterns:
        rx = re.compile(pat, re.I)
        h = [e for e in db if rx.search(e["name"]) and (not fuel or e["fuel"].lower() == fuel.lower())]
        if h:
            hits.append(max(h, key=lambda e: e["mw"]))
    return hits


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--jrc-ppdb")
    ap.add_argument("--jrc-hydro")
    ap.add_argument("--wri")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    dbs = [(lbl, load(p, lbl)) for lbl, p in (("JRC-PPDB-OPEN", a.jrc_ppdb), ("JRC hydro DB", a.jrc_hydro), ("WRI GPPD", a.wri)) if p]
    if not dbs:
        sys.exit("give at least one of --jrc-ppdb, --jrc-hydro, --wri")
    sites = json.loads(SITES.read_text(encoding="utf-8"))
    byid = {s["id"]: s for s in sites}
    print(f"{'site':5} {'name':38} {'moved':>7}  source")
    for sid, m in MATCH.items():
        s = byid[sid]
        hits, label = [], None
        for lbl, db in dbs:
            hits = find(db, m["names"], m.get("fuel"))
            if hits:
                label = lbl
                break
        if not hits:
            print(f"{sid:5} {s['name']['en'][:38]:38} {'-':>7}  no match")
            continue
        top = hits[0]                     # the first pattern names the representative station
        d = dist_km(s["lat"], s["lon"], top["lat"], top["lon"])
        info = {"source": label, "record": top["id"], "name": top["name"]}
        if m["kind"] in ("plant", "cascade"):
            info["capacity_mw"] = round(sum(e["mw"] for e in hits) if m["kind"] == "cascade" else top["mw"])
            if m["kind"] == "cascade":
                info["members"] = [e["name"] for e in hits]
            move = d <= 40
        else:
            if top.get("volume"):
                s["reservoir_mm3"] = round(top["volume"], 1)
                info["volume_via"] = top["name"] if m.get("via") else None
            move = d <= 3 and not m.get("via")
        if move:
            s["lat"], s["lon"] = round(top["lat"], 5), round(top["lon"], 5)
            s["geo"] = "verified"
        s["plant"] = info
        note = (f"{d:5.1f}km" if move else "  kept ") + f"  {label}: {top['name'][:40]}" + (f" · {s.get('reservoir_mm3')} Mm³" if m["kind"] == "dam" and s.get("reservoir_mm3") else "") + \
            (f" · {info['capacity_mw']} MW" if "capacity_mw" in info else "")
        print(f"{sid:5} {s['name']['en'][:38]:38} {note}")
    if a.dry_run:
        print("dry run: nothing written")
        return
    SITES.write_text(json.dumps(sites, ensure_ascii=False, indent=0), encoding="utf-8")
    print(f"written {SITES}")


if __name__ == "__main__":
    main()
