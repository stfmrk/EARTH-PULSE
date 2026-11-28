"""Offline check of the live-feed parsers against documented response shapes: python tests/test_parsers.py"""
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["KRIZA_DB"] = os.path.join(tempfile.mkdtemp(), "t.db")
from app.config import load  # noqa: E402
from app.model import base_score, site_hazards  # noqa: E402
from app.sources import Sources  # noqa: E402
from app.store import State  # noqa: E402

cfg = load()
st = State(cfg)
src = Sources(cfg, st)
now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
times = [(now + timedelta(hours=h)).strftime("%Y-%m-%dT%H:00") for h in range(-168, 96)]
n = len(times)
wx = {"hourly": {"time": times, "temperature_2m": [36.0] * n, "relative_humidity_2m": [18] * n, "apparent_temperature": [38.0] * n,
                 "precipitation": [0.0] * n, "snowfall": [0.0] * n, "wind_speed_10m": [35.0] * n, "wind_gusts_10m": [70.0] * n,
                 "wind_direction_10m": [270] * n}}
w = src._weather_features(wx)
assert w["dry_days"] == 7 and w["wind_dir"] == 270 and w["h24"]["tmax"] == 36.0
air = src._air_features({"hourly": {"time": times, "european_aqi": [None] + [95] * (n - 1), "pm2_5": [40] * n, "pm10": [60] * n,
                                    "nitrogen_dioxide": [30] * n, "sulphur_dioxide": [5] * n, "ozone": [80] * n}})
assert air["now"]["eaqi"] == 95
days = [(now + timedelta(days=d)).strftime("%Y-%m-%d") for d in range(-92, 7)]
riv = src._river_features({"daily": {"time": days, "river_discharge": [20.0] * 92 + [25, 60, 120, 140, 90, 50, 30]}})
assert riv["q_p95"] == 20.0 and riv["q72"] == 140.0, riv
site = st.sites["s003"]  # Iskar Dam
quake = {"mag": 6.0, "lat": site["lat"] + 0.1, "lon": site["lon"], "depth": 10, "time": now.timestamp() - 3600}
h, missing = site_hazards(site, {"weather": w, "air": air}, riv, [quake], None)
assert not missing
assert h["fire"]["now"] > 0.6 and h["air"]["now"] > 0.6 and h["seismic"]["now"] > 0.5, h
assert h["flood"]["now"] < 0.2 and h["flood"]["h72"] == 1.0, h["flood"]   # forecast peak 7x the p95 -> early flag
assert base_score("water", h, "h72")[0] > 75
h2, missing2 = site_hazards(site, None, None, [], None)
assert set(missing2) == {"weather", "discharge", "air"}
print("parsers ok:", {k: [round(v[z], 2) for z in ("now", "h24", "h72")] for k, v in h.items() if not k.startswith("_")})
