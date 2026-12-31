# 币安妖币爆拉监控系统 — 技术设计文档

> 版本：v1.8  
> 最后更新：2026-08-20  
> 状态：持续迭代  
> 说明：后续设计变更请直接更新本文档。Dashboard 性能优化与 API 拆分见 [§20](#20-dashboard-性能与-api-独立部署v18)；实施步骤见 [`plan.md`](plan.md)。

---

## 目录

1. [项目目标](#1-项目目标)
2. [监控范围](#2-监控范围)
3. [系统架构](#3-系统架构)
4. [数据层](#4-数据层)
5. [检测与评分](#5-检测与评分)
6. [告警体系](#6-告警体系)
7. [卖出检测](#7-卖出检测)
8. [交易执行（模拟盘 / 实盘）](#8-交易执行模拟盘--实盘)
9. [回测引擎](#9-回测引擎)
10. [交易记录与分析](#10-交易记录与分析)
11. [链上数据（外部 API）](#11-链上数据外部-api)
12. [配置结构](#12-配置结构)
13. [模块结构](#13-模块结构)
14. [长期运行](#14-长期运行)
15. [实施 Phase](#15-实施-phase)
16. [验收标准（TUT 案例）](#16-验收标准tut-案例)
17. [决策记录](#17-决策记录)
18. [Dashboard K 线图表](#18-dashboard-k-线图表)
19. [Live 混合策略（1h）](#19-live-混合策略1h)
20. [Dashboard 性能与 API 独立部署（v1.8）](#20-dashboard-性能与-api-独立部署v18)

---

## 1. 项目目标

监控币安 Spot 现货与 USDT-M U 本位合约上的「妖币 / 小币」突然爆拉行情，通过多维度评分产生分级告警，并支持：

- **多交易所（进行中）**：`exchanges/` 抽象 Binance/OKX/Bitget；OKX/Bitget 均支持官方 Demo；Upbit 开仓可多所回退并按 ask 择优
- **回测优先**：用历史数据（如 TUT）验证告警时机与参数，再上线 Live WS
- **本地模拟盘**：告警触发时记录模拟买卖，跟踪 100,000 USDT 初始资金变化
- **实盘预留**：接口预留，默认关闭
- **卖出检测**：持仓退出信号与 Telegram 通知
- **全配置化**：阈值、权重、开关均在 `config.yaml` 调整

---

## 2. 监控范围

| 市场 | 用途 | 模拟/实盘交易 |
|------|------|---------------|
| **Spot 现货** | 监控 + 买卖 | ✅ 唯一交易对象 |
| **USDT-M U 本位** | 仅监控告警 | ❌ 不下单 |
| **COIN-M 币本位** | 不监控 | ❌ |

- Spot 与 USDT-M **分开监控、分开告警**
- **共振告警**合并为一条，但 **模拟盘与实盘均只开 Spot 仓位**
- 不做跨市场合约操作

---

## 3. 系统架构

### 3.1 总体架构

```
┌─────────────────────────────────────────────────────────────┐
│                     DataFeed（可切换）                        │
│   Backtest: Historical Klines    Live: WS + REST（Phase 8）   │
└──────────────────────────┬──────────────────────────────────┘
                           │
┌──────────────────────────▼──────────────────────────────────┐
│              Core（检测 + 六维度评分 — 唯一一套代码）            │
│   RollingWindow │ PumpDetector │ SellDetector │ ScoringEngine │
└──────────────────────────┬──────────────────────────────────┘
                           │
         ┌─────────────────┼─────────────────┐
         ▼                 ▼                 ▼
   AlertManager      PaperExecutor      BacktestReport
         │           (100K USDT)              │
         ▼                 ▼                 ▼
     Telegram          SQLite DB         CSV / 报告
```

### 3.2 设计原则

1. **一套核心逻辑**：检测、评分、买卖判定在回测与 Live 间共用
2. **回测优先**：先实现 Backtest + Paper，再实现 Live WS
3. **配置驱动**：代码中无 magic number
4. **Graceful degrade**：链上 API 不可用则跳过，不阻塞主流程

### 3.3 Live WS 架构（Phase 8，回测完成后再做）

```
Layer 0 — 全市场 Ticker（2 条 WS 连接）
  ├─ Spot:     !miniTicker@arr
  └─ USDT-M:   !ticker@arr

Layer 1 — 按需深度分析
  ├─ REST klines → RSI/MACD/EMA/K 线形态
  ├─ aggTrade（异动 symbol 临时订阅）→ 大单/净流入
  └─ fapi REST → OI/资金费率/多空比（仅评分，不下单）
```

### 3.4 Live 双周期策略（v1.7）

监控、买入、卖出使用 **不同时间周期**，形成「5m 发现 + 1h 确认 + 1h 退出」混合策略：

```
Ticker WS (全市场)
    │
    ▼
5m 预筛 (rolling 1m/5m 涨幅) ──► REST 5m klines ──► PumpDetector + Scoring
    │                                              │
    │                                              ▼
    │                                    告警推送 / alert_log
    │                                              │
    │                              require_1h_confirm? ──no──► (仅告警，不买)
    │                                              │
    │                                             yes
    │                                              ▼
    │                              passes_tf_buy_confirm (1h)
    │                                              │
    │                                             yes
    │                                              ▼
    └──────────────────────────────────► Paper BUY (LISTING_LIVE 豁免)

position_patrol_loop (每 15s)
    │
    ▼
REST 1h klines ──► 更新 peak_price ──► SellDetector (硬规则 TP/SL/Trail/Timeout)
    │
    ▼
Paper SELL + 卖出告警
```

| 环节 | 周期 | 配置键 |
|------|------|--------|
| 异动发现 / 评分告警 | **5m** | `pump.*`、`scoring.*` |
| 模拟买入确认 | **1h** | `trading.buy_triggers.require_1h_confirm` |
| 持仓巡检 / 卖出 | **1h K 线** | `runtime.position_patrol_kline_interval` |
| 巡检扫描频率 | 15s（与 K 线周期无关） | `runtime.position_patrol_seconds` |

### 3.5 部署架构（v1.8 — Web / API / Monitor 三容器）

> **目标**：Dashboard 读请求不再与 WS 巡检、涨幅扫描争抢同一 asyncio 事件循环；Monitor 专注行情与交易。

```
┌──────────────┐     /api/* 代理      ┌──────────────┐
│  Next.js     │ ──────────────────► │  api 服务     │
│  web :3000   │                     │  :8000       │
└──────┬───────┘                     └──────┬───────┘
       │ ws://host:8000/ws/alerts           │ 只读 SQLite + REST
       │ （Phase 2 可改 ws://api:8000）      │ （写操作仍走 monitor 内嵌或 RPC）
       ▼                                    ▼
┌──────────────┐                     ┌──────────────┐
│  浏览器       │                     │  data/       │
└──────────────┘                     │  trades.db   │
                                     └──────▲───────┘
                                            │ WAL 共享
┌──────────────┐                     ┌──────┴───────┐
│  monitor     │ ── 写入 ───────────► │  同上 DB      │
│  :8080 health│                     └──────────────┘
│  WS + 策略   │
└──────────────┘
```

| 容器 | 入口 | 端口 | 职责 |
|------|------|------|------|
| **monitor** | `monitor.py` | 8080 health | WS 行情、检测、模拟盘**写入**、Telegram、市场快照刷新 |
| **api** | `api_server.py`（新建） | 8000 | FastAPI **只读** Dashboard；重计算 `asyncio.to_thread` |
| **web** | Next.js standalone | 3000 | 静态资源 + `/api/*` 反向代理到 **api** 容器 |

**原则：**

1. **语言不换**：Python 后端 + TypeScript 前端；优化加载模式与进程边界，非重写。
2. **SQLite 共享**：`data/trades.db` volume 挂载到 monitor + api；api 侧 `PRAGMA query_only=1`（或只暴露读接口）。
3. **写操作**：平仓、充提、改 config 仍由 monitor 处理（api 代理转发或专用写端点），避免双写冲突。
4. **WebSocket**：短期仍连 monitor/api 的 `/ws/alerts`；event_bus 可经 Redis 或 DB 轮询扩展（Phase 2 可选）。

详细任务拆分与验收见 [`plan.md`](plan.md) Phase 1–4。

---

## 4. 数据层

### 4.1 REST

| 市场 | Base URL | 用途 |
|------|----------|------|
| Spot | `api.binance.com` | klines、ticker、exchangeInfo、depth |
| USDT-M | `fapi.binance.com` | klines、ticker、OI、资金费率、多空比 |

### 4.2 回测数据拉取

- Spot: `GET /api/v3/klines`
- USDT-M: `GET /fapi/v1/klines`
- 单次最多 1500 根，自动分页
- 默认粒度 5m，可配 1m

### 4.3 持久化

```
data/
  trades.db                 # SQLite：交易、持仓、资金、告警
  symbols_snapshot.json     # Spot + USDT-M 交易对快照
  seen_announcements.json     # 已处理公告
  listing_watchlist.json      # 待观察新币
  alert_cooldown.json         # 告警冷却状态
  backtest_reports/           # 回测报告输出
```

---

## 5. 检测与评分

### 5.1 六维度评分体系

泵动力分 `pump_score` (0~100) = Σ (维度得分 × 维度权重) + 加分/惩罚（截断到 0~100）

| 维度 | Spot 默认权重 | USDT-M 默认权重 | 主要数据源 |
|------|---------------|-----------------|------------|
| 1. 动量 Momentum | 0.25 | 0.20 | WS ticker / RollingWindow |
| 2. 量价 Volume-Price | 0.25 | 0.20 | kline taker buy、OBV、量比 |
| 3. 技术 Technical | 0.20 | 0.15 | RSI、MACD、EMA、K 线形态 |
| 4. 筹码/杠杆 Chip & Leverage | 0.10 | 0.25 | aggTrade、depth、fapi、链上 |
| 5. 催化剂 Catalyst | 0.15 | 0.10 | 公告、exchangeInfo diff |
| 6. 资金流入 Flow | 0.05 | 0.10 | aggTrade 大单、排名、净流入 |

**入场质量校准（`scoring.entry_quality`）：** 告警/买入用的 `total` 不再等于「涨得有多猛」。`pump_score` 按锚点重映射为入场质量分（默认约 **60→96、100→58**），再用 RSI / 1h·24h 延伸做有上下限的轻量微调。`details.pump_score` 仍保留旧泵动力便于对照；可用 `entry_quality.enabled: false` 关闭。

**所有权重与子项阈值均在 `config.yaml` 可配置。**

### 5.2 维度 1：动量

| 子项 | 计分 |
|------|------|
| 1m 滚动涨幅 | 刚过阈值给足分，超过 `momentum_peak_ratio` 后衰减（防追高满分） |
| 5m 滚动涨幅 | 同上，最高 30 |
| 15m / 1h K 线涨幅 | 同上，最高 20 |
| 加速度（1m 涨幅 / 5m 均速） | 适中加速 +10；过猛仅给约 30% |

Spot / USDT-M 分开配置阈值（合约默认更高）。

### 5.3 维度 2：量价确认

| 子项 | 计分 |
|------|------|
| 量比（5m vol / 历史均量） | 2x→15，3x→25，5x→35 |
| 价量同向 | 同向 +15，背离 -15 |
| Taker 买入占比（kline 字段） | >55% → +20；<45% → -10 |
| OBV 斜率（近 6 根 5m） | 上升 +15 |
| 24h 成交额跃升 | 最高 +15 |

### 5.4 维度 3：技术形态

**指标子项：**

| 子项 | 得分 |
|------|------|
| RSI(14) 落在理想区（默认 45~65） | +12 |
| RSI ≥ 70（未到惩罚线） | -12 |
| RSI > `penalty_rsi_above`（默认 85） | **-20（扣分，不丢弃）** |
| MACD 金叉（3 根内） | +15 |
| MACD 柱体连续 2 根放大 | +10 |
| RSI 顶背离 | -15 |
| 价 > EMA20 > EMA50 | +15 |
| 价刚突破 EMA20 | +10 |

**K 线形态（插件式，默认启用常用高胜率反转/延续形态）：**

`patterns.scores` 存**强度（正数）**。用法：
- **偏多告警** `score_buy`：看涨 `+强度`，看跌 `-强度`
- **卖出确认** `score_sell`：看跌 `+强度`，看涨 `-0.5×强度`
- **合约多空共振** `FUT_TECH_*`：按 `direction` 分边，权重用 `abs(强度)/10`（空头不因「负数配置」扣分）

| ID | 形态 | 方向 | 典型强度 |
|----|------|------|----------|
| `bullish_engulfing` / `bearish_engulfing` | 阳包阴 / 阴包阳 | 多/空 | 12 / 8 |
| `hammer` / `inverted_hammer` | 锤子 / 倒锤（底部） | 多 | 8 |
| `hanging_man` / `shooting_star` | 上吊 / 流星（顶部） | 空 | 8 / 10 |
| `long_lower_shadow` / `long_upper_shadow` | 长下影 / 长上影 | 多/空 | 8 |
| `piercing_line` / `dark_cloud_cover` | 刺透 / 乌云盖顶 | 多/空 | 12 |
| `morning_star` / `evening_star` | 晨星 / 暮星 | 多/空 | 12 |
| `three_white_soldiers` / `three_black_crows` | 三白兵 / 三乌鸦 | 多/空 | 10 |
| `breakout_high` / `breakdown_low` | 突破前高 / 跌破前低 | 多/空 | 10 |
| `double_bottom` / `double_top` | W 底 / M 顶 | 多/空 | 14 |

各形态检测阈值在 `patterns.params.<pattern_id>` 配置（强度在 `patterns.scores`）。

扩展方式：实现 `PatternDetector` 接口 → 注册到 registry → 在 config `active` 列表启用。

**合约开仓（多空对称）：** `trading.futures_paper.open_triggers` 同时启用 long/short。技术开仓硬规则：

- **做多**：1h/4h 上升趋势中，价格回撤 `MA25` 附近且收盘未跌破 + 看涨 K 线。
- **做空**：下跌趋势中跌破 `MA25` + `7/25/99` 开口扩大 + 看跌 K 线。
- 斐波那契 / RSI / 量能仅作加分过滤；`require_ma_and_pattern: true`。
- 止损：固定止损 + `MA25` 支撑/压力失效（`FUT_MA_INVALIDATION`）果断离场。

### 5.5 维度 4：筹码与杠杆

**Spot：**

| 子项 | 数据源 |
|------|--------|
| 大单占比 | aggTrade（> 阈值 USDT） |
| 买卖盘深度比 | REST depth Top20 |
| 链上 Top100 集中度 | 外部 API（可选） |

**USDT-M：**

| 子项 | 数据源 |
|------|--------|
| 资金费率 | `/fapi/v1/premiumIndex` |
| OI 1h 变化 | `/fapi/v1/openInterest` |
| 全球/大户多空比 | futures data API |
| 轧空识别 | 空头占优 + 价涨 |

### 5.6 维度 5：催化剂

| 子项 | 行为 |
|------|------|
| `LISTING_ANNOUNCE` | **S 级直通**，不检查动量 |
| `LISTING_LIVE` | **S 级直通** |
| 新币开盘 < 4h | 维度内 +35 |
| Launchpad 等关键词 | +15 |
| Spot + USDT-M 共振 | 见 [6.3 共振告警](#63-共振告警) |

### 5.7 维度 6：资金流入

| 子项 | 数据源 |
|------|--------|
| 5m 大单净流入 | aggTrade |
| 成交笔数激增 | aggTrade count |
| 连续 taker 买入 | kline 序列 |
| 24h 涨幅榜 Top N | 全市场 ticker 排序 |

### 5.8 告警等级

| 等级 | 条件 |
|------|------|
| **S** | `LISTING_ANNOUNCE` / `LISTING_LIVE`（固定，不受总分影响） |
| **A** | 入场质量总分 ≥ `strong_alert_min_score`（默认 72） |
| **B** | 入场质量总分 ≥ `alert_min_score`（默认 55） |
| **C** | 总分 < `alert_min_score` → 静默 |

**C 级静默规则：**

- 不推送 Telegram，不打印控制台
- `debug_log_c_level: true` 时写入 `logs/debug/c_signals.log`
- `debug_log_c_level: false` 时完全无输出

**附加规则：**

- 动量维度过低时（< `momentum_min_for_a`），最高只能 B 级
- 惩罚项合计不超过 `max_penalty_points`

---

## 6. 告警体系

### 6.1 告警类型

| 类型 ID | 说明 | 等级 | 模拟买入 |
|---------|------|------|----------|
| `LISTING_ANNOUNCE` | 上币公告（尚未 TRADING） | S | **否** |
| `LISTING_LIVE` | 新 symbol 首次 TRADING | S | **是** |
| `PUMP_SPOT` | 现货爆拉 | A/B/C | 按规则 |
| `PUMP_USDT_M` | U 本位爆拉（仅监控） | A/B/C | **否** |
| `RESONANCE` | Spot + USDT-M 同时爆拉 | A/B | **是（仅 Spot）** |
| `SELL_*` | 各类卖出信号 | A/B | 执行卖出 |

### 6.2 新币 / 公告

**两条独立链路：**

```
公告抓取（EN + CN）→ symbol 尚未 TRADING → LISTING_ANNOUNCE（S 级，不买入）
exchangeInfo diff  → symbol 首次 TRADING  → LISTING_LIVE（S 级，可买入）
```

- 公告轮询间隔可配（默认 3min）
- 关键词中英文可配
- TRADING 后 4h 内启用新币低阈值监控

### 6.3 共振告警

**条件（可配置）：**

- 同一 base asset（如 TUT）
- Spot 与 USDT-M 在 `resonance_window_seconds`（默认 300s）内均触发 PUMP
- 两侧总分均 ≥ `alert_min_score`

**行为：**

- 抑制两条独立 PUMP 告警
- 合并发送一条 `RESONANCE` 告警
- 加分 `resonance_bonus`（默认 15）后重算等级
- **模拟盘与实盘均只开 Spot 仓位，不做合约操作**

### 6.3b Upbit 上币强制开仓

- CMS：`api-manager.upbit.com`（VPS 常被 CF 403；可配 proxy）
- **官方社媒**（默认启用，绕过 CMS）：X `@Official_Upbit`（Bearer/jina）+ Telegram `@upbit_news` 公开页
- 匹配「Market Support / 거래지원 안내」且含 KRW；排除延期/变更/预警
- 括号提取 ticker → 币安现货/合约独立判断；`🇰🇷 [UPBIT]` 告警 + 强制开仓
- 下单前先提交告警，并在 `runtime_state` 记下该公告该币已下单；同一公告同一币最多尝试下单一次，失败重试不会重复下单。同一币种在 `upbit.same_base_dedupe_seconds`（默认 24h）内跨来源也只下单一次
- 同批公告逐条处理，某条出错只重试这一条
- 平仓仍走现有 position patrol / sell_risk

### 6.4 Telegram 推送

- 目前唯一推送渠道
- `telegram.enabled`、`bot_token`、`chat_id` 可配
- **默认只推开仓/平仓**（`notify_trades: true`，`notify_alerts: false`），避免评分信号刷屏
- 若需恢复信号推送：设 `notify_alerts: true`，并按 `notify_levels: [S, A, B]` 过滤（C 不推）
- 开平仓消息含方向、价格、名义/盈亏、单号；信号消息含维度得分明细

**消息示例 — 共振：**

```
🔥 [A][共振][TUT] Spot + USDT-M
总分: 82 (含共振+15)

Spot     动85 量78 技65 筹45 催90 资70  → 78分
USDT-M   动88 量80 技68 杠72 催90 资75  → 81分

📝 [模拟] Spot 买入 500 USDT @ $0.038
Spot $0.185 (+253%) | Perp $0.184 (+260%)  ← 合约仅展示
🔗 Spot链接
```

### 6.5 冷却

- 按 `(market, symbol, alert_type)` 独立冷却
- 持久化到 `data/alert_cooldown.json`，重启不丢失

---

## 7. 卖出检测

### 7.1 触发条件

仅有 **Spot 持仓** 时评估卖出（合约仅监控，无持仓）。

| 类型 ID | 说明 |
|---------|------|
| `SELL_MOMENTUM_FADE` | 动量衰减 |
| `SELL_VOLUME_DIVERGE` | 价量背离 |
| `SELL_RSI_OVERBOUGHT` | RSI 超买拐头 |
| `SELL_MACD_DEATH` | MACD 死叉 |
| `SELL_BEARISH_PATTERN` | 看跌 K 线形态 |
| `SELL_TAKE_PROFIT` | 止盈 |
| `SELL_STOP_LOSS` | 止损 |
| `SELL_TRAILING_STOP` | 移动止损 |
| `SELL_STAGNANT` | 僵尸单提前退出（持仓满 `stagnant_exit.min_hold_hours` 仍未达 `max_pnl_pct` 浮盈） |
| `SELL_FUNDING_EXTREME` | 资金费率过高（参考，Spot 无持仓时忽略） |
| `SELL_TIME_STOP` | 持仓超时 |

### 7.2 硬规则 vs 软信号

**硬规则（`hard_rules_override: true`，触发即卖）：**

- 止盈：`take_profit_pct`（默认 +30%）
- 止损：`stop_loss_pct`（默认 -8%）
- 移动止损：峰值回撤 `trailing_stop_pct`（默认 12%）
- 僵尸单提前退出：`stagnant_exit`（持仓 ≥ `min_hold_hours`（默认 8h）仍未达 `max_pnl_pct`（默认 +1%）浮盈即卖）
- 超时：`max_hold_hours`（默认 48h）

**软信号：** 卖出评分 ≥ 门槛才卖。

### 7.3 持仓巡检（Position Patrol）

Live 进程中独立于买入告警循环，定期扫描所有 **Spot 未平仓**：

| 项 | 说明 |
|----|------|
| 触发 | `monitor.py` → `position_patrol_loop()` |
| 扫描频率 | `runtime.position_patrol_seconds`（默认 **15s**） |
| K 线周期 | `runtime.position_patrol_kline_interval`（默认 **`1h`**） |
| 逻辑 | `core/position_patrol.py` → 拉 K 线 → 更新 `peak_price` → `SellDetector.check()` |
| 卖出执行 | 与买入告警对称：Telegram + DB + `PaperTradingExecutor.on_sell_signal()` |

**1h 巡检（v1.7，2026-08-11 起）：**

- 每 15s 拉取持仓 symbol 的 **1h K 线**（limit 72），用最新已收盘 bar 的 high/close 更新峰值。
- 硬规则（止盈/止损/移动止损/超时）按 **1h 收盘价** 计算盈亏；`interval_minutes=60` 传入 `compute_pump_metrics` 供软卖出评分（激进模式通常 `disable_soft_sell: true`）。
- 相对旧版 **5m 巡检**：减少短周期噪音止损，与 1h 买入确认形成「双 1h」混合策略。

完整策略说明见 [§19 Live 混合策略（1h）](#19-live-混合策略1h)。

### 7.4 卖出 Telegram

```
📉 [卖出][SPOT] TUTUSDT  │  A级  │  卖出分 68

触发: 移动止损 (-12% 自峰值 $0.306)
买入: $0.038 @ 08-06 14:25  →  卖出: $0.185  │  盈亏 +386.8%
持仓: 42h

📝 [模拟] 卖出 500 USDT 名义 @ $0.185
💰 账户余额: 102,340 USDT（初始 100,000）
```

---

## 8. 交易执行（模拟盘 / 实盘）

### 8.1 抽象接口

```python
class TradingExecutor(Protocol):
    mode: str  # "paper" | "live"

    async def on_buy_signal(self, signal: TradeSignal) -> TradeRecord | None
    async def on_sell_signal(self, signal: TradeSignal) -> TradeRecord | None

    def get_balance(self) -> Decimal
    def get_open_positions(self) -> list[Position]
    def get_trade_history(self, ...) -> list[TradeRecord]
```

| 实现 | 状态 |
|------|------|
| `PaperTradingExecutor` | **首期实现** |
| `LiveTradingExecutor` | **预留空壳**，默认 `enabled: false` |
| `NullExecutor` | 仅监控，不交易 |

### 8.2 资金管理规则（已定稿）

| 规则 | 说明 |
|------|------|
| **初始资金** | **100,000 USDT** |
| **不考虑手续费** | 模拟盘不计手续费（`fee_rate: 0`） |
| **买入** | 从 USDT 余额扣除买入金额（如 500 USDT） |
| **卖出** | **最多卖出该笔买入对应的金额**（如买入 500U，卖出名义最大 500U） |
| **资金记录** | 每次买卖后更新余额，写入 `account_snapshots` 表 |
| **仓位** | 同一 symbol 最多 1 个 Spot 开仓（可配） |

**示例：**

```
初始余额: 100,000 USDT
买入 TUT 500 USDT @ 0.038  →  余额 99,500 USDT，持仓 500 USDT 名义
卖出 TUT 500 USDT @ 0.185  →  收回 500 × (0.185/0.038) ≈ 2,434.2 USDT 等值
                              →  余额 99,500 + 2,434.2 = 101,934.2 USDT（简化：按数量×卖价入账）
```

> 实现细节：持仓记录 `entry_cost_usdt`（买入花费的 USDT），卖出时按持仓数量全平或按 `entry_cost_usdt` 等值计算盈亏，**卖出名义不超过 `entry_cost_usdt` 对应的 token 数量**。

### 8.3 买入触发规则

```yaml
trading:
  buy_triggers:
    alert_levels: [S, A]           # B 级不自动买（除非单独配）
    alert_types:
      - LISTING_LIVE               # ✅ 买
      # LISTING_ANNOUNCE           # ❌ 不买
      - PUMP_SPOT                  # ✅ 买
      - RESONANCE                  # ✅ 仅 Spot
      # PUMP_USDT_M                # ❌ 不买
    min_score: 72                   # 入场质量校准后优质买点趋近高分
    s_grade_always_buy: true        # 仅适用于 LISTING_LIVE（非 ANNOUNCE）
    require_1h_confirm: true        # v1.7：PUMP/RESONANCE 需 1h 确认才模拟买入
    min_change_1h_pct: 5.0          # 或 kline_1h 窗口触发（见 pump_detector）
```

**1h 买入确认（v1.7）：**

告警仍由 **5m** 滚动/K 线触发；模拟盘买入在 §8.3 基础规则之上，对 `PUMP_SPOT` / `RESONANCE` 额外调用 `passes_tf_buy_confirm()`：

1. `kline_1h` ∈ `metrics.triggered_windows`（1h 涨幅 + 量比达 pump 阈值）；**或**
2. `metrics.change_1h_pct >= min_change_1h_pct`（默认 5%）。

| 告警类型 | 1h 确认 |
|----------|---------|
| `PUMP_SPOT` | ✅ 需要 |
| `RESONANCE` | ✅ 需要 |
| `LISTING_LIVE` | ❌ 豁免（新币无 1h 历史） |
| `LISTING_ANNOUNCE` | ❌ 不买入 |

未通过时：告警照常发出，日志 `Skip paper buy …: no 1h confirm`，不写 `trades` 买入记录。

### 8.4 仓位 sizing

```yaml
trading:
  paper:
    initial_balance_usdt: 100000
    position_size_mode: "fixed_usdt"
    fixed_usdt: 500                 # 每笔 500 USDT
    max_open_positions: 10
    max_position_per_symbol: 1
    fee_rate: 0                     # 不考虑手续费
```

### 8.5 实盘预留

```yaml
trading:
  live:
    enabled: false
    api_key: ""
    api_secret: ""
    spot_enabled: false             # 与模拟盘一致：仅 Spot
    usdt_m_enabled: false           # 合约不下单
    require_env_confirm: "LIVE_TRADING_CONFIRM=YES"
```

- API Key 不进 git
- 独立 `live/` 模块，与 paper 隔离
- 风控：余额检查、单笔上限、symbol 白名单

---

## 9. 回测引擎

### 9.1 优先级

**回测优先于 Live WS。** 实施顺序先 Backtest + Paper，验证通过后再接 Live WebSocket。

### 9.2 工作流

```
拉取历史 klines（分页）
  → Candle Replay 逐根推进
  → 调用同一 ScoringEngine + SellDetector
  → PaperTradingExecutor 模拟买卖
  → 生成报告（告警时机、资金曲线、胜率）
  → 参数 sweep 调优
```

### 9.3 命令（概念）

```bash
# 单次回测
python -m backtest run \
  --symbol TUTUSDT \
  --market spot \
  --start 2026-08-01 \
  --end 2026-08-09 \
  --config config.yaml

# 参数扫描
python -m backtest sweep \
  --symbol TUTUSDT \
  --start 2026-08-01 --end 2026-08-09 \
  --optimize win_rate
```

### 9.4 报告内容

| 输出 | 说明 |
|------|------|
| 告警列表 | 时间、类型、价格、评分、等级 |
| 模拟交易 | 买/卖、盈亏、持仓时长 |
| 资金曲线 | 100,000 USDT 起始余额变化 |
| Forward return | 信号后 5m / 1h / 4h / 24h 涨跌幅 |
| 胜率 / 最大回撤 | 策略合理性评估 |
| 参数建议 | sweep 最优组合 |

### 9.5 参数扫描

```yaml
backtest:
  sweep:
    enabled: false
    param_grid:
      pump.spot.rolling_5m.min_price_change_pct: [6, 8, 10, 12]
      scoring.alert_min_score: [40, 50, 60]
    optimize_for: "win_rate"   # win_rate | total_pnl | sharpe
```

### 9.6 告警日回放（`scripts/alert_day_replay.py`）

用 **当日已入库告警** 重放买卖，对比不同巡检/确认周期，无需重跑 Live。

**输入：** `data/trades.db` 中指定 UTC 日的 `alert_log`  
**预拉 K 线：** 各 symbol 的 5m（动量/确认）及可选 1h/4h（巡检）

| 方案 | 买入过滤 | 持仓巡检 | 说明 |
|------|----------|----------|------|
| 基线 | 无 | 5m | 旧 Live 逻辑 |
| **1h 混合** | 1h 确认 | 1h | **当前 Live 采用** |
| 4h 混合 | 4h 确认 | 4h | 止损过慢，不采用 |

**2026-08-10 UTC 回放结果（妖币激进模式，初始约 1500 U）：**

| 方案 | 收益率 | 期末余额 | vs 基线 |
|------|--------|----------|---------|
| 基线（5m） | ~−7.8% | ~1,383 U | — |
| **1h 混合** | ~−6.3% | ~1,405 U | **+~22 U** |
| 4h 混合 | ~−12.3% | ~1,315 U | ~−68 U |

4h 劣于基线的典型原因：1h 已触止损的仓位，4h 巡检延迟平仓（如 MUBARAK −18% → −27%）。

**命令：**

```bash
docker compose run --rm monitor sh -c \
  "cd /app && PYTHONPATH=/app python scripts/alert_day_replay.py --day 2026-08-10"
```

共享函数 `passes_tf_buy_confirm()`（`core/pump_detector.py`）与 Live `monitor.py` 买入门控一致。

---

---

## 10. 交易记录与分析

### 10.1 SQLite Schema

**`account_snapshots`** — 资金变化

| 字段 | 说明 |
|------|------|
| id | 自增 |
| timestamp | 记录时间 |
| balance_usdt | 当前 USDT 余额 |
| event | buy / sell / init |
| trade_id | 关联交易 |

**`trade_records`**

| 字段 | 说明 |
|------|------|
| id | 自增 |
| mode | paper / live / backtest |
| symbol | TUTUSDT |
| market | spot（买卖仅 spot） |
| side | buy / sell |
| price | 成交价 |
| quantity | token 数量 |
| cost_usdt | 买入花费 / 卖出收回 USDT |
| alert_type | 触发告警类型 |
| alert_level | S/A/B |
| score | 总分 |
| score_breakdown | JSON 六维度 |
| signal_time | 信号时间 |
| position_id | 关联持仓 |
| pnl_usdt | 卖出盈亏 |
| pnl_pct | 卖出盈亏 % |

**`positions`**

| 字段 | 说明 |
|------|------|
| id | position_id |
| symbol | |
| entry_price | |
| entry_cost_usdt | 买入花费 USDT（卖出上限依据） |
| quantity | |
| peak_price | 移动止损 |
| status | open / closed |
| entry_time / exit_time | |

**`alert_log`** — 全量告警（含 C 级，可配置）

### 10.2 分析 CLI

```bash
python -m analysis summary --mode paper --days 30
python -m analysis trades --symbol TUTUSDT
python -m analysis alert_conversion
python -m analysis balance_curve    # 100K 资金曲线
```

---

## 11. 链上数据（外部 API）

### 11.1 Provider 抽象

```yaml
onchain:
  enabled: false
  provider: "the_graph"             # the_graph | custom
  timeout_seconds: 10
  cache_ttl_seconds: 3600

  the_graph:
    endpoint: ""
    api_key: ""
    queries:
      holder_concentration: |
        # GraphQL 模板

  custom:
    base_url: ""
    endpoints:
      holder_concentration: "/api/v1/holders/{symbol}"

  scoring:
    top100_pct_above_90: -15
    top100_pct_above_95: -25
```

- `OnChainProvider` 接口：`fetch_holder_stats(symbol) -> HolderStats | None`
- 内置 `TheGraphProvider`、`CustomHttpProvider`
- 不可用则跳过，不扣分不阻塞

---

## 12. 配置结构

```yaml
binance:              # REST 限流、URL
markets:              # spot / usdt_m 开关
websocket:            # 重连、降级（Phase 8）
filters:              # spot / usdt_m 分开，默认全量
pump:                 # spot / usdt_m 爆拉阈值
listing:              # 公告 EN+ZH、新币策略
indicators:           # RSI/MACD/EMA
scoring:              # 六维度权重 + 子项 + 等级
  weights: { spot, usdt_m }
  dimensions: { momentum, volume_price, technical, chip_leverage, catalyst, flow }
  sell: { ... }
  sell_risk: { ... }
alerts:               # 冷却、共振、C 级 debug
backtest:             # 回测参数、sweep
trading:              # paper / live
onchain:              # The Graph / custom
telegram:             # 推送
runtime:              # 日志、health、持久化、持仓巡检
  position_patrol_seconds: 15
  position_patrol_kline_interval: "1h"
analysis:             # DB 路径
```

**原则：所有阈值均可配置，代码无 hardcode。**

---

## 13. 模块结构

```
money/
├── design.md                       # 本文档
├── plan.md                         # Phase 11 实施计划（Dashboard 性能 + API 拆分）
├── config.yaml
├── monitor.py                      # Live 入口（Phase 8）
├── binance/
│   ├── rest_client.py              # spot + fapi REST
│   └── ws_client.py                # 双 WS（Phase 8）
├── core/
│   ├── symbol_registry.py
│   ├── listing_detector.py
│   ├── rolling_window.py
│   ├── pump_detector.py            # passes_tf_buy_confirm / interval_to_minutes
│   ├── position_patrol.py          # 持仓巡检（1h K 线）
│   ├── sell_detector.py
│   ├── indicators.py
│   ├── patterns/
│   │   ├── base.py                 # PatternDetector 接口
│   │   ├── registry.py
│   │   └── builtin.py              # K 线形态插件（18+）
│   ├── scoring/
│   │   ├── engine.py
│   │   ├── momentum.py
│   │   ├── volume_price.py
│   │   ├── technical.py
│   │   ├── chip_leverage.py
│   │   ├── catalyst.py
│   │   └── flow.py
│   ├── resonance.py
│   └── alert_manager.py
├── trading/
│   ├── executor.py                 # 抽象基类
│   ├── paper.py                    # 100K USDT 模拟盘
│   ├── live.py                     # 预留
│   ├── position_manager.py
│   └── models.py
├── backtest/
│   ├── runner.py
│   ├── data_loader.py
│   ├── replay_feed.py
│   ├── report.py
│   └── sweep.py
├── scripts/
│   └── alert_day_replay.py         # 告警日回放（基线 vs 1h/4h 混合）
├── analysis/
│   ├── db.py
│   └── cli.py
├── onchain/
│   ├── provider.py
│   ├── the_graph.py
│   └── custom_http.py
├── notifier/
│   └── telegram.py
├── runtime/
│   ├── health_server.py
│   └── persistence.py
├── api/                              # FastAPI（Dashboard）
│   ├── app.py                        # create_app、路由
│   ├── portfolio.py / market_quotes.py / chart_analysis.py …
│   └── bootstrap.py                  # （v1.8）合并首屏接口
├── api_server.py                     # （v1.8）独立 API 进程入口
├── web/                              # Next.js Dashboard
│   └── src/app/api/[...path]/route.ts  # 浏览器 → api 容器代理
├── docker-compose.yml                # monitor + api + web
├── Dockerfile                        # monitor 镜像
├── Dockerfile.api                    # （v1.8）api 镜像（可复用同一 Dockerfile + CMD）
├── deploy/
│   ├── entrypoint.sh
│   └── monitor.service
├── data/
└── logs/
```

---

## 14. 长期运行

| 项 | 方案 |
|----|------|
| 进程 | monitor：单进程 asyncio；api：独立 uvicorn（v1.8） |
| 部署 | **docker-compose**：`monitor` + `api` + `web`（见 §3.5） |
| 健康检查 | monitor `GET :8080/health`；api `GET :8000/api/health` |
| 日志 | `logs/monitor.log`；api 走 stdout；C 级 `logs/debug/c_signals.log` |
| 退出 | SIGTERM → 写快照 → 关闭 |
| 持仓巡检 | `position_patrol_loop`，默认每 **15s** 扫未平仓，K 线周期 **1h**（见 §7.3、§19） |
| 代码部署 | 业务代码在 Docker 镜像内；改 monitor/api 需 `docker compose build` |
| Dashboard 代理 | web 容器 `API_INTERNAL_URL=http://api:8000` |

---

## 15. 实施 Phase

| Phase | 内容 | 优先级 |
|-------|------|--------|
| **1** | 配置骨架 + REST data loader + SQLite schema | 高 |
| **2** | 六维度 ScoringEngine（动量、量价、技术+6 形态） | 高 |
| **3** | PaperTradingExecutor（100K USDT、买卖、资金记录） | 高 |
| **4** | 回测引擎 + TUT 案例 + 报告 + sweep | **最高（回测优先）** |
| **5** | 卖出检测 + 卖出告警 + 止盈止损 | 高 |
| **6** | 新币/公告（EN+ZH）+ S 级逻辑 | 中 |
| **7** | analysis CLI + 资金曲线 + 告警转化率 | 中 |
| **8** | Live WS（双 WS + aggTrade + 共振）+ Telegram live | 中 |
| **9** | fapi 杠杆维度 + OnChain Provider 骨架 | 低 |
| **10** | LiveTradingExecutor 空壳 + systemd/docker | 低 |
| **11** | Dashboard 性能优化 + API 独立部署（v1.8） | **高** |

> Phase 1–5 完成后即可对 TUT 做完整回测验证；Phase 8 再接 Live。Phase 11 细则见 [§20](#20-dashboard-性能与-api-独立部署v18) 与 [`plan.md`](plan.md)。

### 实施进度（2026-08-20 更新）

| Phase | 内容 | 状态 |
|-------|------|------|
| **1** | 配置骨架 + REST + SQLite | ✅ 完成 |
| **2** | 六维度 ScoringEngine + 6 K 线形态 | ✅ 完成 |
| **3** | PaperTradingExecutor（100K、资金记录） | ✅ 完成 |
| **4** | 回测引擎 + sweep + `--aggressive` 妖币模式 | ✅ 完成 |
| **5** | 卖出检测 + 止盈/止损/移动止损 | ✅ 完成 |
| **6** | 新币/公告 EN+ZH + S 级 + symbol diff | ✅ 完成 |
| **7** | analysis CLI（summary/trades/balance_curve/alert_conversion） | ✅ 完成 |
| **8** | Live WS + rolling_window + 共振 + monitor.py | ✅ 完成 |
| **9** | fapi 杠杆评分 + OnChain Provider 骨架 | ✅ 完成 |
| **10** | Live 空壳 + systemd + docker-compose | ✅ 完成 |
| **11** | Dashboard 性能 + API 独立部署 | ✅ 完成（Phase 1–4） |

**额外已实现（设计后追加）：**
- `aggressive_mode` 妖币激进模式（75~85% 仓位、移动止损、B 级买入）
- `stop_buy_after_win` 大赢后停止再入场（≥200% 锁定）
- TUT 妖币回测验证：**+602%**（7 天，2026-08-03~10）

---

## 16. 验收标准（TUT 案例）

使用 TUTUSDT Spot 2026-08-01 ~ 2026-08-09 历史数据：

| 检查项 | 期望 |
|--------|------|
| LISTING_LIVE / 早期 pump | S/A 级在 **0.038~0.055** 附近有买入告警 |
| LISTING_ANNOUNCE | S 级告警，**不触发模拟买入** |
| 极端 RSI（>92） | 仍可告警（扣分不丢弃） |
| 顶部区域 | 卖出检测在 **0.25~0.30** 触发止盈/移动止损 |
| C 级 | 静默，模拟盘不买入 |
| 共振 | 合并一条告警，**仅 Spot 模拟买入** |
| 资金 | 从 100,000 USDT 起，每笔 500U，余额变化正确 |
| 卖出上限 | 买入 500U，卖出名义不超过该笔 token 价值 |
| 参数可调 | 修改 config 后重跑，结果应变化 |

---

## 17. 决策记录

| 日期 | 决策 |
|------|------|
| 2026-08-09 | 监控 Spot + USDT-M，分开告警；不监控币本位 |
| 2026-08-09 | C 级静默，debug 日志可配置 |
| 2026-08-09 | 仅 Telegram 推送 |
| 2026-08-09 | Spot / USDT-M 阈值分开配置 |
| 2026-08-09 | 公告 S 级；TRADING 算新币；未开盘先推公告 |
| 2026-08-09 | 六维度评分，权重可配置 |
| 2026-08-09 | 公告/开盘一律 S 级，无动量门槛 |
| 2026-08-09 | 共振合并一条告警 |
| 2026-08-09 | 链上预留 The Graph；K 线 6 种+插件 |
| 2026-08-09 | **初始资金 100,000 USDT，记录资金变化** |
| 2026-08-09 | **买入 500U，卖出最大 500U 名义，不计手续费** |
| 2026-08-09 | **LISTING_ANNOUNCE 不买入** |
| 2026-08-09 | **共振 / 模拟 / 实盘均只开 Spot，不做合约** |
| 2026-08-09 | **回测优先，先回测再 Live WS** |
| 2026-08-09 | 设计文档输出至 `design.md` |
| 2026-08-11 | **Live 混合策略：1h 确认买入 + 1h 持仓巡检**（日回放 2026-08-10：1h 期末 +~22 U vs 5m 基线，4h −~68 U） |
| 2026-08-11 | 告警与买入解耦：5m 仍触发告警，仅 `PUMP_SPOT`/`RESONANCE` 模拟买入需 1h 确认；`LISTING_LIVE` 豁免 |
| 2026-08-11 | 新增 `passes_tf_buy_confirm()`、`runtime.position_patrol_kline_interval`；完整规格见 §19 |
| 2026-08-20 | **Dashboard 性能专项**：首屏 CSR 瀑布 + monitor/API 同进程争抢是主要瓶颈；**不换语言**，拆 api 容器 + 前端/后端八项优化，见 §20、`plan.md` |
| 2026-08-20 | **API 独立服务**：FastAPI 从 monitor 进程剥离为 `api` 容器；SQLite 共享只读；写操作仍由 monitor 处理 |
| 2026-08-20 | **行情 SQL 真分页**：`market/quotes` 禁止全表拉取后在 Python 排序 |
| 2026-08-20 | **`max_hold_hours` 收紧为 24h**（基础 + aggressive `sell_risk`） |
| 2026-11-30 | **移除评分 ≥90 买入豁免**（`confirm_1h_exempt_min_score` / `rsi_exempt_min_score`）与 `exclude_score_ranges`：实盘归因（08-22~11-29，1,280 笔）显示 90+ 分豁免单止损率 33.6%（其余 15.3%），贡献净亏损的 72% |
| 2026-11-30 | **新增 `SELL_STAGNANT` 僵尸单提前退出**：45% 交易以时间止损离场（均 -2.09%，合计 -850U），亏损单持仓中位 16h=上限；持仓 ≥8h 未达 +1% 浮盈即平仓 |
| 2026-11-30 | **巡检峰值改用已收盘 bar**：不再用形成中 1h bar 的盘中 wick 更新 `peak_price`（修正与 §7.3 设计不符的实现）；入场前的 bar 亦不计入峰值 |
| 2026-11-30 | **`three_white_soldiers` 分值 50 → 10**：与其他形态同量级，消除单一形态打满 technical 维度的过拟合残留 |
| 2026-12-01 | **入场质量评分**：`pump_score` 按锚点重映射（约 60→96、100→58），动量极端衰减；买入门槛默认 `min_score: 72` |

---

## 附录 A：Telegram 消息模板

### S 级 — 上币公告（不买入）

```
📢 [S][上币公告][SPOT] XXXUSDT
标题: Binance Will List XXX
状态: 待开盘 | 已加入监控
🔗 公告链接
```

### S 级 — 新币开盘（可买入）

```
🆕 [S][新币开盘][SPOT] XXXUSDT
首次 TRADING | 新币低阈值监控 4h
📝 [模拟] 买入 500 USDT @ $0.052
💰 余额: 99,500 USDT
🔗 交易链接
```

### 共振（仅 Spot 买入）

```
🔥 [A][共振][TUT] Spot + USDT-M
总分: 82 (含共振+15)
📝 [模拟] Spot 买入 500 USDT @ $0.038
💰 余额: 99,500 USDT
...
```

### 普通买入

```
🚀 [A][5m爆拉][SPOT] TUTUSDT  总分 78
动85 量78 技65 筹45 催90 资72
📝 [模拟] 买入 500 USDT @ $0.038
💰 余额: 99,500 USDT
```

### 卖出

```
📉 [卖出][SPOT] TUTUSDT  卖出分 68
触发: 移动止损 (-12% 自峰值 $0.306)
买入 $0.038 → 卖出 $0.185 | 盈亏 +386.8%
📝 [模拟] 卖出（名义 500 USDT 对应仓位）
💰 余额: 101,934 USDT
```

---

## 附录 B：K 线形态扩展指南

1. 在 `core/patterns/` 下新建文件，实现 `PatternDetector` 接口
2. 在 `registry.py` 注册 `pattern_id`
3. 在 `config.yaml` 的 `scoring.dimensions.technical.patterns.active` 添加 ID
4. 在 `scoring.dimensions.technical.patterns.scores` 配置分值
5. 若有数值阈值，在 `patterns.params.<pattern_id>` 配置（见 §5.4 表格）

无需修改核心检测逻辑。

---

## 18. Dashboard K 线图表

> 币种详情页 `/symbol/{SYMBOL}` — 告警评分的可视化载体，指标计算与 Live/回测 **共用后端**。

### 18.1 设计目标

| 目标 | 说明 |
|------|------|
| **评分可验证** | 用户看到告警分数时，能在同一页面看到对应 RSI、EMA、MACD、形态、动量 |
| **计算同源** | 前端不重复实现指标；`/api/chart/{symbol}` 调用 `core/indicators`、`core/patterns`、`compute_pump_metrics` |
| **双周期分离** | K 线展示周期（1m/5m/15m/1h）与动量评分周期（固定 5m）解耦 |

### 18.2 API：`GET /api/chart/{symbol}`

**参数：** `interval`（K 线周期，默认 5m）、`market`（spot）、`limit`（默认 200）

**数据源：**

| 数据 | 来源 |
|------|------|
| OHLCV | Binance REST klines（按 `interval`） |
| 动量面板 | **独立拉取 5m × 72 根**，`compute_pump_metrics(..., interval_minutes=5)` |
| 告警标记 | `alert_log` 最近 30 条 |
| 买卖标记 | `trade_records` 最近 50 条（含 `order_no`） |

**响应结构：**

```yaml
display_interval: "15m"          # 当前 K 线周期
klines / volume / ema20 / ema50 / rsi
macd:
  line / signal / histogram
  markers: []                      # 金叉/死叉（MACD 柱体穿零）
momentum:                          # 始终来自 5m
  change_1m_pct / change_5m_pct / change_15m_pct / change_1h_pct
  volume_ratio_5m / triggered_windows
  source_interval: "5m"
markers: []                        # 主图合并标记（见 18.3）
```

### 18.3 图表分层（前端 lightweight-charts）

```
┌─────────────────────────────────────────────┐
│ 动量面板（固定 5m：1m/5m/15m/1h 涨幅 + 量比）    │
├─────────────────────────────────────────────┤
│ 主图：蜡烛 + EMA20/50 + 成交量柱              │
│   标记：告警▲ 买入▲ 卖出▼ 形态○              │
├─────────────────────────────────────────────┤
│ RSI 副图（14），参考线 70 / 92（超买扣分线）    │
├─────────────────────────────────────────────┤
│ MACD 副图：柱体 + DIF + DEA，金叉/死叉 ○      │
└─────────────────────────────────────────────┘
```

三图 **时间轴联动缩放**；切换 1m/15m/1h 仅影响主图 K 线，动量面板不变。

### 18.4 标记规则

| 类型 | 位置 | 颜色/形状 | 文本 | 后端函数 |
|------|------|-----------|------|----------|
| 告警 S/A/B | belowBar | 黄/绿/灰 ▲ | `A 72` | `_alert_markers` |
| 买入 | belowBar | 青绿 ▲ | 流水单号缩写 | `_trade_markers` |
| 卖出 | aboveBar | 红 ▼ | 流水单号缩写 | `_trade_markers` |
| K 线形态 | bull below / bear above | 蓝/红 ○ | 阳吞/锤子/突破… | `_pattern_markers`（滑动窗口逐根扫描） |
| MACD 金叉 | belowBar（MACD 图） | 绿 ○ | 金叉 | `_macd_cross_markers` |
| MACD 死叉 | aboveBar（MACD 图） | 红 ○ | 死叉 | `_macd_cross_markers` |

形态检测与评分一致：对每根 K 线取 `candles[:i+1]`，调用 `detect_patterns(active, scores)`，配置来自 `config.yaml`。

### 18.5 告警卡片联动（优先级 5）

- 币种页「告警历史」卡片支持 **点击定位**
- 解析 `signal_time` → Unix 秒 → `SymbolChart.focusTime`
- 主图 `setVisibleRange(focusTime ± pad)` 滚动到告警时刻
- 选中卡片高亮 `ring-bn-yellow`

其他页面（如 `/alerts`）仍跳转 `/symbol/{SYMBOL}`；仅在币种页内启用 `onFocus` 免跳转。

### 18.6 模块路径

| 模块 | 职责 |
|------|------|
| `api/chart_analysis.py` | 组装 chart payload、标记生成、5m 动量 |
| `web/src/components/SymbolChart.tsx` | 三图渲染、联动、focusTime |
| `web/src/app/symbol/[symbol]/page.tsx` | 周期切换、告警定位状态 |
| `core/indicators.py` | EMA / RSI / MACD |
| `core/patterns/builtin.py` | K 线形态插件（含乌云盖顶/M顶/锤子等） |

### 18.7 后续可扩展

- 链上筹码叠加（The Graph 接入后）
- 合约 OI / 资金费率副图（USDT-M 币种页）
- 回测模式：同一 chart 组件回放历史告警序列

---

## 19. Live 混合策略（1h）

> **生效日期：** 2026-08-11  
> **状态：** 当前 Live 默认策略（`MONITOR_ARGS=--aggressive` 时叠加妖币参数，1h 逻辑不变）

### 19.1 动机

5m 监控能较早发现异动，但直接 5m 买入/5m 巡检易受短周期噪音影响（假突破、毛刺止损）。  
在 2026-08-10 UTC 告警日回放中对比三种方案后，选定 **1h 混合** 上线 Live；**4h** 因止损响应过慢明确不采用。

### 19.2 策略总览

| 环节 | 周期 | 行为 |
|------|------|------|
| 监控预筛 | Ticker 滚动 1m/5m | 涨幅未达阈值则跳过 REST |
| 异动检测 / 评分 | **5m K 线** | `has_pump_trigger` → 六维度评分 → 告警 |
| 模拟买入 | **1h 确认** | 告警后额外门控，见 §19.3 |
| 持仓巡检 | **1h K 线** | 每 15s 扫描，硬规则卖出，见 §19.4 |

架构流程图见 [§3.4](#34-live-双周期策略v17)。

### 19.3 买入 — 1h 确认

**实现：** `monitor.py` → `_analyze_symbol()`，在 `paper.on_buy_signal()` 前调用  
`passes_tf_buy_confirm(metrics, buy_triggers, "1h")`（`core/pump_detector.py`）。

**确认条件（满足其一）：**

1. `kline_1h` ∈ `metrics.triggered_windows`（1h 涨幅 + 量比同时达 `pump` 阈值）；或
2. `metrics.change_1h_pct >= min_change_1h_pct`（默认 **5%**）。

`change_1h_pct` 由 **5m K 线** 最近 12 根推算（与告警同源），非单独拉 1h REST。

**告警类型与是否需 1h 确认：**

| 告警类型 | 模拟买入 | 1h 确认 |
|----------|----------|---------|
| `PUMP_SPOT` | ✅ | ✅ 需要 |
| `RESONANCE` | ✅ | ✅ 需要 |
| `LISTING_LIVE` | ✅ | ❌ 豁免（新币无可靠 1h 历史） |
| `LISTING_ANNOUNCE` | ❌ | — |
| `PUMP_USDT_M` | ❌ | — |

**未通过确认时：**

- 告警仍推送 Telegram、写入 `alert_log`
- 日志：`Skip paper buy {symbol}: no 1h confirm (chg_1h=…%)`
- 不写入 `trade_records` 买入记录

**配置（`config.yaml`）：**

```yaml
trading:
  buy_triggers:
    require_1h_confirm: true
    min_change_1h_pct: 5.0
```

`aggressive_mode.trading.buy_triggers` 中同样包含上述项（`apply_aggressive_mode` 深合并）。

**关闭 1h 确认：** 设 `require_1h_confirm: false` 即恢复「告警即买」（旧行为）。

### 19.4 持仓巡检 — 1h K 线

**实现：** `core/position_patrol.py` → `evaluate_open_positions()`

| 项 | 值 |
|----|-----|
| 循环 | `monitor.py` → `position_patrol_loop()` |
| 扫描间隔 | `runtime.position_patrol_seconds`（默认 **15s**） |
| K 线 | `runtime.position_patrol_kline_interval`（默认 **`1h`**，limit 72） |
| 峰值更新 | 最新 bar 的 `max(high, close)` |
| 卖出判定 | `SellDetector.check(..., interval_minutes=60)` |

妖币激进模式通常 `disable_soft_sell: true`，巡检主要触发 **硬规则**：

- `SELL_TAKE_PROFIT` — `take_profit_pct`（如 30%）
- `SELL_STOP_LOSS` — `stop_loss_pct`（如 15%）
- `SELL_TRAILING_STOP` — 峰值回撤 `trailing_stop_pct`（如 15%），且 `pnl >= min_trail_profit_pct`
- `SELL_TIME_STOP` — `max_hold_hours`

硬规则按 **1h 收盘价** 计算盈亏；15s 扫描仅重复读取同一根未收盘 1h bar，直至下一根 1h 收盘更新。

**配置：**

```yaml
runtime:
  position_patrol_seconds: 15
  position_patrol_kline_interval: "1h"
```

### 19.5 核心 API

```python
# core/pump_detector.py
def passes_tf_buy_confirm(
    metrics: PumpMetrics,
    buy_triggers: dict[str, Any],
    tf: str = "1h",
) -> bool: ...

def interval_to_minutes(interval: str) -> int: ...
# "1h" → 60, "5m" → 5, "4h" → 240
```

### 19.6 涉及文件

| 文件 | 变更 |
|------|------|
| `core/pump_detector.py` | `passes_tf_buy_confirm`、`interval_to_minutes` |
| `monitor.py` | 买入 1h 门控；巡检传入 `position_patrol_kline_interval` |
| `core/position_patrol.py` | 默认 1h K 线 + `interval_minutes=60` |
| `scripts/alert_day_replay.py` | 日回放复用 `passes_tf_buy_confirm` |
| `api/strategy_docs.py` | Dashboard 策略页文案 |
| `config.yaml` | `require_1h_confirm`、`position_patrol_kline_interval` |

### 19.7 部署与验收

**重建 monitor（代码在镜像内，非 volume）：**

```bash
docker compose build monitor && docker compose up -d monitor
```

**启动日志应含：**

```
Position patrol started (every 15s, 1h klines)
```

**REST 请求应含：**

```
GET .../klines?symbol=...&interval=1h&limit=72
```

**日回放验证：** 见 [§9.6](#96-告警日回放scriptsalert_day_replaypy)。

### 19.8 与 4h 方案对比（不采用原因）

| 维度 | 1h 混合 | 4h 混合 |
|------|---------|---------|
| 买入过滤 | 过滤部分 5m 假突破 | 过滤更严，易错过早期入场 |
| 止损响应 | 1h 收盘触发，折中 | 过慢，亏损扩大 |
| 2026-08-10 回放 | 优于 5m 基线 | 劣于 5m 基线 ~68 U |

**结论：** Live 固定 **1h**；若需实验 4h，仅通过日回放或临时改 config，不建议生产启用。

---

## 20. Dashboard 性能与 API 独立部署（v1.8）

> **背景（2026-08-20）**：页面「加载慢」主要来自前端纯 CSR + auth 全页阻塞 + 多 API 瀑布 + 图表冷启动 ~2.5s + monitor 忙时 event loop 排队。**非 Python/TS 语言问题。**

### 20.1 问题诊断摘要

| 现象 | 根因 | 优化项 |
|------|------|--------|
| 白屏 / 「加载中…」久 | 全页 `"use client"`；Shell 等 auth 才渲染 | #1 #6 |
| 总览慢 | `summary` + `alerts×100` + `trades×100` 三请求 | #2 |
| 行情 tab 切换慢（未来） | 全表 `list_market_snapshots` 再 Python 分页 | #5 |
| 币种页慢 | `/api/chart` 冷启动 Binance + numpy | #3 #4 |
| 偶发 API 秒级延迟 | monitor 内 sync SQLite/REST 阻塞 asyncio | #4 #8 |
| 策略页首开慢 | `build_strategy_docs` 大 JSON 每次生成 | #7 |

### 20.2 八项优化规格

#### （1）Shell 非阻塞 + Skeleton

- **现状**：`Shell.tsx` auth 未完成时只显示「加载中…」，导航与内容均不可见。
- **目标**：立即渲染 header/nav + 主区域 skeleton；后台 `POST /api/auth/verify`；失败跳 `/login`。
- **文件**：`web/src/components/Shell.tsx`、各页 skeleton 组件。

#### （2）Bootstrap 合并接口

- **新增** `GET /api/dashboard/bootstrap`：
  ```yaml
  summary: { ... }           # 原 dashboard/summary 精简版
  alerts: { items, total }    # 默认 limit=20
  trades: { items, total }    # 默认 limit=20
  ```
- **目标**：总览首屏 **1 次 RTT**；原独立端点保留兼容。
- **文件**：`api/bootstrap.py`、`api/app.py`、`web/src/app/page.tsx`。

#### （3）图表渐进加载

- **阶段 A**：`GET /api/chart/{symbol}?phase=klines` 仅 OHLCV + volume（快）。
- **阶段 B**：`phase=indicators` 或默认全量（EMA/RSI/MACD/markers/momentum）。
- **前端**：先渲染 K 线骨架，指标/markers 异步填充。
- **文件**：`api/chart_analysis.py`、`web/src/app/symbol/[symbol]/page.tsx`、`SymbolChart.tsx`。

#### （4）重接口线程池化

- 以下同步函数经 `asyncio.to_thread` 执行，避免阻塞 WS/巡检：
  - `build_portfolio` / `build_month_stats` / `build_balance_curve`
  - `fetch_chart_payload`
  - `fetch_market_quotes_paged`（SQL 分页后仍可能 sort）
- **文件**：`api/app.py`（或拆分后的 `api_server` 路由层）。

#### （5）行情 SQL 真分页

- **现状**：`fetch_market_quotes_paged` 先 `SELECT * FROM market_snapshots`，再 Python filter/sort/slice。
- **目标**：`analysis/db.py` 新增 `list_market_snapshots_paged()`：
  - `WHERE market=?` + tab 条件（SQL 或预计算 `sector` 列）
  - `ORDER BY {col} {dir}`
  - `LIMIT/OFFSET`
  - 搜索 `q`：`symbol LIKE`
- **索引**：`(market, change_24h_pct)` 等常用排序列。
- **文件**：`analysis/db.py`、`api/market_quotes.py`。

#### （6）Next.js SSR / Server Component（首屏）

- **范围**：根 layout + 总览页 + 行情页首屏数据（带 auth cookie 或 middleware）。
- **策略**：
  - Middleware 校验 Basic Auth（或 session cookie）
  - Server Component 服务端 fetch `api:8000` bootstrap / hot quotes
  - 交互部分仍 Client Component（排序、分页、WS）
- **文件**：`web/src/app/page.tsx`（拆 server/client）、`web/src/middleware.ts`（新建）。

#### （7）静态资源与文档缓存

- `build_strategy_docs()`：启动时预生成 + 内存缓存；config 热加载时 invalidate。
- `GET /api/strategy/docs`：`Cache-Control: public, max-age=300`。
- Chart：`core/chart_cache.py` TTL 45s → **120s**（可配置 `runtime.chart_cache_seconds`）。
- **文件**：`api/strategy_docs.py`、`core/chart_cache.py`、`api/app.py`。

#### （8）API 独立容器

- **新建** `api_server.py`：
  ```python
  # uvicorn api.app:create_app --factory，不启动 WS / 巡检
  ```
- **monitor.py**：移除 `run_api()` / uvicorn 嵌入（或 `DASHBOARD_API=embedded|external` 开关过渡）。
- **docker-compose.yml**：
  ```yaml
  services:
    api:
      build: .
      command: ["api"]
      volumes: [./config.yaml, ./data]
      ports: ["8000:8000"]
    web:
      environment:
        API_INTERNAL_URL: http://api:8000
    monitor:
      ports: ["8080:8080"]   # 8000 可选仅内网或去掉
  ```
- **写操作路由**：`/api/positions/*/close`、`/api/account/*`、`PUT /api/strategy/config` → api 转发 monitor internal port（如 8081）或暂保留 monitor:8000 双栈过渡。
- **SQLite**：api 连接 `PRAGMA query_only=ON`；WAL 模式允许并发读。

### 20.3 目标性能（验收）

| 指标 | 现状（约） | 目标 |
|------|-----------|------|
| 首屏可交互（FCP 框架） | 1–3s（等 JS + auth） | **< 500ms** 见 nav+skeleton |
| 总览数据就绪 | 3 请求串/auth 后 | **1 请求** bootstrap < 100ms（api 空闲） |
| `/api/market/quotes?limit=10` | ~7ms（481 行全表） | < 10ms（5000 行仍 < 20ms） |
| `/api/chart` 冷启动 | ~2.5s | K 线 **< 800ms**；全量后台加载 |
| monitor 巡检时 API P99 | 偶发 >1s | api 独立后 **< 200ms**（读库） |

### 20.4 不涉及

- ❌ 换后端语言（Go/Rust）
- ❌ PostgreSQL / Redis（除非 WS 广播或多 api 副本）
- ❌ 微服务/K8s
- ❌ 重写监控核心

### 20.5 涉及文件（汇总）

| 层 | 文件 |
|----|------|
| 部署 | `docker-compose.yml`、`Dockerfile`、`deploy/entrypoint.sh`、`api_server.py` |
| API | `api/app.py`、`api/bootstrap.py`、`api/market_quotes.py`、`analysis/db.py` |
| Monitor | `monitor.py`（剥离 uvicorn） |
| Web | `Shell.tsx`、`page.tsx`、`market/page.tsx`、`symbol/...`、`middleware.ts` |
| 缓存 | `core/chart_cache.py`、`api/strategy_docs.py` |

实施顺序见 [`plan.md`](plan.md)。

