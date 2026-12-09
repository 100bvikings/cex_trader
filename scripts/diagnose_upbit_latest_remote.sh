#!/usr/bin/env bash
set -euo pipefail
cd "${DEPLOY_DIR:-$HOME/money}"
PY="docker exec -e PYTHONPATH=/app binance-pump-monitor python3"

echo '=== git HEAD / time ==='
git rev-parse --short HEAD
git log -1 --oneline
date -u
echo

echo '=== upbit require_krw_market ==='
$PY - <<'PY'
import yaml
from pathlib import Path
for p in (Path('/app/config.yaml'), Path('config.yaml')):
    if p.exists():
        cfg = yaml.safe_load(p.read_text()); break
else:
    raise SystemExit('no config')
u = cfg.get('upbit') or {}
print('enabled', u.get('enabled'))
print('require_krw_market', u.get('require_krw_market'))
print('open_spot', u.get('open_spot'))
print('open_futures', u.get('open_futures'))
print('x.enabled', (u.get('x') or {}).get('enabled'))
PY
echo

echo '=== recent Upbit listing events (last 6h) ==='
docker logs binance-pump-monitor --since 6h 2>&1 \
  | grep -Ein 'Upbit social|Upbit listing|UPBIT_LISTING|no KRW|Upbit route|Venue BUY|Venue FUT OPEN|FUT OPEN|Paper BUY|上币|Market Support|거래지원|require_krw' \
  | grep -Eiv 'Bitget API /api/v2/mix/position|Incorrect permissions' \
  | tail -n 150 || true
echo

echo '=== CMS 403 / TG poll health (last 30m sample) ==='
docker logs binance-pump-monitor --since 30m 2>&1 \
  | grep -Ein 'Upbit HTTP 403|Upbit listing poll error|Upbit announcement|upbit_news|Upbit curl_cffi' \
  | tail -n 30 || true
echo
echo '=== done ==='
