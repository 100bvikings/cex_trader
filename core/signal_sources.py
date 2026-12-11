"""可扩展信号源：统一健康状态 + 告警 source 标注。

当前实现：
  - binance_market  币安 K 线 / ticker 行情
  - upbit_listing   Upbit 上币公告（CMS + TG/X 兜底）

后续新源：实现 SignalSource 协议，在 Monitor 里 register 即可。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal, Protocol

SourceStatus = Literal["ok", "degraded", "down", "disabled", "unknown"]

# 稳定 id → 展示名（前后端共用语义）
SOURCE_META: dict[str, dict[str, str]] = {
    "binance_market": {
        "name": "binance_market",
        "name_zh": "币安K线行情",
        "short_zh": "币安行情",
    },
    "upbit_listing": {
        "name": "upbit_listing",
        "name_zh": "Upbit上币公告",
        "short_zh": "Upbit上币",
    },
}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def infer_signal_source(alert_type: str | None) -> str:
    """历史告警无 source 列时的推断；新写入应显式带 signal_source。"""
    at = (alert_type or "").upper()
    if at == "UPBIT_LISTING" or at.startswith("UPBIT_"):
        return "upbit_listing"
    return "binance_market"


def source_label_zh(source_id: str) -> str:
    meta = SOURCE_META.get(source_id) or {}
    return str(meta.get("name_zh") or source_id)


@dataclass
class ChannelStatus:
    id: str
    name_zh: str
    status: SourceStatus
    detail: str = ""
    last_ok_at: str | None = None
    last_error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name_zh": self.name_zh,
            "status": self.status,
            "detail": self.detail,
            "last_ok_at": self.last_ok_at,
            "last_error": self.last_error,
        }


@dataclass
class SignalSourceStatus:
    id: str
    name: str
    name_zh: str
    short_zh: str
    status: SourceStatus
    detail: str = ""
    last_ok_at: str | None = None
    last_error: str | None = None
    channels: list[ChannelStatus] = field(default_factory=list)
    # 策略策略：该源告警是否跳过打分/门禁、直接开仓
    force_open: bool = False
    force_open_side: str | None = None  # LONG / SHORT；非强制则为 None
    force_open_label_zh: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "name_zh": self.name_zh,
            "short_zh": self.short_zh,
            "status": self.status,
            "detail": self.detail,
            "last_ok_at": self.last_ok_at,
            "last_error": self.last_error,
            "channels": [c.to_dict() for c in self.channels],
            "force_open": bool(self.force_open),
            "force_open_side": self.force_open_side,
            "force_open_label_zh": self.force_open_label_zh
            or ("强制开仓" if self.force_open else "条件开仓"),
        }


class SignalSource(Protocol):
    @property
    def source_id(self) -> str: ...

    @property
    def force_open(self) -> bool: ...

    def status(self) -> SignalSourceStatus: ...


@dataclass
class BinanceMarketSource:
    """币安 USDT-M ticker / K 线行情源（WS 推送驱动）。

    默认不强制开仓：走打分 / open_triggers 门禁。
    """

    stale_ok_seconds: float = 45.0
    stale_down_seconds: float = 180.0
    # 行情泵源：条件开仓（非强制）
    force_open: bool = False
    force_open_side: str | None = None
    _last_ticker_at: datetime | None = None
    _ticker_count: int = 0
    _last_error: str | None = None

    @property
    def source_id(self) -> str:
        return "binance_market"

    def note_ticker(self, *, when: datetime | None = None) -> None:
        self._last_ticker_at = when or utc_now()
        self._ticker_count += 1
        self._last_error = None

    def note_error(self, err: str) -> None:
        self._last_error = (err or "")[:240]

    def status(self) -> SignalSourceStatus:
        meta = SOURCE_META[self.source_id]
        now = utc_now()
        last = self._last_ticker_at
        if last is None:
            return SignalSourceStatus(
                id=self.source_id,
                name=meta["name"],
                name_zh=meta["name_zh"],
                short_zh=meta["short_zh"],
                status="unknown",
                detail="尚未收到行情推送",
                last_ok_at=None,
                last_error=self._last_error,
                force_open=self.force_open,
                force_open_side=self.force_open_side,
                force_open_label_zh="条件开仓",
            )
        age = (now - last).total_seconds()
        if age <= self.stale_ok_seconds:
            st: SourceStatus = "ok"
            detail = f"行情正常 · 近 {int(age)}s 有推送 · 累计 {self._ticker_count}"
        elif age <= self.stale_down_seconds:
            st = "degraded"
            detail = f"行情延迟 · 已 {int(age)}s 无推送"
        else:
            st = "down"
            detail = f"行情中断 · 已 {int(age)}s 无推送"
            if self._last_error:
                detail = f"{detail} · {self._last_error}"
        return SignalSourceStatus(
            id=self.source_id,
            name=meta["name"],
            name_zh=meta["name_zh"],
            short_zh=meta["short_zh"],
            status=st,
            detail=detail,
            last_ok_at=iso_utc(last),
            last_error=self._last_error,
            force_open=self.force_open,
            force_open_side=self.force_open_side,
            force_open_label_zh="条件开仓",
        )


@dataclass
class UpbitListingSource:
    """Upbit 上币：官网 CMS + TG/X 社交兜底。

    默认强制开多（对应 config upbit.open_futures）。
    """

    stale_ok_seconds: float = 90.0
    stale_down_seconds: float = 600.0
    enabled: bool = True
    social_enabled: bool = True
    force_open: bool = True
    force_open_side: str | None = "LONG"
    _cms_last_ok: datetime | None = None
    _cms_last_error: str | None = None
    _cms_fail_streak: int = 0
    _social_last_ok: datetime | None = None
    _social_last_error: str | None = None
    _social_fail_streak: int = 0

    @property
    def source_id(self) -> str:
        return "upbit_listing"

    def set_policy(
        self,
        *,
        enabled: bool,
        social_enabled: bool,
        force_open: bool = True,
        force_open_side: str | None = "LONG",
    ) -> None:
        self.enabled = enabled
        self.social_enabled = social_enabled
        self.force_open = bool(force_open)
        self.force_open_side = (force_open_side or "LONG").upper() if force_open else None

    def set_enabled(self, *, enabled: bool, social_enabled: bool) -> None:
        self.set_policy(
            enabled=enabled,
            social_enabled=social_enabled,
            force_open=self.force_open,
            force_open_side=self.force_open_side,
        )

    def note_cms_ok(self, *, when: datetime | None = None) -> None:
        self._cms_last_ok = when or utc_now()
        self._cms_fail_streak = 0
        self._cms_last_error = None

    def note_cms_error(self, err: str) -> None:
        self._cms_fail_streak += 1
        self._cms_last_error = (err or "")[:240]

    def note_social_ok(self, *, when: datetime | None = None) -> None:
        self._social_last_ok = when or utc_now()
        self._social_fail_streak = 0
        self._social_last_error = None

    def note_social_error(self, err: str) -> None:
        self._social_fail_streak += 1
        self._social_last_error = (err or "")[:240]

    def _channel(
        self,
        *,
        cid: str,
        name_zh: str,
        enabled: bool,
        last_ok: datetime | None,
        last_err: str | None,
        fail_streak: int,
    ) -> ChannelStatus:
        if not enabled:
            return ChannelStatus(
                id=cid, name_zh=name_zh, status="disabled", detail="已关闭"
            )
        now = utc_now()
        if last_ok is None and not last_err:
            return ChannelStatus(
                id=cid, name_zh=name_zh, status="unknown", detail="尚未探测"
            )
        if last_ok is None:
            return ChannelStatus(
                id=cid,
                name_zh=name_zh,
                status="down",
                detail=last_err or "拉取失败",
                last_error=last_err,
            )
        age = (now - last_ok).total_seconds()
        # 有成功记录后，若最近又连续失败 → degraded/down
        if fail_streak >= 3 and last_err:
            st: SourceStatus = "down" if fail_streak >= 8 else "degraded"
            return ChannelStatus(
                id=cid,
                name_zh=name_zh,
                status=st,
                detail=f"连续失败 {fail_streak} · {last_err}",
                last_ok_at=iso_utc(last_ok),
                last_error=last_err,
            )
        if age <= self.stale_ok_seconds:
            return ChannelStatus(
                id=cid,
                name_zh=name_zh,
                status="ok",
                detail=f"近 {int(age)}s 拉取成功",
                last_ok_at=iso_utc(last_ok),
            )
        if age <= self.stale_down_seconds:
            return ChannelStatus(
                id=cid,
                name_zh=name_zh,
                status="degraded",
                detail=f"已 {int(age)}s 无成功拉取",
                last_ok_at=iso_utc(last_ok),
                last_error=last_err,
            )
        return ChannelStatus(
            id=cid,
            name_zh=name_zh,
            status="down",
            detail=f"已 {int(age)}s 无成功拉取",
            last_ok_at=iso_utc(last_ok),
            last_error=last_err,
        )

    def status(self) -> SignalSourceStatus:
        meta = SOURCE_META[self.source_id]
        force_label = (
            f"强制开{(self.force_open_side or 'LONG')}"
            if self.force_open
            else "仅告警不开仓"
        )
        if not self.enabled:
            return SignalSourceStatus(
                id=self.source_id,
                name=meta["name"],
                name_zh=meta["name_zh"],
                short_zh=meta["short_zh"],
                status="disabled",
                detail="Upbit 监控已关闭",
                force_open=self.force_open,
                force_open_side=self.force_open_side,
                force_open_label_zh=force_label,
            )

        cms = self._channel(
            cid="cms",
            name_zh="官网公告",
            enabled=True,
            last_ok=self._cms_last_ok,
            last_err=self._cms_last_error,
            fail_streak=self._cms_fail_streak,
        )
        social = self._channel(
            cid="social",
            name_zh="TG/X兜底",
            enabled=self.social_enabled,
            last_ok=self._social_last_ok,
            last_err=self._social_last_error,
            fail_streak=self._social_fail_streak,
        )
        channels = [cms, social]

        ranks = {"ok": 3, "degraded": 2, "unknown": 1, "down": 0, "disabled": -1}
        active = [c for c in channels if c.status != "disabled"]
        if not active:
            overall: SourceStatus = "disabled"
            detail = "全部通道已关闭"
        else:
            best = max(active, key=lambda c: ranks.get(c.status, -1))
            worst = min(active, key=lambda c: ranks.get(c.status, -1))
            if best.status == "ok" and worst.status in ("ok", "unknown"):
                overall = "ok"
            elif best.status == "ok":
                overall = "degraded"  # 一路通、一路挂
            elif best.status == "degraded":
                overall = "degraded"
            elif best.status == "unknown":
                overall = "unknown"
            else:
                overall = "down"
            bits = [f"{c.name_zh}:{c.status}" for c in active]
            detail = " · ".join(bits)
            if overall == "degraded" and cms.status == "down" and social.status == "ok":
                detail = f"官网异常，TG/X 兜底正常 · {detail}"

        last_ok_candidates = [c.last_ok_at for c in active if c.last_ok_at]
        last_err = next(
            (c.last_error for c in active if c.status in ("down", "degraded") and c.last_error),
            None,
        )
        return SignalSourceStatus(
            id=self.source_id,
            name=meta["name"],
            name_zh=meta["name_zh"],
            short_zh=meta["short_zh"],
            status=overall,
            detail=detail,
            last_ok_at=max(last_ok_candidates) if last_ok_candidates else None,
            last_error=last_err,
            channels=channels,
            force_open=self.force_open,
            force_open_side=self.force_open_side,
            force_open_label_zh=force_label,
        )


class SignalSourceRegistry:
    """Monitor 持有的信号源注册表。"""

    def __init__(self) -> None:
        self._sources: dict[str, SignalSource] = {}

    def register(self, source: SignalSource) -> None:
        self._sources[source.source_id] = source

    def get(self, source_id: str) -> SignalSource | None:
        return self._sources.get(source_id)

    def wants_force_open(self, source_id: str) -> bool:
        """开仓路径查询：该源告警是否应强制开仓。"""
        src = self._sources.get(source_id)
        if src is None:
            return False
        return bool(getattr(src, "force_open", False))

    def force_open_side(self, source_id: str) -> str | None:
        src = self._sources.get(source_id)
        if src is None or not bool(getattr(src, "force_open", False)):
            return None
        side = getattr(src, "force_open_side", None)
        return str(side).upper() if side else "LONG"

    def statuses(self) -> list[dict[str, Any]]:
        # 固定顺序：币安行情 → Upbit，其余按 id
        order = ["binance_market", "upbit_listing"]
        ids = list(self._sources.keys())
        ids.sort(key=lambda i: (order.index(i) if i in order else 99, i))
        return [self._sources[i].status().to_dict() for i in ids]
