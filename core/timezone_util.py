"""Asia/Shanghai 时区工具 — 统计与展示统一使用北京时间。"""

from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

SHANGHAI = ZoneInfo("Asia/Shanghai")
SHANGHAI_OFFSET_SQL = "+8 hours"


def now_shanghai() -> datetime:
    return datetime.now(SHANGHAI)


def shanghai_today() -> str:
    """YYYY-MM-DD（北京时间自然日）。"""
    return now_shanghai().strftime("%Y-%m-%d")


def shanghai_month_start_utc_iso() -> str:
    """本月 1 日 00:00（北京时间）对应的 UTC ISO，用于与库内 UTC 时间比较。"""
    start = now_shanghai().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return start.astimezone(timezone.utc).isoformat()


def shanghai_month_label() -> str:
    now = now_shanghai()
    return f"{now.year}年{now.month}月"


def sqlite_shanghai_date(column: str) -> str:
    """SQLite 表达式：将 ISO 时间列转为北京时间日期 YYYY-MM-DD。"""
    normalized = f"substr(replace({column}, 'T', ' '), 1, 19)"
    return f"date(datetime({normalized}, '{SHANGHAI_OFFSET_SQL}'))"


def parse_iso_to_utc_timestamp(iso: str) -> int:
    """ISO 字符串 → UTC unix 秒（图表用）。"""
    dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


def shanghai_date_from_iso(iso: str) -> str:
    """ISO 时间 → 北京时间日期 YYYY-MM-DD。"""
    dt = datetime.fromtimestamp(parse_iso_to_utc_timestamp(iso), tz=timezone.utc).astimezone(SHANGHAI)
    return dt.strftime("%Y-%m-%d")
