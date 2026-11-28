#!/usr/bin/env bash
# Usage: ./run.sh            live Copernicus feeds
#        KRIZA_MODE=sim ./run.sh   offline, synthetic feeds
#        HOST=0.0.0.0 ./run.sh     reachable from phones on the network (set tracking.token first)
set -euo pipefail
cd "$(dirname "$0")"
[ -f config.toml ] || cp config.example.toml config.toml   # your local settings and keys; never committed
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q -r requirements.txt
exec .venv/bin/uvicorn app.main:app --host "${HOST:-127.0.0.1}" --port "${PORT:-8080}"
