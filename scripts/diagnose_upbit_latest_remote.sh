#!/usr/bin/env bash
set -euo pipefail
cd "${DEPLOY_DIR:-$HOME/money}"
# probe script is shipped via stdin base64 env from workflow; fallback copy from repo if present
if [[ -f scripts/diag_upbit_probe.py ]]; then
  docker cp scripts/diag_upbit_probe.py binance-pump-monitor:/tmp/diag_upbit_probe.py
else
  echo 'missing scripts/diag_upbit_probe.py'
  exit 1
fi
echo '=== probe ==='
docker exec -e PYTHONPATH=/app binance-pump-monitor python3 /tmp/diag_upbit_probe.py
echo '=== done ==='
