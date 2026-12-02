"""从 config 生成策略说明（中文），供 Dashboard 展示。"""

from __future__ import annotations

from typing import Any

from core.aggressive import apply_aggressive_mode
from trading.paper import PaperTradingExecutor


def effective_config(config: dict[str, Any], *, aggressive: bool = False) -> dict[str, Any]:
    if aggressive or config.get("aggressive_mode", {}).get("enabled"):
        return apply_aggressive_mode(
            {**config, "aggressive_mode": {**config.get("aggressive_mode", {}), "enabled": True}}
        )
    return config


def build_strategy_docs(config: dict[str, Any], *, aggressive: bool = False) -> dict[str, Any]:
    cfg = effective_config(config, aggressive=aggressive)
    scoring = cfg.get("scoring", {})
    pump = cfg.get("pump", {})
    alerts = cfg.get("alerts", {})
    trading = cfg.get("trading", {})
    telegram = cfg.get("telegram", {})
    buy = trading.get("buy_triggers", {})
    paper = trading.get("paper", {})
    fut = trading.get("futures_paper", {})
    fut_long = (fut.get("open_triggers") or {}).get("long", {}) or {}
    fut_short = (fut.get("open_triggers") or {}).get("short", {}) or {}
    fut_tech = fut.get("technical", {}) or {}
    sell_risk = scoring.get("sell_risk", {})
    sell_scoring = scoring.get("sell", {})
    resonance = alerts.get("resonance", {})
    weights_spot = scoring.get("weights", {}).get("spot", {})
    weights_fut = scoring.get("weights", {}).get("usdt_m", {})
    dim = scoring.get("dimensions", {})
    bonuses = scoring.get("bonuses", {})
    patterns = dim.get("technical", {}).get("patterns", {})

    min_score = scoring.get("alert_min_score", 50)
    strong_min = scoring.get("strong_alert_min_score", 70)
    momentum_min_a = scoring.get("momentum_min_for_a", 40)

    return {
        "aggressive_mode": aggressive or bool(config.get("aggressive_mode", {}).get("enabled")),
        "tabs": [
            {
                "id": "scoring",
                "title": "告警评分",
                "sections": [
                    {
                        "title": "总分怎么算",
                        "formula": (
                            "总分 = clamp(0, 100, "
                            "动量×W₁ + 量价×W₂ + 技术×W₃ + 筹码×W₄ + 催化剂×W₅ + 资金×W₆ + 加分 + 扣分)"
                        ),
                        "body": (
                            "买入告警采用六维度加权评分，每个维度先单独算出 0~100 的分，"
                            "再乘以对应权重得到泵动力分（details.pump_score）。"
                            "随后按入场质量锚点重映射：旧体系约 60 的健康早段抬向高分，"
                            "约 100 的过热追高压到约 60；再用 RSI / 短时延伸轻量微调。"
                            "入场门槛应对齐校准后的高分档（默认 min_score 72）。"
                        ),
                    },
                    {
                        "title": "Spot 现货权重",
                        "items": [
                            {"label": "动量 momentum", "value": f"{weights_spot.get('momentum', 0) * 100:.0f}%"},
                            {"label": "量价 volume_price", "value": f"{weights_spot.get('volume_price', 0) * 100:.0f}%"},
                            {"label": "技术 technical", "value": f"{weights_spot.get('technical', 0) * 100:.0f}%"},
                            {"label": "筹码 chip_leverage", "value": f"{weights_spot.get('chip_leverage', 0) * 100:.0f}%"},
                            {"label": "催化剂 catalyst", "value": f"{weights_spot.get('catalyst', 0) * 100:.0f}%"},
                            {"label": "资金 flow", "value": f"{weights_spot.get('flow', 0) * 100:.0f}%"},
                        ],
                    },
                    {
                        "title": "USDT-M 合约权重",
                        "items": [
                            {"label": "动量", "value": f"{weights_fut.get('momentum', 0) * 100:.0f}%"},
                            {"label": "量价", "value": f"{weights_fut.get('volume_price', 0) * 100:.0f}%"},
                            {"label": "技术", "value": f"{weights_fut.get('technical', 0) * 100:.0f}%"},
                            {"label": "筹码/杠杆", "value": f"{weights_fut.get('chip_leverage', 0) * 100:.0f}%"},
                            {"label": "催化剂", "value": f"{weights_fut.get('catalyst', 0) * 100:.0f}%"},
                            {"label": "资金", "value": f"{weights_fut.get('flow', 0) * 100:.0f}%"},
                        ],
                    },
                    {
                        "title": "各维度计分逻辑",
                        "items": [
                            {
                                "label": "动量",
                                "value": (
                                    "按 1m / 5m / 15m 涨幅相对 pump 阈值的超出程度线性映射到满分 "
                                    f"({dim.get('momentum', {}).get('max_scores', {}).get('rolling_1m', 40)}/"
                                    f"{dim.get('momentum', {}).get('max_scores', {}).get('rolling_5m', 30)}/"
                                    f"{dim.get('momentum', {}).get('max_scores', {}).get('kline_15m', 20)})；"
                                    f"1m 相对 5m 加速 ≥ {dim.get('momentum', {}).get('acceleration_ratio', 2.0)} 倍再加 "
                                    f"{dim.get('momentum', {}).get('max_scores', {}).get('acceleration', 10)} 分"
                                ),
                            },
                            {
                                "label": "量价",
                                "value": (
                                    f"5m 量比分档 {dim.get('volume_price', {}).get('volume_ratio_tiers', [])} → "
                                    f"{dim.get('volume_price', {}).get('volume_ratio_scores', [])} 分；"
                                    "价涨量增 +15，价涨量缩 -15；主动买入占比、OBV 上升加分"
                                ),
                            },
                            {
                                "label": "技术",
                                "value": (
                                    "MACD 金叉/柱体走强、EMA 多头排列、K 线形态（"
                                    f"{', '.join(patterns.get('active', []))}）加分；"
                                    f"RSI > {dim.get('technical', {}).get('penalty_rsi_above', 92)} 扣 "
                                    f"{abs(dim.get('technical', {}).get('penalty_rsi_above_points', -15))} 分（不丢弃信号）"
                                ),
                            },
                            {
                                "label": "筹码",
                                "value": "Spot 基线 50 分，按大单主动买入占比加减；USDT-M 叠加资金费率、持仓量变化",
                            },
                            {
                                "label": "催化剂",
                                "value": (
                                    f"上币公告/开盘 ({', '.join(dim.get('catalyst', {}).get('s_grade_triggers', []))}) "
                                    "直接 S 级；新币额外 +"
                                    f"{dim.get('catalyst', {}).get('new_listing_bonus', 35)} 分"
                                ),
                            },
                            {"label": "资金", "value": "24h 涨幅、量比、成交笔数突增等加分"},
                        ],
                    },
                    {
                        "title": "加分项",
                        "items": [
                            {
                                "label": "多窗口共振",
                                "value": f"≥2 个时间窗口同时触发 → +{bonuses.get('multi_window', 12)} × (窗口数-1)",
                            },
                            {
                                "label": "动量量价同步",
                                "value": f"1m 与 5m 窗口同时触发 → +{bonuses.get('momentum_volume_sync', 8)}",
                            },
                        ],
                    },
                    {
                        "title": "告警等级",
                        "formula": (
                            f"S = 催化剂触发 | A = 总分≥{strong_min} 且动量≥{momentum_min_a} | "
                            f"B = 总分≥{min_score} | C = 总分<{min_score}（静默）"
                        ),
                        "body": (
                            f"总分 ≥ {strong_min} 但动量 < {momentum_min_a} 时降级为 B，"
                            "防止无量假突破拿到 A 级。"
                        ),
                    },
                    {
                        "title": "爆拉前置门槛（进入评分的条件）",
                        "items": _pump_threshold_items(pump),
                    },
                ],
            },
            {
                "id": "alerts",
                "title": "告警推送",
                "sections": [
                    {
                        "title": "推送渠道",
                        "items": [
                            {
                                "label": "Telegram",
                                "value": (
                                    f"{'已启用' if telegram.get('enabled') else '未启用'}；"
                                    f"开平仓={'开' if telegram.get('notify_trades', True) else '关'}；"
                                    f"评分告警={'开' if telegram.get('notify_alerts', False) else '关'}"
                                    + (
                                        f"（等级 {telegram.get('notify_levels', ['S', 'A', 'B'])}）"
                                        if telegram.get("notify_alerts", False)
                                        else ""
                                    )
                                ),
                            },
                            {"label": "Dashboard", "value": "S / A / B 级实时展示；C 级默认不展示"},
                            {
                                "label": "C 级 debug",
                                "value": f"{'写入 logs/debug/c_signals.log' if alerts.get('debug_log_c_level') else '关闭'}",
                            },
                        ],
                    },
                    {
                        "title": "冷却与去重",
                        "formula": f"同一 市场:币种:告警类型 在 {alerts.get('cooldown_minutes', 30)} 分钟内不重复推送",
                        "body": "避免同一币种同类爆拉信号刷屏。",
                    },
                    {
                        "title": "双市场共振",
                        "items": [
                            {"label": "开关", "value": "开启" if resonance.get("enabled") else "关闭"},
                            {
                                "label": "窗口",
                                "value": f"{resonance.get('window_seconds', 300)} 秒内 Spot 与 USDT-M 均触发",
                            },
                            {
                                "label": "合并规则",
                                "value": (
                                    f"两侧评分均 ≥ {resonance.get('min_score_each_side', 50)} 时合并为一条 "
                                    f"RESONANCE 告警（+{resonance.get('bonus_score', 15)} 分加成）；"
                                    f"{'抑制单独推送' if resonance.get('suppress_individual') else '仍单独推送'}"
                                ),
                            },
                        ],
                    },
                    {
                        "title": "新币监控",
                        "body": (
                            "LISTING_ANNOUNCE（公告）→ S 级告警，不买入；"
                            "LISTING_LIVE（开盘 TRADING）→ S 级告警，可触发买入。"
                        ),
                    },
                    {
                        "title": "Upbit 上币强制开仓",
                        "body": (
                            f"{'已启用' if (cfg.get('upbit') or {}).get('enabled', True) else '未启用'}；"
                            "🇰🇷[UPBIT] 来源告警（无论是否开仓）按 notice 只推 TG 一次，seen 后静默；"
                            "币安有 BASEUSDT 则忽略指标强制开现货+合约；平仓走现有逻辑。"
                        ),
                    },
                ],
            },
            {
                "id": "buy",
                "title": "买入策略",
                "sections": [
                    {
                        "title": "交易是否启用",
                        "body": (
                            f"{'已启用' if trading.get('enabled') else '未启用'} · "
                            f"模式 {trading.get('mode', 'paper')}"
                            + (
                                "（币安 Demo：手续费/资金费以交易所为准）"
                                if str(trading.get("mode", "")).lower()
                                in ("binance_demo", "demo")
                                else ""
                            )
                        ),
                    },
                    {
                        "title": "买入触发条件（须全部满足）",
                        "formula": "告警等级 ∈ 允许列表 ∧ 告警类型 ∈ 允许列表 ∧ 分数达标 ∧ 仓位未满 ∧ 余额充足",
                        "items": [
                            {"label": "允许等级", "value": ", ".join(buy.get("alert_levels", ["S", "A"]))},
                            {"label": "允许类型", "value": ", ".join(buy.get("alert_types", []))},
                            {"label": "A 级最低分", "value": str(buy.get("min_score", 60))},
                            {
                                "label": "B 级最低分",
                                "value": str(buy.get("min_score_b", buy.get("min_score", 60))),
                            },
                            {
                                "label": "S 级",
                                "value": (
                                    f"仅 {', '.join(buy.get('s_grade_buy_types', ['LISTING_LIVE']))} 类型买入；"
                                    "公告类 S 级不买入"
                                ),
                            },
                        ],
                    },
                    {
                        "title": "仓位与资金",
                        "items": [
                            {
                                "label": "初始资金",
                                "value": f"{paper.get('initial_balance_usdt', 100000):,.0f} USDT",
                            },
                            _position_size_desc(trading, paper),
                            {
                                "label": "最大持仓数",
                                "value": (
                                    f"现货 {PaperTradingExecutor._resolve_max_open(paper, trading)} · "
                                    f"合约 {int((trading.get('futures_paper') or {}).get('max_open_positions', 5))}"
                                ),
                            },
                            {
                                "label": "满仓替换",
                                "value": (
                                    (
                                        f"启用：新信号分≥{(trading.get('replace_when_full') or {}).get('min_new_score', 58)} "
                                        "且不低于被替仓入场分时，平掉盈利最低仓再开新仓"
                                    )
                                    if (trading.get("replace_when_full") or {}).get("enabled", True)
                                    else "关闭：满仓后跳过新开仓"
                                ),
                            },
                            {
                                "label": "单币最大笔数",
                                "value": str(trading.get("max_position_per_symbol", paper.get("max_position_per_symbol", 1))),
                            },
                            {
                                "label": "手续费",
                                "value": (
                                    "Demo/实盘：现货取订单 fills.commission，"
                                    "合约取 userTrades.commission，计入已实现盈亏；"
                                    f"本地估算参考 Spot {paper.get('fee_rate', 0.001) * 100:.2f}%"
                                ),
                            },
                        ],
                    },
                    {
                        "title": "买入锁",
                        "body": _buy_lock_desc(trading),
                    },
                    {
                        "title": "共振买入",
                        "body": "RESONANCE 共振告警触发买入时，模拟盘只开 Spot 现货仓，合约侧仅监控展示。",
                    },
                ],
            },
            {
                "id": "sell",
                "title": "卖出策略",
                "sections": [
                    {
                        "title": "执行方式",
                        "body": (
                            f"持仓巡检每 {cfg.get('runtime', {}).get('position_patrol_seconds', 60):.0f} 秒扫描一次所有未平仓，"
                            f"拉取 {cfg.get('runtime', {}).get('position_patrol_kline_interval', '1h')} K 线更新峰值价并评估是否满足卖出条件。"
                            "满足则发出卖出告警（类型 SELL_*），与买入告警触发买入相同："
                            "告警入库 → Telegram / Dashboard 推送 → 模拟盘自动平仓。"
                        ),
                    },
                    {
                        "title": "硬性风控触发条件（按顺序检查，命中即卖）",
                        "formula": (
                            "盈亏% = (现价 − 买入价) / 买入价 × 100；"
                            "峰值回撤% = (峰值价 − 现价) / 峰值价 × 100"
                        ),
                        "body": (
                            "硬规则优先于卖出评分。"
                            + ("当前仅执行硬规则，软性卖出评分已禁用。"
                               if sell_risk.get("disable_soft_sell")
                               else "硬规则均未命中时，才进入软性卖出评分。")
                        ),
                        "items": _sell_hard_rule_items(sell_risk),
                    },
                    {
                        "title": "卖出告警类型",
                        "items": [
                            {
                                "label": "SELL_TAKE_PROFIT",
                                "value": "固定止盈 · 硬规则 · A 级",
                            },
                            {
                                "label": "SELL_STOP_LOSS",
                                "value": "固定止损 · 硬规则 · A 级",
                            },
                            {
                                "label": "SELL_TRAILING_STOP",
                                "value": "追踪止盈（从峰值回撤）· 硬规则 · A 级",
                            },
                            {
                                "label": "SELL_STAGNANT",
                                "value": "僵尸单提前退出（持仓超时且未达最低浮盈）· 硬规则 · A 级",
                            },
                            {
                                "label": "SELL_TIME_STOP",
                                "value": "持仓超时 · 硬规则 · A 级",
                            },
                            {
                                "label": "SELL_SOFT",
                                "value": (
                                    "卖出评分达标 · 软规则 · "
                                    + (
                                        "已禁用"
                                        if sell_risk.get("disable_soft_sell")
                                        else f"A≥{sell_scoring.get('strong_alert_min_score', 65)} "
                                        f"/ B≥{sell_scoring.get('alert_min_score', 45)}"
                                    )
                                ),
                            },
                        ],
                    },
                    *([] if sell_risk.get("disable_soft_sell") else [_sell_soft_section(sell_scoring)]),
                    {
                        "title": "告警冷却与执行",
                        "items": [
                            {
                                "label": "冷却",
                                "value": (
                                    f"同一 市场:币种:告警类型 {alerts.get('cooldown_minutes', 30)} 分钟内不重复推送"
                                ),
                            },
                            {
                                "label": "推送等级",
                                "value": f"Telegram {telegram.get('notify_levels', ['S', 'A', 'B'])}；硬规则卖出均为 A 级",
                            },
                            {
                                "label": "成交",
                                "value": "卖出告警发出后即刻调用模拟盘平仓，并关联 order_no",
                            },
                        ],
                    },
                ],
            },
            {
                "id": "profit",
                "title": "盈利管理",
                "sections": [
                    {
                        "title": "总体思想",
                        "body": (
                            "不追求每单必盈。亏损果断止损（亏小钱）；盈利时结合均线与 K 线分批止盈，"
                            "趋势仍有利则保留底仓，短时脉冲可快进快出扩大优势（赚大钱、抓爆款）。"
                            "现货偏长线，合约偏短线；热点板块加权；可选小单合约对冲不确定的现货。"
                        ),
                    },
                    {
                        "title": "现货（长线）",
                        "items": [
                            {
                                "label": "止损",
                                "value": f"{(trading.get('profit_management') or {}).get('spot', {}).get('stop_loss_pct', 8)}%",
                            },
                            {
                                "label": "分批止盈",
                                "value": "浮盈达标先平一部分，保留底仓",
                            },
                            {
                                "label": "底仓退出",
                                "value": "均线趋势失效 + 看跌形态时清仓",
                            },
                            {
                                "label": "短时拉升",
                                "value": "盈利中遇到急拉，先兑现一部分快盈",
                            },
                        ],
                    },
                    {
                        "title": "合约（短线）",
                        "items": [
                            {
                                "label": "开仓止损",
                                "value": f"{(trading.get('profit_management') or {}).get('futures', {}).get('stop_loss_pct', 4)}%（开仓即生效）",
                            },
                            {
                                "label": "分批 / 脉冲",
                                "value": "多头急拉、空头暴跌进超卖时可分批快盈",
                            },
                            {
                                "label": "均线失效",
                                "value": "支撑/压力失效优先止损",
                            },
                            {
                                "label": "对冲",
                                "value": (
                                    "现货分落在不确定带时可小单开空对冲"
                                    if (trading.get("profit_management") or {}).get("hedge", {}).get("enabled")
                                    else "默认关闭"
                                ),
                            },
                        ],
                    },
                ],
            },
            {
                "id": "mtf",
                "title": "多周期与风控",
                "sections": [
                    {
                        "title": "第一原则：保住本金",
                        "body": (
                            "风险厌恶：少赚可以，大亏不行。顶部做多、底部开空一律禁止。"
                            "现货与合约都优先选风险更小的一侧；不确定时宁可空仓。"
                        ),
                    },
                    {
                        "title": "4h 定趋势 · 1h 找点",
                        "body": (
                            "4 小时 K 线与均线确认上行/下跌大趋势；"
                            "1 小时线在大前提内找开仓点。1h 均线易反转，须结合 4h 看。"
                            "结构单默认不得逆 4h 趋势；不用 4h 单独开单。"
                        ),
                    },
                    {
                        "title": "快进快出",
                        "items": [
                            {
                                "label": "急跌反弹",
                                "value": "明显下跌后长下影/锤子 → 短线做多，默认≤4h、仓位×0.6",
                            },
                            {
                                "label": "急拉回撤",
                                "value": "急拉后流星/长上影/乌云盖顶 → 短线做空，默认≤4h、仓位×0.6",
                            },
                        ],
                    },
                ],
            },
            {
                "id": "futures",
                "title": "合约多空",
                "sections": [
                    {
                        "title": "方向原则",
                        "body": (
                            "合约多空同时启用，不设固定偏好；由告警跟多、泵后衰竭开空、"
                            "以及 K 线/均线/斐波那契/RSI/量能技术共振共同决定方向。"
                            "多空共振分数接近时观望，避免强行偏多或偏空。"
                        ),
                        "items": [
                            {
                                "label": "开多",
                                "value": (
                                    f"{'开启' if fut_long.get('enabled', True) else '关闭'} · "
                                    f"模式 {', '.join(fut_long.get('modes') or ['alert_follow', 'technical'])}"
                                ),
                            },
                            {
                                "label": "开空",
                                "value": (
                                    f"{'开启' if fut_short.get('enabled', True) else '关闭'} · "
                                    f"模式 {', '.join(fut_short.get('modes') or ['exhaustion', 'technical'])}"
                                ),
                            },
                            {
                                "label": "保证金",
                                "value": (
                                    f"{fut.get('fixed_margin_usdt', 200)} USDT × "
                                    f"{fut.get('default_leverage', 5)}x · "
                                    f"{fut.get('margin_type', 'ISOLATED')}"
                                ),
                            },
                        ],
                    },
                    {
                        "title": "技术共振开仓（均线 + K 线必须同时满足）",
                        "formula": "MA结构 ∧ K线形态 ∧ 同向权重达标 → 开仓；方向错了均线失效果断止损",
                        "body": (
                            f"{'已启用' if fut_tech.get('enabled', True) else '未启用'} · "
                            f"周期 {', '.join(fut_tech.get('intervals') or [fut_tech.get('interval', '1h')])} · "
                            f"冷却 {fut_tech.get('cooldown_minutes', 45)} 分钟 · "
                            f"{'强制均线+形态' if fut_tech.get('require_ma_and_pattern', True) else '宽松共振'}。"
                        ),
                        "items": [
                            {
                                "label": "做多",
                                "value": (
                                    "上升趋势中：价格回撤 MA25 未跌破，或 MA25 回踩 MA99 未有效跌破；"
                                    "同时出现看涨 K 线（锤子/倒锤/刺透/晨星等）"
                                ),
                            },
                            {
                                "label": "做空",
                                "value": (
                                    "下跌趋势中：K 线跌破 MA25 且三线开口扩大，"
                                    "或 MA25 上抽接近 MA99 未有效突破；"
                                    "同时出现看跌 K 线（乌云盖顶/流星/暮星/M顶等）"
                                ),
                            },
                            {
                                "label": "辅助过滤",
                                "value": "斐波那契支撑阻力、RSI、缩量下跌/无量上涨（加分，不单独开仓）",
                            },
                            {
                                "label": "止损",
                                "value": (
                                    f"固定止损 {fut.get('risk', {}).get('stop_loss_pct', 5)}%；"
                                    "多头跌破/空头站回 MA25 视为支撑压力失效，优先离场"
                                ),
                            },
                        ],
                    },
                    {
                        "title": "泵后衰竭开空",
                        "body": (
                            f"记录 PUMP_USDT_M/RESONANCE 峰值后，"
                            f"{fut_short.get('pump_lookback_hours', 6)} 小时内回撤 ≥ "
                            f"{fut_short.get('pullback_pct', 8)}% 则开空。"
                        ),
                    },
                ],
            },
        ],
        "dimension_labels": {
            "momentum": "动量",
            "volume_price": "量价",
            "technical": "技术",
            "chip_leverage": "筹码",
            "catalyst": "催化剂",
            "flow": "资金",
            "penalties": "扣分",
            "total": "总分",
        },
    }


def _pump_threshold_items(pump: dict[str, Any]) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    for market, label in (("spot", "Spot"), ("usdt_m", "USDT-M")):
        m = pump.get(market, {})
        for key, title in (
            ("rolling_1m", "1m 滚动"),
            ("rolling_5m", "5m 滚动"),
            ("kline_15m", "15m K线"),
            ("kline_1h", "1h K线"),
            ("kline_24h", "24h K线"),
        ):
            t = m.get(key, {})
            if not t:
                continue
            items.append(
                {
                    "label": f"{label} · {title}",
                    "value": (
                        f"涨幅 ≥ {t.get('min_price_change_pct')}% 且 "
                        f"量比 ≥ {t.get('min_volume_ratio', '-')}x"
                    ),
                }
            )
    return items


def _position_size_desc(trading: dict[str, Any], paper: dict[str, Any]) -> dict[str, str]:
    by_level = trading.get("position_by_level")
    if by_level:
        parts = [f"{k}级 {v * 100:.0f}% 余额" for k, v in by_level.items()]
        return {"label": "单笔仓位", "value": "按等级：" + "、".join(parts)}
    mode = paper.get("position_size_mode", "fixed_usdt")
    if mode == "fixed_pct":
        return {"label": "单笔仓位", "value": f"余额的 {paper.get('fixed_pct', 0.05) * 100:.0f}%"}
    return {"label": "单笔仓位", "value": f"固定 {paper.get('fixed_usdt', 500)} USDT"}


def _buy_lock_desc(trading: dict[str, Any]) -> str:
    lock = trading.get("stop_buy_after_win", {})
    if not lock.get("enabled"):
        return "未启用大赢后停买。"
    scope = "本会话" if lock.get("scope") == "session" else "单币种"
    return (
        f"单笔盈利 ≥ {lock.get('min_pnl_pct', 200)}% 后，{scope}停止新开仓，"
        "防止妖币行情结束后继续追高。"
    )


def _sell_hard_rule_items(sell_risk: dict[str, Any]) -> list[dict[str, str]]:
    sl = sell_risk.get("stop_loss_pct", 8)
    trail = sell_risk.get("trailing_stop_pct", 12)
    min_trail = sell_risk.get("min_trail_profit_pct", 0)
    max_hold = sell_risk.get("max_hold_hours", 48)
    hard = sell_risk.get("hard_rules_override", True)
    stagnant = sell_risk.get("stagnant_exit", {})
    stagnant_item = (
        [
            {
                "label": "④ 僵尸单提前退出",
                "value": (
                    f"持仓 ≥ {stagnant.get('min_hold_hours', 8)} 小时且浮盈 < "
                    f"{stagnant.get('max_pnl_pct', 1.0)}% → 告警 SELL_STAGNANT"
                ),
            }
        ]
        if stagnant.get("enabled")
        else []
    )
    return [
        {
            "label": "硬规则开关",
            "value": "开启（优先于卖出评分）" if hard else "关闭",
        },
        {
            "label": "① 止盈",
            "value": _take_profit_desc(sell_risk.get("take_profit_pct")),
        },
        {
            "label": "② 止损",
            "value": f"浮亏 ≥ {sl}% → 告警 SELL_STOP_LOSS",
        },
        {
            "label": "③ 追踪止盈",
            "value": (
                f"浮盈 ≥ {min_trail}% 且 峰值回撤 ≥ {trail}% 且当前仍盈利"
                f" → 告警 SELL_TRAILING_STOP"
            ),
        },
        *stagnant_item,
        {
            "label": "⑤ 时间止损" if stagnant_item else "④ 时间止损",
            "value": f"持仓 ≥ {max_hold} 小时 → 告警 SELL_TIME_STOP",
        },
    ]


def _sell_soft_section(sell_scoring: dict[str, Any]) -> dict[str, Any]:
    weights = sell_scoring.get("weights", {}).get("spot", {})
    w_m = weights.get("momentum", 0.30)
    w_vp = weights.get("volume_price", 0.25)
    w_t = weights.get("technical", 0.25)
    strong = sell_scoring.get("strong_alert_min_score", 65)
    alert = sell_scoring.get("alert_min_score", 45)
    return {
        "title": "软性卖出评分（硬规则均未命中时）",
        "formula": (
            f"卖出分 = 动量衰减×{w_m:.0%} + 量价背离×{w_vp:.0%} + 技术走弱×{w_t:.0%} "
            f"| A≥{strong} B≥{alert} C=不卖出"
        ),
        "body": "评分达标发出 SELL_SOFT 告警并平仓。",
        "items": [
            {"label": "动量衰减", "value": "5m/1m 涨跌幅转负、涨速明显放缓"},
            {"label": "量价背离", "value": "价涨量缩、价跌量增等背离信号"},
            {"label": "技术走弱", "value": "MACD 死叉、看跌 K 线形态、RSI 从高位回落"},
        ],
    }


def _take_profit_desc(val: float | None) -> str:
    if val is None:
        return "未配置"
    if val >= 9000:
        return "已关闭（当前配置禁用固定止盈）"
    return f"浮盈 ≥ {val}% → 告警 SELL_TAKE_PROFIT"


DOCS_CACHE_TTL_SECONDS = 300.0
_docs_cache: dict[bool, tuple[float, dict[str, Any]]] = {}


def get_strategy_docs(config: dict[str, Any], *, aggressive: bool = False) -> dict[str, Any]:
    """带内存缓存的策略说明（config 热加载时 invalidate）。"""
    import time

    now = time.monotonic()
    hit = _docs_cache.get(aggressive)
    if hit and now - hit[0] < DOCS_CACHE_TTL_SECONDS:
        return hit[1]
    docs = build_strategy_docs(config, aggressive=aggressive)
    _docs_cache[aggressive] = (now, docs)
    return docs


def invalidate_strategy_docs_cache() -> None:
    _docs_cache.clear()

