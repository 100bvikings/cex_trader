#!/usr/bin/env bash
set -euo pipefail
cd "${DEPLOY_DIR:-$HOME/money}"

echo '=== Paper/Venue/FUT IOTX last 3h ==='
docker logs binance-pump-monitor --since 3h 2>&1 \
  | grep -Ein 'IOTX' \
  | grep -Ein 'Paper BUY|Paper FUT|Venue BUY|Venue FUT|FUT OPEN|UPBIT|Upbit|alert_type|FORCE|route|SELL' \
  | tail -n 80 || true
echo

echo '=== any Upbit social emit today ==='
docker logs binance-pump-monitor --since 24h 2>&1 \
  | grep -Ein 'Upbit social|UPBIT_LISTING|Upbit route|no KRW|Upbit listing notice' \
  | tail -n 50 || true
echo

echo '=== find sqlite files and query ==='
docker exec binance-pump-monitor sh -c 'find /app -name "*.db" 2>/dev/null | head -20; ls -la /app/data 2>/dev/null | head -40'
docker exec -e PYTHONPATH=/app binance-pump-monitor python3 - <<'PY'
import os, sqlite3
from pathlib import Path
# common paths
paths=[]
for root in ('/app','/app/data','/var'):
  p=Path(root)
  if p.exists():
    paths += list(p.rglob('*.db'))[:20]
print('found', paths)
for dbp in paths[:6]:
  try:
    con=sqlite3.connect(f'file:{dbp}?mode=ro', uri=True)
    cur=con.cursor()
    tables=[r[0] for r in cur.execute("select name from sqlite_master where type='table'").fetchall()]
    print('DB', dbp, tables)
    for t in tables:
      if 'trade' in t.lower() or 'alert' in t.lower():
        cols=[r[1] for r in cur.execute(f'pragma table_info({t})').fetchall()]
        print(' ',t,cols)
        q=None
        if 'symbol' in [c.lower() for c in cols]:
          sym=next(c for c in cols if c.lower()=='symbol')
          rows=cur.execute(f"select * from {t} where upper(cast({sym} as text)) like '%IOTX%' or upper(cast({sym} as text)) like '%JOE%' order by rowid desc limit 10").fetchall()
          print('  symbol hits', len(rows))
          for r in rows[:5]:
            print('   ', dict(zip(cols,r)))
        if 'alert_type' in [c.lower() for c in cols]:
          at=next(c for c in cols if c.lower()=='alert_type')
          rows=cur.execute(f"select * from {t} where upper(cast({at} as text)) like '%UPBIT%' order by rowid desc limit 10").fetchall()
          print('  upbit hits', len(rows))
          for r in rows[:5]:
            print('   ', dict(zip(cols,r)))
    con.close()
  except Exception as e:
    print('fail', dbp, e)
PY
echo '=== done ==='
