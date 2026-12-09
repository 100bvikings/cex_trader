#!/usr/bin/env bash
set -euo pipefail
cd "${DEPLOY_DIR:-$HOME/money}"
# PROBE_B64 injected by workflow
: "${PROBE_B64:?missing PROBE_B64}"
echo "$PROBE_B64" | base64 -d > /tmp/diag_upbit_probe.py
docker cp /tmp/diag_upbit_probe.py binance-pump-monitor:/tmp/diag_upbit_probe.py
echo '=== probe ==='
docker exec -e PYTHONPATH=/app binance-pump-monitor python3 /tmp/diag_upbit_probe.py
echo '=== done ==='
