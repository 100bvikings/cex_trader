from __future__ import annotations

import sqlite3
from pathlib import Path

from core.upbit_x import UpbitXListingDetector

print("=== TG posts ===")
det = UpbitXListingDetector(
    {
        "upbit": {
            "enabled": True,
            "require_krw_market": False,
            "x": {
                "enabled": True,
                "seen_path": "/tmp/seen_x_diag3.json",
                "telegram_fallback": True,
                "jina_fallback": True,
            },
        }
    }
)
try:
    posts = det.fetch_posts()
except Exception as e:
    print("fetch_posts failed", type(e).__name__, e)
    posts = []
print("posts", len(posts))
for p in posts[:15]:
    text = (p.get("text") or "").replace("\n", " | ")
    print(p.get("id"), p.get("source"), text[:180])
    print(
        "  listing?",
        det._is_listing_post(p.get("text") or ""),
        "bases",
        det._extract_bases(p.get("text") or ""),
    )

print("=== trades.db ===")
db = Path("/app/data/trades.db")
print("exists", db.exists(), "size", db.stat().st_size if db.exists() else 0)
con = sqlite3.connect(str(db))
cur = con.cursor()
tables = [r[0] for r in cur.execute("select name from sqlite_master where type='table'").fetchall()]
print("tables", tables)
for t in tables:
    cols = [r[1] for r in cur.execute(f"pragma table_info({t})").fetchall()]
    print("TABLE", t, cols)
    sym = next((c for c in cols if c.lower() == "symbol"), None)
    at = next((c for c in cols if c.lower() == "alert_type"), None)
    if sym:
        rows = cur.execute(
            f"select * from {t} where upper(cast({sym} as text)) like '%IOTX%' or upper(cast({sym} as text)) like '%JOE%' order by rowid desc limit 15"
        ).fetchall()
        print(" symbol hits", len(rows))
        for r in rows[:10]:
            print(" ", dict(zip(cols, r)))
    if at:
        rows = cur.execute(
            f"select * from {t} where upper(cast({at} as text)) like '%UPBIT%' order by rowid desc limit 15"
        ).fetchall()
        print(" upbit hits", len(rows))
        for r in rows[:10]:
            print(" ", dict(zip(cols, r)))
con.close()
