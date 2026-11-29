import copy
import os
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DEFAULTS = {
    "general": {"mode": "live", "cycle_minutes": 30, "cell_deg": 0.25, "auto_declare": False,
                "exercise_speed": 5, "db": "data/kriza.db"},
    "ollama": {"enabled": True, "url": "http://localhost:11434", "model": "llama3.1:8b", "timeout": 180},
    "cdse": {"catalogue": True, "client_id": "", "client_secret": "", "sweep_per_cycle": 2,
             "sweep_sectors": "water,hydro,nuclear,gas_oil,thermal", "wms_instance": "", "wms_layers": "",
             "monthly_requests": 30000, "monthly_pu": 30000, "budget_stop": 0.8},
    "firms": {"map_key": "", "source": "VIIRS_SNPP_NRT"},
    "imagery": {"max_cloud": 40, "prefetch": True},
    "tracking": {"simulate": True, "stale_min": 10, "osmand_speed_unit": "knots", "token": ""},
    "traffic": {"tomtom_key": "", "sweep_minutes": 180, "route_minutes": 15, "flow_points": 12, "flow_cache_min": 10,
                "daily_limit": 2500, "tile_daily_limit": 50000, "budget_stop": 0.9, "event_weight": 0.4, "map_layer": True},
    "nap": {"url": "", "key": "", "key_header": "", "key_param": ""},
    "thresholds": {"yellow": 25, "orange": 50, "red": 75},
    "ground": {"sensor_community": True, "metar": True, "metar_ids": "LBSF,LBWN,LBBG,LBPD,LBGO"},
    "population": {"elderly_share": 0.24},
}


def load() -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    path = Path(os.environ.get("KRIZA_CONFIG", ROOT / "config.toml"))
    if not path.exists() and "KRIZA_CONFIG" not in os.environ:
        path = ROOT / "config.example.toml"      # fresh clone: defaults until you create config.toml
    if path.exists():
        with open(path, "rb") as f:
            for section, values in tomllib.load(f).items():
                cfg.setdefault(section, {}).update(values)
    env = os.environ
    if env.get("KRIZA_MODE"):
        cfg["general"]["mode"] = env["KRIZA_MODE"]
    if env.get("KRIZA_DB"):
        cfg["general"]["db"] = env["KRIZA_DB"]
    if env.get("OLLAMA_URL"):
        cfg["ollama"]["url"] = env["OLLAMA_URL"]
    if env.get("OLLAMA_MODEL"):
        cfg["ollama"]["model"] = env["OLLAMA_MODEL"]
    if env.get("CDSE_CLIENT_ID"):
        cfg["cdse"]["client_id"] = env["CDSE_CLIENT_ID"]
    if env.get("FIRMS_MAP_KEY"):
        cfg["firms"]["map_key"] = env["FIRMS_MAP_KEY"]
    if env.get("TOMTOM_API_KEY"):
        cfg["traffic"]["tomtom_key"] = env["TOMTOM_API_KEY"]
    if env.get("NAP_API_KEY"):
        cfg["nap"]["key"] = env["NAP_API_KEY"]
    if env.get("CDSE_CLIENT_SECRET"):
        cfg["cdse"]["client_secret"] = env["CDSE_CLIENT_SECRET"]
    return cfg
