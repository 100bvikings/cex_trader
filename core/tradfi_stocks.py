"""Binance Futures TradFi 股票/ETF 永续识别。

分类：contractType=TRADIFI_PERPETUAL 且 underlyingType 为股票类（不含商品/外汇）。
运行时可从 exchangeInfo 刷新；否则回退到内置种子列表。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Iterable

logger = logging.getLogger(__name__)

EQUITY_UNDERLYING_TYPES = frozenset({
    "EQUITY",
    "HK_EQUITY",
    "KR_EQUITY",
    "TW_EQUITY",
    "CN_EQUITY",
    "PREMARKET",
})

# 离线/API 回退种子（启动时可由 exchangeInfo 覆盖）
SEED_STOCK_PERPS: frozenset[str] = frozenset({
    "AAOIUSDT", "AAPLUSDT", "ABBVUSDT", "ACNUSDT", "ADBEUSDT", "AGPUUSDT",
    "AKAMUSDT", "ALABUSDT", "AMATUSDT", "AMCUSDT", "AMDLUSDT", "AMDUSDT",
    "AMGNUSDT", "AMZNUSDT", "ANDDUSDT", "ANETUSDT", "ANTUSDT", "ANUUUSDT",
    "APLDUSDT", "APPUSDT", "ARMUSDT", "ARTYUSDT", "ASEUSDT", "ASMLUSDT",
    "ASTSUSDT", "AVGOUSDT", "AXTIUSDT", "BABAUSDT", "BACUSDT", "BBXUSDT",
    "BEUSDT", "BITOUSDT", "BMNRUSDT", "BNCUSDT", "BOTUSDT", "BRKBUSDT",
    "BSPUSDT", "BWETUSDT", "BXUSDT", "BYDUSDT", "CATUSDT", "CBRSUSDT",
    "CCJUSDT", "CEGUSDT", "CIENUSDT", "COHRUSDT", "COINUSDT", "COSTUSDT",
    "CRCLUSDT", "CRDOUSDT", "CRMLUSDT", "CRMUSDT", "CRWDUSDT", "CRWVUSDT",
    "CSCOUSDT", "CSOPSAMSUNG2LUSDT", "CSOPSKHYNIX2LUSDT", "CVNAUSDT", "CXMTUSDT", "CYPHUSDT",
    "DAMDUSDT", "DDOGUSDT", "DELLUSDT", "DISUSDT", "DJTUSDT", "DKNGUSDT",
    "DRAMUSDT", "EBAYUSDT", "EIDOUSDT", "EQTUSDT", "ETNUSDT", "EWJUSDT",
    "EWTUSDT", "EWYUSDT", "EWZSUSDT", "EWZUSDT", "FLEXUSDT", "FLNCUSDT",
    "FOXCONNUSDT", "FRHCUSDT", "FWDIUSDT", "GDXUSDT", "GEVUSDT", "GIGADEVUSDT",
    "GLWUSDT", "GMEUSDT", "GOOGLUSDT", "GPROUSDT", "GSUSDT", "GTLBUSDT",
    "HANMIUSDT", "HDUSDT", "HIMSUSDT", "HK0625USDT", "HK0700USDT", "HK0992USDT",
    "HK1810USDT", "HK1888USDT", "HOODUSDT", "HPEUSDT", "HUTUSDT", "HYUNDAIUSDT",
    "IBITUSDT", "IBKRUSDT", "IBMUSDT", "IGVUSDT", "INTCUSDT", "INTWUSDT",
    "IONQUSDT", "IRENUSDT", "IWMUSDT", "JNJUSDT", "JPMUSDT", "KLACUSDT",
    "KODEX200USDT", "KORUUSDT", "KOUSDT", "KSTRUSDT", "KUAISHOUUSDT", "LGELECTRONICSUSDT",
    "LITEUSDT", "LLYUSDT", "LRCXUSDT", "LYTEUSDT", "MARAUSDT", "MCDUSDT",
    "MDBUSDT", "MDTUSDT", "MEDIATEKUSDT", "MEITUANUSDT", "MELIUSDT", "METAUSDT",
    "MINIMAXUSDT", "MOONSHOTUSDT", "MPUSDT", "MRKUSDT", "MRNAUSDT", "MRVLUSDT",
    "MSFTUSDT", "MSTRUSDT", "MSTUUSDT", "MUUSDT", "MUUUSDT", "MVLLUSDT",
    "NAVERUSDT", "NBISUSDT", "NETUSDT", "NFLXUSDT", "NIOUSDT", "NKEUSDT",
    "NOKUSDT", "NOWUSDT", "NUUSDT", "NVDAUSDT", "NVDLUSDT", "NVDUSDT",
    "NVOUSDT", "OKLOUSDT", "ONDSUSDT", "OPENAIUSDT", "ORCLUSDT", "OURAUSDT",
    "OXYUSDT", "PANWUSDT", "PATHUSDT", "PAYPUSDT", "PDDUSDT", "PENGUSDT",
    "PFEUSDT", "PLTRUSDT", "POPMARTUSDT", "PYPLUSDT", "QCOMUSDT", "QNTXUSDT",
    "QQQUSDT", "RAMUSDT", "RDDTUSDT", "RDWUSDT", "RIVNUSDT", "RKLBUSDT",
    "RUMUSDT", "SAMSUNGEMUSDT", "SAMSUNGUSDT", "SECZUSDT", "SHAZUSDT", "SHOPUSDT",
    "SKDDUSDT", "SKHYNIXUSDT", "SKHYUSDT", "SKUUUSDT", "SMCIUSDT", "SMHUSDT",
    "SMRUSDT", "SNDKUSDT", "SNOWUSDT", "SNPSUSDT", "SNXXUSDT", "SOFIUSDT",
    "SONYUSDT", "SOXLUSDT", "SOXSUSDT", "SOXXUSDT", "SPCXUSDT", "SPYUSDT",
    "SQQQUSDT", "STMUSDT", "STRCUSDT", "STXXUSDT", "TBTUSDT", "TEAMUSDT",
    "TEMUSDT", "TENCENTUSDT", "TERUSDT", "TMFUSDT", "TQQQUSDT", "TSLAUSDT",
    "TSLLUSDT", "TSMUSDT", "TTWOUSDT", "TWSTUSDT", "TXNUSDT", "TZAUSDT",
    "UBERUSDT", "UNHUSDT", "UNITREEUSDT", "URNMUSDT", "USARUSDT", "USDEXUSDT",
    "UVXYUSDT", "VKTXUSDT", "VRTUSDT", "VSTUSDT", "VUSDT", "WDCUSDT",
    "WENUSDT", "WMTUSDT", "XBIUSDT", "XIAOMIUSDT", "XLEUSDT", "XOMUSDT",
    "ZCSHUSDT", "ZHIPUUSDT", "ZHONGJIUSDT", "ZMUSDT", "ZSUSDT",
})

_runtime_stocks: set[str] = set()
_CACHE_NAME = "tradfi_stock_perps.json"


def _cache_path(config: dict[str, Any] | None = None) -> Path:
    runtime = (config or {}).get("runtime") or {}
    db_path = Path(str(runtime.get("db_path") or "data/trades.db"))
    return db_path.parent / _CACHE_NAME


def set_stock_perp_symbols(symbols: Iterable[str]) -> None:
    global _runtime_stocks
    _runtime_stocks = {str(s).upper() for s in symbols if s}


def known_stock_perp_symbols() -> set[str]:
    return set(_runtime_stocks) if _runtime_stocks else set(SEED_STOCK_PERPS)


def is_stock_perp(symbol: str) -> bool:
    sym = str(symbol or "").upper().strip()
    if not sym.endswith("USDT"):
        return False
    pool = _runtime_stocks or SEED_STOCK_PERPS
    return sym in pool


def stock_perps_cfg(config: dict[str, Any] | None) -> dict[str, Any]:
    fut = ((config or {}).get("trading") or {}).get("futures_paper") or {}
    return dict(fut.get("stock_perps") or {})


def parse_stock_perps_from_exchange_info(payload: dict[str, Any]) -> set[str]:
    out: set[str] = set()
    for s in payload.get("symbols") or []:
        if str(s.get("status") or "") != "TRADING":
            continue
        if str(s.get("quoteAsset") or "") != "USDT":
            continue
        if str(s.get("contractType") or "") != "TRADIFI_PERPETUAL":
            continue
        if str(s.get("underlyingType") or "") not in EQUITY_UNDERLYING_TYPES:
            continue
        sym = str(s.get("symbol") or "").upper()
        if sym:
            out.add(sym)
    return out


def load_stock_perp_cache(config: dict[str, Any] | None = None) -> set[str]:
    path = _cache_path(config)
    if not path.exists():
        return set()
    try:
        data = json.loads(path.read_text())
        syms = {str(s).upper() for s in (data.get("symbols") or []) if s}
        if syms:
            set_stock_perp_symbols(syms)
        return syms
    except Exception as exc:
        logger.debug("load tradfi stock cache failed: %s", exc)
        return set()


def save_stock_perp_cache(symbols: Iterable[str], config: dict[str, Any] | None = None) -> None:
    path = _cache_path(config)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"symbols": sorted({str(s).upper() for s in symbols if s})}
        path.write_text(json.dumps(payload, indent=2))
    except Exception as exc:
        logger.debug("save tradfi stock cache failed: %s", exc)


def _fetch_exchange_info_payload(rest: Any) -> dict[str, Any]:
    """优先走 rest 客户端；451/失败时回退 www.binance.com 公共镜像。"""
    last_exc: Exception | None = None
    if hasattr(rest, "get_futures_exchange_info"):
        try:
            payload = rest.get_futures_exchange_info()
            if isinstance(payload, dict) and payload.get("symbols"):
                return payload
        except Exception as exc:
            last_exc = exc
    elif hasattr(rest, "_get"):
        try:
            base = str(getattr(rest, "futures_base_url", "") or "").rstrip("/")
            payload = rest._get(base, "/fapi/v1/exchangeInfo")  # noqa: SLF001
            if isinstance(payload, dict) and payload.get("symbols"):
                return payload
        except Exception as exc:
            last_exc = exc
    try:
        import httpx

        resp = httpx.get("https://www.binance.com/fapi/v1/exchangeInfo", timeout=30.0)
        resp.raise_for_status()
        data = resp.json()
        if isinstance(data, dict):
            return data
    except Exception as exc:
        if last_exc is not None:
            raise last_exc from exc
        raise
    if last_exc is not None:
        raise last_exc
    return {}


def refresh_stock_perp_symbols_from_rest(rest: Any, config: dict[str, Any] | None = None) -> set[str]:
    """从币安 exchangeInfo 刷新股票永续集合。"""
    try:
        payload = _fetch_exchange_info_payload(rest)
        syms = parse_stock_perps_from_exchange_info(payload if isinstance(payload, dict) else {})
    except Exception as exc:
        logger.warning("Refresh TradFi stock perps failed: %s", exc)
        cached = load_stock_perp_cache(config)
        return cached or set(SEED_STOCK_PERPS)
    if syms:
        set_stock_perp_symbols(syms)
        save_stock_perp_cache(syms, config)
        logger.info("TradFi stock perps refreshed: %d symbols", len(syms))
        return syms
    return known_stock_perp_symbols()


def count_open_stock_positions(positions: Iterable[Any]) -> int:
    n = 0
    for p in positions or []:
        sym = getattr(p, "symbol", None)
        if sym is None and isinstance(p, dict):
            sym = p.get("symbol")
        if is_stock_perp(str(sym or "")):
            n += 1
    return n


def stock_open_gate(
    symbol: str,
    *,
    config: dict[str, Any],
    alert_type: str = "",
    score: float = 0.0,
    quote_volume_24h: float | None = None,
    open_stock_count: int | None = None,  # 保留兼容；仓位上限与加密共用 futures_paper.max_open_positions
) -> tuple[bool, str, float]:
    """股票永续开仓门禁。

    返回 (允许开仓, 拒绝原因, size_mult)。非股票恒为 (True, "", 1.0)。
    手动开仓（MANUAL_*）默认放行（仍受 enabled 限制）。
    仓位数量与数字货币共用 futures_paper.max_open_positions（默认 5），不再单独限额。
    """
    if not is_stock_perp(symbol):
        return True, "", 1.0
    cfg = stock_perps_cfg(config)
    if not bool(cfg.get("enabled", True)):
        return False, "股票永续开仓已关闭", 0.0
    at = str(alert_type or "").upper()
    is_manual = at.startswith("MANUAL")
    # 兼容旧配置：仅当显式设置 max_open_positions>0 时才做股票单独限额
    if "max_open_positions" in cfg and open_stock_count is not None:
        max_stock = int(cfg.get("max_open_positions") or 0)
        if max_stock > 0 and int(open_stock_count) >= max_stock:
            return False, f"股票永续仓位已满({open_stock_count}>={max_stock})", 0.0
    if is_manual:
        size_mult = float(cfg.get("manual_size_mult", cfg.get("size_mult", 0.5)))
        return True, "", max(0.05, size_mult)
    # 路径开关：默认禁泵跟单/scalp/衰竭，只允许偏严格的技术结构
    if at.startswith("FUT_SCALP") and not bool(cfg.get("allow_scalp", False)):
        return False, "股票永续禁用 scalp", 0.0
    if at in ("SHORT_SCORE_FOLLOW", "SHORT_EXHAUSTION") and not bool(
        cfg.get("allow_exhaustion", False)
    ):
        return False, "股票永续禁用衰竭/打分跟空", 0.0
    if at in ("PUMP_USDT_M", "RESONANCE") and not bool(cfg.get("allow_alert_follow", False)):
        return False, "股票永续禁用泵告警跟多", 0.0
    if at.startswith("FUT_TECH") and not bool(cfg.get("allow_technical", True)):
        return False, "股票永续禁用技术开仓", 0.0
    if at.startswith("UPBIT") and not bool(cfg.get("allow_listing", False)):
        return False, "股票永续禁用上币路径", 0.0
    # 未知/其它自动路径默认拒绝，避免选择面扩大后误开
    if at and not (
        at.startswith("FUT_TECH")
        or (bool(cfg.get("allow_scalp", False)) and at.startswith("FUT_SCALP"))
        or (bool(cfg.get("allow_alert_follow", False)) and at in ("PUMP_USDT_M", "RESONANCE"))
        or (
            bool(cfg.get("allow_exhaustion", False))
            and at in ("SHORT_SCORE_FOLLOW", "SHORT_EXHAUSTION")
        )
        or (bool(cfg.get("allow_listing", False)) and at.startswith("UPBIT"))
    ):
        return False, f"股票永续拒绝路径 {at or 'unknown'}", 0.0
    min_score = float(cfg.get("min_score", 88))
    if float(score or 0) < min_score:
        return False, f"股票永续分数{float(score or 0):.1f}<{min_score:g}", 0.0
    min_vol = float(cfg.get("min_quote_volume_24h", 30_000_000))
    if quote_volume_24h is not None and float(quote_volume_24h) < min_vol:
        return False, f"股票永续成交额不足({float(quote_volume_24h):.0f}<{min_vol:g})", 0.0
    size_mult = float(cfg.get("size_mult", 0.4))
    return True, "", max(0.05, size_mult)
