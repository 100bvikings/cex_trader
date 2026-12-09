#!/usr/bin/env bash
set -euo pipefail
cd "${DEPLOY_DIR:-$HOME/money}"

echo '=== IOTX / Upbit listing specific (12h) ==='
docker logs binance-pump-monitor --since 12h 2>&1 \
  | grep -Ein 'IOTX|Upbit social|UPBIT_LISTING|Upbit route|Upbit listing notice|🇰🇷|no KRW|VERONA|JOEUSDT|Venue BUY JOE' \
  | tail -n 120 || true
echo

echo '=== Paper/FUT opens for IOTX/JOE/VERONA ==='
docker logs binance-pump-monitor --since 12h 2>&1 \
  | grep -Ein 'IOTXUSDT|JOEUSDT|VERONAUSDT' \
  | grep -Ein 'Paper BUY|Venue BUY|FUT OPEN|Venue FUT|UPBIT|route|SELL|CLOSE' \
  | tail -n 80 || true
echo
echo '=== done ==='
