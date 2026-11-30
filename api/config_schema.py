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
        ],
    },
    {
        "id": "buy",
        "title": "买入规则",
        "fields": [
            _f("trading.buy_triggers.min_score", "最低买入分", step=1, min=0, max=100),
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
            _f("scoring.sell_risk.take_profit_pct", "止盈 %", step=1, min=1),
            _f("scoring.sell_risk.stop_loss_pct", "止损 %", step=1, min=1),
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
