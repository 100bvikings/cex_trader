#!/usr/bin/env bash
set -euo pipefail
cd "${DEPLOY_DIR:-$HOME/money}"

echo '=== Upbit detect/route lines (12h, no HTTP) ==='
docker logs binance-pump-monitor --since 12h 2>&1 \
  | grep -Ein 'Upbit social|UPBIT_LISTING|Upbit route|Upbit listing notice|no KRW|🇰🇷|Paper BUY IOTX|Venue BUY IOTX|Paper BUY JOE|Venue BUY JOE|FUT OPEN.*IOTX|FUT OPEN.*JOE|Upbit→' \
  | grep -Ev 'HTTP Request' \
  | tail -n 100 || true
echo

echo '=== alerts/trades DB UPBIT/IOTX/JOE ==='
docker exec -e PYTHONPATH=/app binance-pump-monitor python3 - <<'PY'
import sqlite3
from pathlib import Path
cands = list(Path('/app/data').glob('*.db')) + list(Path('/app').glob('*.db'))
print('dbs', cands[:8])
for dbp in cands[:4]:
  con = sqlite3.connect(str(dbp)); cur = con.cursor()
  tables = [r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
  for t in tables:
    if t.lower() not in ('trades','trade_records','alerts','signals'): continue
    cols = [r[1] for r in cur.execute(f'PRAGMA table_info({t})').fetchall()]
    where=[]; params=[]
    for c in cols:
      if c.lower() in ('symbol','alert_type','message','reason','side','exchange'):
        where.append(f"CAST({c} AS TEXT) LIKE ? OR CAST({c} AS TEXT) LIKE ? OR CAST({c} AS TEXT) LIKE ? OR CAST({c} AS TEXT) LIKE ?")
        params += ['%IOTX%','%JOE%','%UPBIT%','%VERONA%']
    if not where: continue
    sql=f"SELECT * FROM {t} WHERE {' OR '.join(where)} ORDER BY rowid DESC LIMIT 25"
    try:
      rows=cur.execute(sql, params).fetchall()
    except Exception as e:
      print(t,'fail',e); continue
    print(t,'hits',len(rows),'cols',cols)
    for r in rows[:15]:
      d=dict(zip(cols,r))
      # compact
      keep={k:d.get(k) for k in cols if k.lower() in ('id','symbol','side','alert_type','exchange','price','cost_usdt','signal_time','created_at','message','reason','mode') or k.lower().endswith('_time')}
      print(' ', keep or d)
  con.close()
PY
echo '=== done ==='
