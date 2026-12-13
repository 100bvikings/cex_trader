"""行情页 Tab 分类 — 与 web/src/lib/marketSectors.ts 保持一致。"""

from __future__ import annotations

CAP_SMALL_USD = 100_000_000
CAP_MAINSTREAM_USD = 1_000_000_000
ACTIVE_TOP_N = 120
HOT_MIN_24H_PCT = 5.0

MEME_SYMBOLS = {
    "DOGE", "SHIB", "PEPE", "FLOKI", "BONK", "WIF", "MEME", "1000SATS", "NEIRO", "BOME",
    "PEOPLE", "LUNC", "1000CHEEMS", "1000WHY", "TURBO", "MYRO", "DOGS", "HMSTR", "PENGU",
    "TRUMP", "MELANIA", "ANIME", "BANANA", "SUNDOG", "ACT", "PNUT", "GOAT", "MOODENG",
    "NEIROETH", "BABYDOGE", "WIN", "BTT", "LADYS", "SATS", "RATS", "COQ", "WEN", "SLERF",
    "BODEN", "POPCAT", "MEW", "CATI", "NOT", "DOLO",
}

AI_SYMBOLS = {
    "FET", "AGIX", "OCEAN", "RENDER", "RNDR", "TAO", "WLD", "ARKM", "AI", "NFP", "PHB",
    "VIRTUAL", "AIOZ", "GLM", "GRT", "NMR", "CTXC", "IQ", "PAAL", "OLAS", "CGPT", "AKT",
    "IO", "ATH", "SPEC", "LPT", "ROSE", "DATA", "NKN", "MDT", "XAI", "AI16Z", "GRASS",
    "KAITO", "ZEREBRO",
}

MEME_KEYWORDS = [
    "DOGE", "SHIB", "PEPE", "FLOKI", "BONK", "WIF", "MEME", "INU", "ELON", "TRUMP",
    "MOON", "WOJAK", "NEIRO", "BOME", "CHEEMS", "HAMSTER", "PENGU", "CAT", "FROG", "PUMP",
]

AI_KEYWORDS = [
    "AI", "GPT", "AGENT", "FET", "TAO", "RENDER", "NEURAL", "DEEP", "BOT", "LLM",
    "COMPUTE", "AGIX", "VIRTUAL", "CGPT",
]


def base_symbol(symbol: str) -> str:
    return symbol.upper().replace("USDT", "")


def _matches_keywords(base: str, keywords: list[str]) -> bool:
    return any(kw == base or base.startswith(kw) or base.endswith(kw) or kw in base for kw in keywords)


def is_meme_symbol(symbol: str) -> bool:
    base = base_symbol(symbol)
    return base in MEME_SYMBOLS or _matches_keywords(base, MEME_KEYWORDS)


def is_ai_symbol(symbol: str) -> bool:
    base = base_symbol(symbol)
    if base in MEME_SYMBOLS:
        return False
    return base in AI_SYMBOLS or _matches_keywords(base, AI_KEYWORDS)


def is_stock_symbol(symbol: str) -> bool:
    """币安 Futures TradFi 股票/ETF 永续。"""
    from core.tradfi_stocks import is_stock_perp

    return is_stock_perp(symbol)


def filter_rows_by_tab(rows: list[dict], tab: str) -> list[dict]:
    if tab == "all":
        return rows
    if tab == "small_cap":
        return [
            r for r in rows
            if r.get("market_cap_usdt") is not None
            and float(r["market_cap_usdt"]) > 0
            and float(r["market_cap_usdt"]) < CAP_SMALL_USD
        ]
    if tab == "mainstream":
        return [
            r for r in rows
            if r.get("market_cap_usdt") is not None
            and float(r["market_cap_usdt"]) >= CAP_MAINSTREAM_USD
        ]
    if tab == "meme":
        return [r for r in rows if is_meme_symbol(str(r.get("symbol", "")))]
    if tab == "ai":
        return [r for r in rows if is_ai_symbol(str(r.get("symbol", "")))]
    if tab in ("stock", "stocks", "股票"):
        return [r for r in rows if is_stock_symbol(str(r.get("symbol", "")))]
    if tab == "hot":
        return [
            r for r in rows
            if float(r.get("change_24h_pct") or 0) >= HOT_MIN_24H_PCT
        ]
    if tab == "active":
        ranked = sorted(rows, key=lambda r: float(r.get("quote_volume_24h") or 0), reverse=True)
        top = {r["symbol"] for r in ranked[:ACTIVE_TOP_N]}
        return [r for r in rows if r["symbol"] in top]
    return rows
