#!/usr/bin/env bash
set -euo pipefail
cd "${DEPLOY_DIR:-$HOME/money}"

echo '=== TG upbit_news recent titles via monitor ==='
docker exec -e PYTHONPATH=/app binance-pump-monitor python3 <<'PY'
from core.upbit_x import UpbitXListingDetector
det = UpbitXListingDetector({"upbit": {"enabled": True, "require_krw_market": False, "x": {"enabled": True, "seen_path": "/tmp/seen_x_diag2.json", "telegram_fallback": True, "jina_fallback": True}}})
posts = det.fetch_posts()
print('posts', len(posts))
for p in posts[:12]:
    text=(p.get('text') or '').replace('\n',' | ')
    print(p.get('id'), p.get('source'), text[:160])
    print('  listing?', det._is_listing_post(p.get('text') or ''), 'bases', det._extract_bases(p.get('text') or ''))
PY
echo

echo '=== trades for IOTX/JOE ==='
docker exec binance-pump-monitor python3 <<'PY'
import sqlite3
con=sqlite3.connect('/app/data/trades.db')
cur=con.cursor()
tables=[r[0] for r in cur.execute("select name from sqlite_master where type='table'").fetchall()]
print('tables', tables)
for t in tables:
    cols=[r[1] for r in cur.execute('pragma table_info(%s)' % t).fetchall()]
    print('TABLE', t, cols)
    sym=None
    at=None
    for c in cols:
        if c.lower()=='symbol': sym=c
        if c.lower()=='alert_type': at=c
    if sym:
        rows=cur.execute('select * from %s where upper(cast(%s as text)) like ? or upper(cast(%s as text)) like ? order by rowid desc limit 15' % (t, sym, sym), ('%IOTX%','%JOE%')).fetchall()
        print(' symbol hits', len(rows))
        for r in rows[:10]:
            print(' ', dict(zip(cols,r)))
    if at:
        rows=cur.execute('select * from %s where upper(cast(%s as text)) like ? order by rowid desc limit 15' % (t, at), ('%UPBIT%',)).fetchall()
        print(' upbit hits', len(rows))
        for r in rows[:10]:
            print(' ', dict(zip(cols,r)))
con.close()
PY
echo '=== done ==='
