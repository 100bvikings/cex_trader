"""策略页可编辑配置项 schema。"""

from __future__ import annotations

from typing import Any, Literal

FieldType = Literal["number", "boolean", "string", "select"]


def _f(
    key: str,
    label: str,
    *,
    type: FieldType = "number",
    step: float = 1,
    min: float | None = None,
    max: float | None = None,
    options: list[dict[str, str]] | None = None,
    hint: str = "",
) -> dict[str, Any]:
    item: dict[str, Any] = {"key": key, "label": label, "type": type, "hint": hint}
    if type == "number":
        item["step"] = step
        if min is not None:
            item["min"] = min
        if max is not None:
            item["max"] = max
    if options:
        item["options"] = options
    return item


STRATEGY_CONFIG_GROUPS: list[dict[str, Any]] = [
    {
        "id": "pump_spot",
        "title": "爆拉阈值 · Spot",
        "fields": [
            _f("pump.spot.rolling_1m.min_price_change_pct", "1m 最小涨幅 %", step=0.1, min=0),
            _f("pump.spot.rolling_1m.min_volume_ratio", "1m 最小量比", step=0.1, min=0),
            _f("pump.spot.rolling_5m.min_price_change_pct", "5m 最小涨幅 %", step=0.1, min=0),
            _f("pump.spot.rolling_5m.min_volume_ratio", "5m 最小量比", step=0.1, min=0),
            _f("pump.spot.kline_15m.min_price_change_pct", "15m 最小涨幅 %", step=0.1, min=0),
            _f("pump.spot.kline_1h.min_price_change_pct", "1h 最小涨幅 %", step=0.1, min=0),
            _f("pump.spot.kline_1h.min_volume_ratio", "1h 最小量比", step=0.1, min=0),
        ],
    },
    {
        "id": "pump_futures",
        "title": "爆拉阈值 · USDT-M",
        "fields": [
            _f("pump.usdt_m.rolling_1m.min_price_change_pct", "1m 最小涨幅 %", step=0.1, min=0),
            _f("pump.usdt_m.rolling_5m.min_price_change_pct", "5m 最小涨幅 %", step=0.1, min=0),
            _f("pump.usdt_m.kline_1h.min_price_change_pct", "1h 最小涨幅 %", step=0.1, min=0),
        ],
    },
    {
        "id": "scoring",
        "title": "评分门槛",
        "fields": [
            _f("scoring.alert_min_score", "最低告警分", step=1, min=0, max=100),
            _f("scoring.strong_alert_min_score", "强告警分", step=1, min=0, max=100),
            _f("scoring.momentum_min_for_a", "A 级动量门槛", step=1, min=0, max=100),
            _f("scoring.bonuses.multi_window", "多窗口加分", step=1, min=0),
            _f("scoring.bonuses.momentum_volume_sync", "动量量价同步加分", step=1, min=0),
            _f(
                "scoring.entry_quality.enabled",
                "入场质量校准",
                type="boolean",
                hint="开启后按锚点重映射：旧~60→高分，旧~100→约60；再微调 RSI/延伸",
            ),
            _f("scoring.entry_quality.rsi_ideal_bonus", "RSI中位微调加分", step=1, min=0, max=20),
            _f("scoring.entry_quality.rsi_hot_penalty", "RSI过热微调压分", step=1, min=-30, max=0),
            _f("scoring.entry_quality.change_1h_penalty", "1h延伸微调压分", step=1, min=-20, max=0),
        ],
    },
    {
        "id": "buy",
        "title": "买入规则",
        "fields": [
            _f(
                "trading.buy_triggers.min_score",
                "最低买入分",
                step=1,
                min=0,
                max=100,
                hint="入场质量校准后优质买点趋近高分，建议≥70",
            ),
            _f("trading.buy_triggers.min_change_1h_pct", "1h 确认最小涨幅 %", step=0.5, min=0),
            _f("trading.buy_triggers.require_1h_confirm", "启用 1h 买入确认", type="boolean"),
            _f(
                "trading.paper.max_open_positions",
                "最大持仓数",
                step=1,
                min=1,
                max=50,
                hint="模拟盘以 paper 段为准；启用 --aggressive 时仍读此项",
            ),
            _f("trading.paper.fixed_usdt", "固定仓位 USDT", step=0.5, min=1),
            _f("trading.paper.initial_balance_usdt", "初始资金 USDT", step=10, min=0, hint="仅影响展示基准，不重置已有余额"),
        ],
    },
    {
        "id": "sell_risk",
        "title": "卖出风控",
        "fields": [
            _f(
                "scoring.sell_risk.take_profit_pct",
                "全仓止盈 %",
                step=1,
                min=1,
                hint="分批止盈优先；此项作兜底全平。设很大则主要靠分批/脉冲",
            ),
            _f(
                "scoring.sell_risk.stop_loss_pct",
                "现货止损兜底 %",
                step=1,
                min=1,
                hint="若已配置盈利管理·现货止损，以盈利管理为准",
            ),
            _f("scoring.sell_risk.trailing_stop_pct", "移动止损回撤 %", step=1, min=1),
            _f(
                "scoring.sell_risk.min_peak_arm_pct",
                "峰值武装移动止损 %",
                step=0.5,
                min=0,
                hint="持仓峰值浮盈达此值后，按峰值价回撤 trailing_stop_pct 即卖",
            ),
            _f("scoring.sell_risk.max_hold_hours", "最长持仓小时", step=1, min=1),
            _f("scoring.sell_risk.hard_rules_override", "硬规则优先", type="boolean"),
            _f("scoring.sell_risk.stagnant_exit.enabled", "僵尸单提前退出", type="boolean"),
            _f(
                "scoring.sell_risk.stagnant_exit.min_hold_hours",
                "僵尸单判定小时",
                step=1,
                min=1,
                hint="持仓满此小时数仍未达最低浮盈则提前平仓",
            ),
            _f(
                "scoring.sell_risk.stagnant_exit.max_pnl_pct",
                "僵尸单最低浮盈 %",
                step=0.5,
                hint="浮盈低于此值视为僵尸单",
            ),
        ],
    },
    {
        "id": "profit_mgmt_spot",
        "title": "盈利管理 · 现货（长线）",
        "hint": "亏小钱赚大钱：止损果断；盈利分批；底仓看均线+形态",
        "fields": [
            _f("trading.profit_management.spot.stop_loss_pct", "现货止损 %", step=0.5, min=1),
            _f("trading.profit_management.spot.take_profit_ladder.enabled", "启用分批止盈", type="boolean"),
            _f("trading.profit_management.spot.spike_scalp.enabled", "短时拉升快盈", type="boolean"),
            _f("trading.profit_management.spot.spike_scalp.long_spike_pct", "拉升阈值 %", step=0.5, min=1),
            _f("trading.profit_management.spot.spike_scalp.close_pct", "快盈平仓比例 %", step=1, min=5, max=100),
            _f(
                "trading.profit_management.spot.core_exit_require_ma_and_pattern",
                "底仓退出需均线+形态",
                type="boolean",
            ),
        ],
    },
    {
        "id": "profit_mgmt_futures",
        "title": "盈利管理 · 合约（短线）",
        "hint": "开仓即止损；脉冲快进快出；可对冲现货（默认关）",
        "fields": [
            _f("trading.futures_paper.max_open_positions", "合约最大持仓数", step=1, min=1, max=50),
            _f("trading.profit_management.futures.stop_loss_pct", "合约止损 %", step=0.5, min=1),
            _f("trading.profit_management.futures.max_hold_hours", "合约最长持仓小时", step=1, min=1),
            _f("trading.profit_management.futures.take_profit_ladder.enabled", "启用分批止盈", type="boolean"),
            _f("trading.profit_management.futures.spike_scalp.enabled", "脉冲快盈", type="boolean"),
            _f("trading.profit_management.futures.spike_scalp.long_spike_pct", "多头拉升阈值 %", step=0.5, min=1),
            _f("trading.profit_management.futures.spike_scalp.short_dump_pct", "空头暴跌阈值 %", step=0.5, min=1),
            _f("trading.profit_management.futures.spike_scalp.rsi_oversold", "空头快盈 RSI 超卖", step=1, min=10, max=50),
            _f("trading.profit_management.futures.spike_scalp.close_pct", "快盈平仓比例 %", step=1, min=5, max=100),
            _f("trading.futures_paper.risk.ma_invalidation.enabled", "均线失效止损", type="boolean"),
            _f(
                "trading.futures_paper.technical.ma.ma25_hold_ma99_long",
                "上升：MA25回踩MA99做多",
                type="boolean",
                hint="上升趋势中 MA25 回踩 MA99 附近且未有效跌破",
            ),
            _f(
                "trading.futures_paper.technical.ma.ma25_reject_ma99_short",
                "下跌：MA25上抽MA99做空",
                type="boolean",
                hint="下跌趋势中 MA25 向上接近 MA99 附近但未有效突破",
            ),
            _f(
                "trading.futures_paper.technical.ma.ma25_ma99_approach_tol_pct",
                "MA25/MA99 接近容差 %",
                step=0.1,
                min=0.2,
                max=5,
            ),
        ],
    },
    {
        "id": "mtf_scalp",
        "title": "多周期 / 快进快出",
        "hint": "4h定趋势、1h找点；急跌锤子反弹、急拉见顶回撤；保住本金优先",
        "fields": [
            _f("trading.mtf.enabled", "启用多周期过滤", type="boolean"),
            _f("trading.mtf.require_htf_align", "结构单须对齐4h趋势", type="boolean"),
            _f("trading.mtf.block_top_long", "禁止顶部做多", type="boolean"),
            _f("trading.mtf.block_bottom_short", "禁止底部开空", type="boolean"),
            _f("trading.scalp_reversal.enabled", "启用急跌/急拉快进快出", type="boolean"),
            _f("trading.scalp_reversal.rebound_long.enabled", "急跌锤子快反弹", type="boolean"),
            _f("trading.scalp_reversal.rebound_long.min_drop_pct", "反弹·最小急跌 %", step=0.5, min=1),
            _f("trading.scalp_reversal.rebound_long.max_hold_hours", "反弹·最长持仓小时", step=1, min=1),
            _f("trading.scalp_reversal.rebound_long.size_mult", "反弹·仓位倍数", step=0.1, min=0.2, max=1),
            _f("trading.scalp_reversal.exhaustion_short.enabled", "急拉见顶快回撤空", type="boolean"),
            _f("trading.scalp_reversal.exhaustion_short.min_rally_pct", "回撤空·最小急拉 %", step=0.5, min=1),
            _f("trading.scalp_reversal.exhaustion_short.max_hold_hours", "回撤空·最长持仓小时", step=1, min=1),
            _f("trading.scalp_reversal.exhaustion_short.size_mult", "回撤空·仓位倍数", step=0.1, min=0.2, max=1),
        ],
    },
    {
        "id": "sector_hedge",
        "title": "板块轮动 / 对冲",
        "fields": [
            _f("trading.profit_management.sector_rotation.enabled", "启用板块加权", type="boolean"),
            _f("trading.profit_management.sector_rotation.score_bonus", "热点板块加分", step=1, min=0, max=30),
            _f("trading.profit_management.sector_rotation.min_avg_change_pct", "热点最小均涨 %", step=0.5, min=0),
            _f("trading.profit_management.hedge.enabled", "现货不确定时合约对冲", type="boolean", hint="默认关闭"),
            _f("trading.profit_management.hedge.min_spot_score", "对冲触发最低现货分", step=1, min=0, max=100),
            _f("trading.profit_management.hedge.max_spot_score", "对冲触发最高现货分", step=1, min=0, max=100),
            _f("trading.profit_management.hedge.futures_margin_usdt", "对冲保证金 USDT", step=1, min=5),
            _f("trading.replace_when_full.enabled", "满仓替换低盈利仓", type="boolean"),
            _f("trading.replace_when_full.min_new_score", "替换所需最低新分", step=1, min=0, max=100),
        ],
    },
    {
        "id": "runtime",
        "title": "运行时 · 巡检",
        "fields": [
            _f("runtime.position_patrol_seconds", "巡检间隔秒", step=1, min=5),
            _f(
                "runtime.buy_alert_kline_interval",
                "买入告警 K 线周期",
                type="select",
                options=[
                    {"value": "15m", "label": "15m"},
                    {"value": "1h", "label": "1h"},
                    {"value": "4h", "label": "4h"},
                ],
            ),
            _f(
                "runtime.sell_alert_kline_interval",
                "卖出告警 K 线周期",
                type="select",
                options=[
                    {"value": "5m", "label": "5m"},
                    {"value": "15m", "label": "15m"},
                    {"value": "1h", "label": "1h"},
                ],
            ),
            _f(
                "runtime.position_patrol_kline_interval",
                "巡检 K 线周期",
                type="select",
                options=[
                    {"value": "5m", "label": "5m"},
                    {"value": "15m", "label": "15m"},
                    {"value": "1h", "label": "1h"},
                    {"value": "4h", "label": "4h"},
                ],
            ),
        ],
    },
    {
        "id": "alerts",
        "title": "告警与共振",
        "fields": [
            _f("alerts.cooldown_minutes", "冷却分钟", step=1, min=0),
            _f("alerts.resonance.enabled", "启用共振", type="boolean"),
            _f("alerts.resonance.window_seconds", "共振窗口秒", step=10, min=30),
            _f("alerts.resonance.bonus_score", "共振加分", step=1, min=0),
        ],
    },
    {
        "id": "patterns",
        "title": "K 线形态 · 分值",
        "fields": [
            _f("scoring.dimensions.technical.patterns.scores.three_white_soldiers", "三白兵加分", step=1),
            _f("scoring.dimensions.technical.patterns.scores.breakout_high", "突破前高加分", step=1),
            _f("scoring.dimensions.technical.patterns.scores.bullish_engulfing", "看涨吞没加分", step=1),
            _f("scoring.dimensions.technical.patterns.scores.hammer", "锤子线加分", step=1),
        ],
    },
    {
        "id": "pattern_params",
        "title": "K 线形态 · 三白兵 / 突破",
        "fields": [
            _f(
                "scoring.dimensions.technical.patterns.params.three_white_soldiers.max_shadow_body_ratio",
                "三白兵 · 影线/实体上限",
                step=0.01,
                min=0.01,
                max=1,
            ),
            _f(
                "scoring.dimensions.technical.patterns.params.three_white_soldiers.max_body_size_ratio",
                "三白兵 · 实体 max/min 上限",
                step=0.1,
                min=1,
                max=5,
            ),
            _f(
                "scoring.dimensions.technical.patterns.params.breakout_high.lookback_bars",
                "突破 · 前高回看根数",
                step=1,
                min=2,
                max=48,
            ),
            _f(
                "scoring.dimensions.technical.patterns.params.breakout_high.min_close_position",
                "突破 · 收盘顶部位置",
                step=0.05,
                min=0.5,
                max=1,
                hint="0.75 表示收盘距 high 不超过 25% 振幅",
            ),
        ],
    },
    {
        "id": "aggressive",
        "title": "妖币激进模式",
        "hint": "仅当 MONITOR_ARGS=--aggressive 或 enabled=true 时覆盖基线配置",
        "fields": [
            _f("aggressive_mode.enabled", "配置文件内启用", type="boolean"),
            _f("aggressive_mode.scoring.alert_min_score", "激进 · 最低告警分", step=1, min=0, max=100),
            _f("aggressive_mode.trading.buy_triggers.min_score", "激进 · 最低买入分", step=1, min=0, max=100),
            _f("aggressive_mode.trading.position_by_level.S", "激进 · S 级仓位比例", step=0.01, min=0, max=1),
            _f("aggressive_mode.trading.position_by_level.A", "激进 · A 级仓位比例", step=0.01, min=0, max=1),
            _f("aggressive_mode.trading.position_by_level.B", "激进 · B 级仓位比例", step=0.01, min=0, max=1),
            _f("aggressive_mode.sell_risk.take_profit_pct", "激进 · 止盈 %", step=1, min=1),
            _f("aggressive_mode.sell_risk.stop_loss_pct", "激进 · 止损 %", step=1, min=1),
            _f("aggressive_mode.sell_risk.trailing_stop_pct", "激进 · 移动止损回撤 %", step=1, min=1),
            _f(
                "aggressive_mode.sell_risk.min_peak_arm_pct",
                "激进 · 峰值武装 %",
                step=0.5,
                min=0,
                hint="峰值浮盈≥此值后启用从峰值回撤止盈",
            ),
        ],
    },
]


def all_schema_keys() -> list[str]:
    keys: list[str] = []
    for group in STRATEGY_CONFIG_GROUPS:
        for field in group["fields"]:
            keys.append(field["key"])
    return keys
