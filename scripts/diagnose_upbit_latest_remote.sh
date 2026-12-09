#!/usr/bin/env bash
set -euo pipefail
cd "${DEPLOY_DIR:-$HOME/money}"

echo '=== seen_upbit_x_posts.json ==='
docker exec binance-pump-monitor cat /app/data/seen_upbit_x_posts.json
echo
echo '=== seen_upbit_announcements.json ==='
docker exec binance-pump-monitor cat /app/data/seen_upbit_announcements.json
echo

echo '=== trades.db IOTX/JOE/UPBIT ==='
docker exec binance-pump-monitor python3 -c '
import sqlite3
con=sqlite3.connect("/app/data/trades.db")
cur=con.cursor()
tables=[r[0] for r in cur.execute("select name from sqlite_master where type=\"table\"").fetchall()]
print("tables", tables)
for t in tables:
  cols=[r[1] for r in cur.execute(f"pragma table_info({t})").fetchall()]
  print(t, cols)
  colset={c.lower():c for c in cols}
  clauses=[]; params=[]
  for key in ("symbol","alert_type","message","reason","side","exchange"):
    if key in colset:
      c=colset[key]
      clauses.append(f"upper(cast({c} as text)) like ? or upper(cast({c} as text)) like ? or upper(cast({c} as text)) like ?")
      params += ["%IOTX%","%JOE%","%UPBIT%"]
  if not clauses: continue
  sql=f"select * from {t} where {' or '.join(clauses)} order by rowid desc limit 20"
  rows=cur.execute(sql, params).fetchall()
  print(t, "hits", len(rows))
  for r in rows[:12]:
    print(dict(zip(cols,r)))
'
echo '=== done ==='
