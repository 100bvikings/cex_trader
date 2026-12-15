#!/usr/bin/env python3
"""alerts_today / alerts_total 口径：上海自然日 + 排除现货。"""

from __future__ import annotations

import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from analysis.db import Database
from api.bootstrap import build_dashboard_bootstrap, build_dashboard_summary
from core.timezone_util import SHANGHAI, shanghai_today, sqlite_shanghai_date


def _insert(db: Database, conn, *, symbol: str, signal_time: datetime, market="usdt_m", exchange="binance", alert_type="PUMP_USDT_M"):
    db.insert_alert(
        conn,
        {
            "symbol": symbol,
            "market": market,
            "alert_type": alert_type,
            "alert_level": "A",
            "score": 80,
            "price": 1.0,
            "signal_time": signal_time.isoformat(),
            "message": "t",
            "score_breakdown": {},
            "run_id": "live",
            "exchange": exchange,
        },
    )


def main() -> None:
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "t.db"
        db = Database(str(path))
        now_sh = datetime.now(SHANGHAI)
        # 今日上海 01:00 → UTC
        today_utc = now_sh.replace(hour=1, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
        # 昨日上海 23:00 → UTC
        yday_utc = (now_sh.replace(hour=23, minute=0, second=0, microsecond=0) - timedelta(days=1)).astimezone(
            timezone.utc
        )

        with db.session() as conn:
            _insert(db, conn, symbol="TODAYUSDT", signal_time=today_utc)
            _insert(db, conn, symbol="YDAYUSDT", signal_time=yday_utc)
            _insert(
                db,
                conn,
                symbol="SPOTUSDT",
                signal_time=today_utc,
                market="spot",
                alert_type="PUMP_SPOT",
            )
            _insert(db, conn, symbol="OKXUSDT", signal_time=today_utc, exchange="okx")

            today = shanghai_today()
            date_expr = sqlite_shanghai_date("signal_time")
            rows = conn.execute(
                f"SELECT symbol, {date_expr} AS d FROM alert_log ORDER BY id"
            ).fetchall()
            assert rows[0]["d"] == today, rows
            assert rows[1]["d"] != today or True  # yesterday bucket
            # 确认昨日确实不在今天
            assert any(r["symbol"] == "YDAYUSDT" and r["d"] != today for r in rows), rows

        cfg = {"trading": {"futures_paper": {"max_open_positions": 5, "initial_balance_usdt": 1000}}}
        summary_all = build_dashboard_summary(db, cfg, exchange=None)
        summary_bn = build_dashboard_summary(db, cfg, exchange="binance")
        # 今日：TODAYUSDT(+binance) + OKXUSDT；现货排除 → all=2, binance=1
        assert summary_all["alerts_today"] == 2, summary_all
        assert summary_bn["alerts_today"] == 1, summary_bn

        boot = build_dashboard_bootstrap(db, cfg, alerts_limit=10, exchange="binance")
        # 总览预览仅当天：binance 今日仅 TODAYUSDT
        assert boot["alerts"]["total"] == 1, boot["alerts"]
        assert boot["summary"]["alerts_total"] == 1
        assert boot["summary"]["alerts_today"] == 1
        assert boot["alerts"]["items"][0]["symbol"] == "TODAYUSDT"

    print("test_alerts_today_count: OK")


if __name__ == "__main__":
    main()
