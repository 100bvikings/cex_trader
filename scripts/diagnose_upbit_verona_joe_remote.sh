#!/usr/bin/env bash
set -euo pipefail
cd "${DEPLOY_DIR:-$HOME/money}"

echo '=== git HEAD ==='
git rev-parse --short HEAD
git log -1 --oneline
echo

echo '=== upbit config snippet ==='
docker exec -e PYTHONPATH=/app binance-pump-monitor python3 - <<'PY'
import yaml
from pathlib import Path
for p in (Path('/app/config.yaml'), Path('config.yaml')):
    if p.exists():
        cfg = yaml.safe_load(p.read_text())
        break
else:
    raise SystemExit('no config.yaml')
u = cfg.get('upbit') or {}
print('enabled', u.get('enabled'))
print('require_krw_market', u.get('require_krw_market'))
print('open_spot', u.get('open_spot'))
print('open_futures', u.get('open_futures'))
print('telegram_alert', u.get('telegram_alert'))
x = u.get('x') or {}
print('x.enabled', x.get('enabled'))
print('x.poll', x.get('poll_interval_seconds'))
PY
echo

echo '=== title filter test for VERONA/JOE notice ==='
docker exec -e PYTHONPATH=/app binance-pump-monitor python3 - <<'PY'
from core.upbit_listing import UpbitListingDetector
det = UpbitListingDetector({'upbit': {'enabled': True, 'require_krw_market': True, 'seen_path': '/tmp/seen_diag.json'}})
titles = [
  'Market Support for Verona(VERONA), Joe(JOE) (BTC, USDT Market)',
  'Market Support for Verona(VERONA), Joe(JOE) (KRW, USDT Market)',
  '[거래] 베로나(VERONA), 조(JOE) (BTC, USDT 시장)에 대한 시장 지원',
]
for t in titles:
  ok = det._is_listing_title(t)
  bases = det.extract_bases(t)
  print('TITLE_OK' if ok else 'TITLE_SKIP', bases, t[:90])
PY
echo

echo '=== seen files (tail) ==='
docker exec -e PYTHONPATH=/app binance-pump-monitor python3 - <<'PY'
import json
from pathlib import Path
for p in [Path('/app/data/seen_upbit_announcements.json'), Path('/app/data/seen_upbit_x_posts.json')]:
  print(p, 'exists', p.exists())
  if not p.exists():
    continue
  try:
    data = json.loads(p.read_text())
  except Exception as e:
    print('read fail', e)
    continue
  print('count', len(data) if isinstance(data, list) else type(data))
  if isinstance(data, list):
    for x in data[-20:]:
      print(' ', x)
PY
echo

echo '=== VERONA/JOE/UPBIT_LISTING hits since 2026-12-09T00:00:00Z ==='
docker logs binance-pump-monitor --since 2026-12-09T00:00:00Z 2>&1 \
  | grep -Ein 'VERONA|JOE|UPBIT_LISTING|no KRW|Market Support|上币公告|Upbit social|Upbit listing notice|Upbit route' \
  | tail -n 120 || true
echo

echo '=== Upbit CMS/TG status samples since 00:00Z ==='
docker logs binance-pump-monitor --since 2026-12-09T00:00:00Z 2>&1 \
  | grep -Ein 'Upbit HTTP 403|Upbit listing poll error|Upbit announcement|Upbit curl_cffi|upbit_news|Upbit social|bootstrapped' \
  | tail -n 40 || true
echo

echo '=== any open attempts VERONA/JOE ==='
docker logs binance-pump-monitor --since 2026-12-09T00:00:00Z 2>&1 \
  | grep -Ein 'VERONAUSDT|JOEUSDT|Venue BUY VERONA|Venue BUY JOE|FUT OPEN.*VERONA|FUT OPEN.*JOE|Paper BUY.*VERONA|Paper BUY.*JOE' \
  | tail -n 40 || true
echo

echo '=== DB trades/alerts VERONA|JOE|UPBIT ==='
docker exec -e PYTHONPATH=/app binance-pump-monitor python3 - <<'PY'
import sqlite3
from pathlib import Path
candidates = list(Path('/app/data').glob('*.db')) + list(Path('/app').glob('*.db'))
print('dbs', [str(p) for p in candidates[:10]])
for dbp in candidates[:5]:
  try:
    con = sqlite3.connect(str(dbp))
    cur = con.cursor()
    tables = [r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
    print('DB', dbp, 'tables', tables[:30])
    for t in tables:
      tl = t.lower()
      if tl not in ('trades', 'trade_records', 'alerts', 'signals'):
        continue
      cols = [r[1] for r in cur.execute(f'PRAGMA table_info({t})').fetchall()]
      print(t, 'cols', cols)
      where = []
      params = []
      for c in cols:
        cl = c.lower()
        if cl in ('symbol', 'alert_type', 'message', 'reason', 'side'):
          where.append(f"CAST({c} AS TEXT) LIKE ? OR CAST({c} AS TEXT) LIKE ? OR CAST({c} AS TEXT) LIKE ?")
          params.extend(['%VERONA%', '%JOE%', '%UPBIT%'])
      if not where:
        continue
      sql = f"SELECT * FROM {t} WHERE {' OR '.join(where)} ORDER BY rowid DESC LIMIT 30"
      try:
        rows = cur.execute(sql, params).fetchall()
      except Exception as e:
        print(t, 'query fail', e)
        continue
      print(t, 'hits', len(rows))
      for r in rows[:15]:
        print(' ', dict(zip(cols, r)))
    con.close()
  except Exception as e:
    print('db fail', dbp, e)
PY
echo
echo '=== done ==='
