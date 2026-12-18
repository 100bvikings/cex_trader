"""策略页可编辑配置项 schema。"""

from __future__ import annotations

from typing import Any, Literal

from core.config_manager import ONLINE_EDITABLE_KEYS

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
    item: dict[str, Any] = {
        "key": key,
        "label": label,
        "type": type,
        "hint": hint,
        "locked": key not in ONLINE_EDITABLE_KEYS,
    }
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
        "id": "open",
        "title": "开仓规则 · 合约",
        "hint": "仅币安 USDT-M；告警跟单与技术开仓均读 futures_paper",
        "fields": [
            _f(
                "trading.futures_paper.open_triggers.long.min_score",
                "多头 · 最低开仓分",
                step=1,
                min=0,
                max=100,
                hint="告警跟多时分数门槛，建议≥85",
            ),
            _f(
                "runtime.buy_alert_kline_interval",
                "买入告警发现周期",
                hint="建议 15m；用于更早发现泵启动",
            ),
            _f(
                "runtime.buy_alert_confirm_interval",
                "买入告警确认周期",
                hint="建议 4h；开仓时禁止该周期明确下跌",
            ),
            _f(
                "trading.futures_paper.open_triggers.long.entry.pullback.enabled",
                "高分追高后回撤开多",
                type="boolean",
                hint="分数够但 RSI/1h 过热时，等短周期回撤再开",
            ),
            _f(
                "trading.futures_paper.open_triggers.long.entry.pullback.min_pullback_pct",
                "回撤开多 · 最小回撤 %",
                step=0.5,
                min=1,
                max=20,
            ),
            _f(
                "trading.futures_paper.open_triggers.long.entry.pullback.cool_rsi_below",
                "回撤开多 · RSI 降温线",
                step=1,
                min=40,
                max=85,
            ),
            _f(
                "trading.futures_paper.open_triggers.short.min_score",
                "空头 · 最低开仓分",
                step=1,
                min=0,
                max=100,
                hint="打分跟空：泵后回撤算出的 short 分门槛，建议≥80",
            ),
            _f(
                "trading.futures_paper.open_triggers.short.min_pump_score",
                "空头 · 记泵峰最低分",
                step=1,
                min=0,
                max=100,
                hint="泵告警≥此分才记入跟空候选峰，建议≥70",
            ),
            _f(
                "trading.futures_paper.open_triggers.short.pullback_pct",
                "空头 · 泵后最小回撤 %",
                step=0.5,
                min=1,
                max=30,
            ),
            _f(
                "trading.futures_paper.technical.min_confluence",
                "技术开仓 · 最低共振分",
                step=0.5,
                min=1,
                max=10,
                hint="1h/4h 结构共振门槛；4.0≈mapped82，建议≥4",
            ),
            _f(
                "trading.futures_paper.technical.min_signal_count",
                "技术开仓 · 最少信号条数",
                step=1,
                min=1,
                max=10,
            ),
            _f(
                "trading.futures_paper.technical.cooldown_minutes",
                "技术开仓 · 同币冷却分钟",
                step=5,
                min=0,
                max=360,
            ),
            _f(
                "trading.futures_paper.technical.min_quote_volume_24h",
                "技术开仓 · 最低24h成交额",
                step=1000000,
                min=0,
            ),
            _f(
                "trading.futures_paper.fixed_margin_usdt",
                "单笔保证金 USDT",
                step=1,
                min=1,
                hint="名义≈保证金×杠杆；受下方名义上下限硬夹",
            ),
            _f(
                "trading.futures_paper.min_notional_usdt",
                "开仓最小名义 USDT（硬性）",
                step=1,
                min=1,
                hint="名义低于此值直接跳过开仓",
            ),
            _f(
                "trading.futures_paper.max_notional_usdt",
                "开仓最大名义 USDT（硬性）",
                step=1,
                min=1,
                hint="名义超过此值下调到上限",
            ),
            _f(
                "trading.futures_paper.default_leverage",
                "默认杠杆",
                step=1,
                min=1,
                max=125,
            ),
            _f(
                "trading.futures_paper.stock_perps.enabled",
                "股票永续开仓",
                type="boolean",
                hint="TradFi 股票/ETF 永续；关闭后行情仍可看，禁止新开仓",
            ),
            _f(
                "trading.futures_paper.stock_perps.min_score",
                "股票永续最低开仓分",
                step=1,
                min=0,
                max=100,
                hint="仅技术结构路径；建议≥85；仓位与数字货币共用总上限",
            ),
            _f(
                "trading.futures_paper.stock_perps.min_quote_volume_24h",
                "股票永续最低24h成交额",
                step=1000000,
                min=0,
            ),
            _f(
                "trading.futures_paper.stock_perps.size_mult",
                "股票永续仓位倍数",
                step=0.05,
                min=0.05,
                max=1,
            ),
            _f(
                "trading.futures_paper.stock_perps.allow_technical",
                "股票允许技术开仓",
                type="boolean",
            ),
            _f(
                "trading.futures_paper.stock_perps.allow_scalp",
                "股票允许 scalp",
                type="boolean",
                hint="默认关：股票波动与加密不同",
            ),
            _f(
                "trading.futures_paper.stock_perps.allow_alert_follow",
                "股票允许泵告警跟多",
                type="boolean",
                hint="默认关",
            ),
        ],
    },
    {
        "id": "signal_sources",
        "title": "信号源",
        "hint": "各信号源健康状态见总览；此处编辑开仓策略",
        "fields": [
            _f(
                "upbit.enabled",
                "Upbit 上币监控",
                type="boolean",
                hint="关闭后不再轮询官网/TG",
            ),
            _f(
                "upbit.open_futures",
                "Upbit · 强制开合约",
                type="boolean",
                hint="开启=上币告警强制开多（跳过打分）；关闭=只告警不开仓",
            ),
            _f(
                "upbit.telegram_alert",
                "Upbit · Telegram 推送",
                type="boolean",
            ),
            _f(
                "upbit.x.enabled",
                "Upbit · TG/X 兜底通道",
                type="boolean",
                hint="官网 CF 403 时靠此通道维持信号",
            ),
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
                "止损兜底 %",
                step=1,
                min=1,
                hint="合约侧以盈利管理·合约止损为准；此项作兜底",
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
        "id": "circuit_breaker",
        "title": "风控 · 账户熔断",
        "hint": "只暂停自动开仓，不平仓、不拦手动开仓；触发时推送 Telegram",
        "fields": [
            _f(
                "trading.circuit_breaker.manual_pause",
                "手动暂停开仓",
                type="boolean",
                hint="紧急刹车：开启后立即停止所有自动开仓，持仓的止损/止盈照常",
            ),
            _f("trading.circuit_breaker.enabled", "启用账户熔断", type="boolean"),
            _f(
                "trading.circuit_breaker.daily_loss_limit_usdt",
                "当日亏损上限 U",
                step=5,
                min=0,
                hint="北京时间当日已实现亏损达到该值，暂停到次日 0 点；0 表示不限",
            ),
            _f(
                "trading.circuit_breaker.max_consecutive_losses",
                "连续亏损仓数",
                step=1,
                min=0,
                max=20,
                hint="连续亏损达到该仓数即暂停；0 表示不限",
            ),
            _f(
                "trading.circuit_breaker.pause_hours",
                "连亏暂停小时",
                step=1,
                min=0,
                max=72,
            ),
            _f(
                "trading.exchange_baseline_usdt",
                "合约初始本金 USDT",
                step=10,
                min=0,
                hint="总览总盈亏基准；Demo 一般为 5000",
            ),
        ],
    },
    {
        "id": "profit_mgmt_futures",
        "title": "盈利管理 · 合约（短线）",
        "hint": "开仓即止损；脉冲快进快出",
        "fields": [
            _f(
                "trading.futures_paper.max_open_positions",
                "合约最大持仓数（数字货币+股票共用）",
                step=1,
                min=1,
                max=50,
                hint="TradFi 股票与加密合约共享此上限，默认 5",
            ),
            _f(
                "trading.profit_management.futures.stop_loss_pct",
                "合约止损 %",
                step=0.5,
                min=0.5,
                hint="配合 stop_loss_basis；roe 时为保证金收益率",
            ),
            _f(
                "trading.profit_management.futures.stop_loss_basis",
                "止损口径",
                hint="roe=按保证金收益÷杠杆换算价格%；price=直接价格%",
            ),
            _f(
                "trading.profit_management.mid_trend.enabled",
                "只吃趋势中段",
                type="boolean",
                hint="拒绝趋势开头与末端开仓",
            ),
            _f(
                "trading.profit_management.futures.breakeven_after_partial.enabled",
                "分批后保本止损",
                type="boolean",
                hint="已触发分批/脉冲后，价格回到成本附近即平剩余",
            ),
            _f(
                "trading.profit_management.futures.breakeven_after_peak.enabled",
                "峰值后保本止损",
                type="boolean",
                hint="未分批时峰值浮盈达标后回到成本附近即平仓",
            ),
            _f(
                "trading.profit_management.futures.breakeven_after_peak.arm_peak_pnl_pct",
                "峰值保本激活浮盈 %",
                step=0.1,
                min=0.5,
                hint="峰值浮盈达到此值后启用保本",
            ),
            _f("trading.profit_management.futures.max_hold_hours", "合约最长持仓小时", step=1, min=1),
            _f(
                "trading.profit_management.futures.take_profit_ladder.enabled",
                "启用分批止盈",
                type="boolean",
                hint="第一档默认约 2% 浮盈减仓，防漏锁利",
            ),
            _f(
                "trading.profit_management.futures.spike_scalp.min_pnl_pct",
                "脉冲快盈最低浮盈 %",
                step=0.5,
                min=0.5,
            ),
            _f(
                "trading.profit_management.futures.spike_scalp.close_pct",
                "脉冲快盈平仓比例 %",
                step=1,
                min=5,
                max=100,
                hint="泵行情早段多锁，建议 50",
            ),
            _f(
                "trading.profit_management.futures.keep_core_pct",
                "底仓保留 %",
                step=1,
                min=0,
                max=50,
                hint="分批后建议保留约 15%",
            ),
            _f(
                "trading.profit_management.futures.trailing_after_partial_pct",
                "分批后移动止盈回撤 %",
                step=0.5,
                min=1,
                max=20,
                hint="已分批后峰值回撤达此值平剩余，默认 5",
            ),
            _f(
                "trading.futures_paper.risk.trailing_stop_pct",
                "合约移动止盈回撤 %",
                step=0.5,
                min=1,
                max=30,
            ),
            _f("trading.profit_management.futures.spike_scalp.enabled", "脉冲快盈", type="boolean"),
            _f("trading.profit_management.futures.spike_scalp.long_spike_pct", "多头拉升阈值 %", step=0.5, min=1),
            _f("trading.profit_management.futures.spike_scalp.short_dump_pct", "空头暴跌阈值 %", step=0.5, min=1),
            _f("trading.profit_management.futures.spike_scalp.rsi_oversold", "空头快盈 RSI 超卖", step=1, min=10, max=50),
            _f(
                "trading.profit_management.futures.stale_entry_exit.enabled",
                "未红时间止损",
                type="boolean",
                hint="开仓后一段时间峰值几乎未红则减仓/平仓",
            ),
            _f(
                "trading.profit_management.futures.stale_entry_exit.max_minutes",
                "未红最长分钟",
                step=5,
                min=10,
                max=180,
            ),
            _f(
                "trading.profit_management.futures.chase_entry.enabled",
                "追高过滤",
                type="boolean",
                hint="泵跟多用真实 15m RSI / 1h 涨幅，过热时降仓或跳过",
            ),
            _f(
                "trading.profit_management.futures.chase_entry.rsi_interval",
                "追高 RSI 周期",
                hint="建议 15m，勿用 4h",
            ),
            _f(
                "trading.profit_management.futures.chase_entry.change_interval",
                "追高涨幅周期",
                hint="建议 1h；计算真实 1 小时涨幅",
            ),
            _f(
                "trading.profit_management.futures.chase_entry.rsi_reduce",
                "追高降仓 RSI",
                step=1,
                min=50,
                max=100,
            ),
            _f(
                "trading.profit_management.futures.chase_entry.rsi_skip",
                "追高跳过 RSI",
                step=1,
                min=50,
                max=100,
            ),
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
        "id": "sector_rotation",
        "title": "板块轮动 / 满仓替换",
        "fields": [
            _f("trading.profit_management.sector_rotation.enabled", "启用板块加权", type="boolean"),
            _f("trading.profit_management.sector_rotation.score_bonus", "热点板块加分", step=1, min=0, max=30),
            _f("trading.profit_management.sector_rotation.min_avg_change_pct", "热点最小均涨 %", step=0.5, min=0),
            _f("trading.replace_when_full.enabled", "满仓替换低盈利仓", type="boolean"),
            _f("trading.replace_when_full.min_new_score", "替换所需最低新分", step=1, min=0, max=100),
            _f(
                "trading.replace_when_full.score_edge",
                "替换分数优势",
                step=1,
                min=0,
                max=50,
                hint="新信号分须 ≥ 被替仓入场分 + 此值",
            ),
            _f(
                "trading.replace_when_full.max_victim_loss_pct",
                "禁止替换的深亏阈值%",
                step=0.1,
                min=-50,
                max=0,
                hint="被替仓浮亏低于此值（如-1.5）则不腾槽；空=关闭",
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
            _f(
                "scoring.dimensions.technical.patterns.scores.three_white_soldiers",
                "三白兵强度",
                step=1,
                min=0,
                hint="绝对值强度；多头告警看涨加分，空头共振用强度作权重",
            ),
            _f(
                "scoring.dimensions.technical.patterns.scores.breakout_high",
                "突破前高强度",
                step=1,
                min=0,
            ),
            _f(
                "scoring.dimensions.technical.patterns.scores.bullish_engulfing",
                "阳包阴强度",
                step=1,
                min=0,
            ),
            _f(
                "scoring.dimensions.technical.patterns.scores.hammer",
                "锤子线强度",
                step=1,
                min=0,
            ),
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
            _f(
                "aggressive_mode.trading.futures_paper.open_triggers.long.min_score",
                "激进 · 多头最低开仓分",
                step=1,
                min=0,
                max=100,
            ),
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


def _editable_first(groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(groups, key=lambda g: sum(f["locked"] for f in g["fields"]) / len(g["fields"]))


STRATEGY_CONFIG_GROUPS = _editable_first(STRATEGY_CONFIG_GROUPS)


def all_schema_keys() -> list[str]:
    keys: list[str] = []
    for group in STRATEGY_CONFIG_GROUPS:
        for field in group["fields"]:
            keys.append(field["key"])
    return keys
