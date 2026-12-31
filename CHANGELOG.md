# 变更记录

格式：按日期倒序；策略与架构细节见 [design.md](design.md)。

---

## 2026-12-27 — 告警跟多改为慢涨，激进模式不再降开仓分

- 近两周合约亏损集中在泵告警回撤开多：实盘 `MONITOR_ARGS=--aggressive` 把多头开仓分从 88 降到 80，回撤单分数多在 80–87，随后快速止损。告警本身只报上涨泵，所以开仓几乎全是多。
- 告警跟多改为使用做多 4h 口径，并要求 4h 明确上行、收盘连续站上均线；不再把刚拉起来的尖顶当成慢涨。
- 激进模式仍可放宽告警门槛，但合约多头开仓分保持 88。
- 极跌延续开空在回测里胜率约 20%、净亏，继续关闭；开空仍只走技术共振，且要求 4h 跌破并站在均线下方。

---

## 2026-12-14 — 告警方向（多 / 空 / 平多 / 平空）

- API 告警字段增加 `direction` / `direction_label`（由 `alert_type` + 持仓 side / 成交单号推断）。
- 总览告警预览、告警列表、币种页卡片、日报告警链接、K 线告警标记与 Telegram 告警文案均展示方向。
- 语义：泵/上币/技术多 → 多；打分跟空/技术空 → 空；离场 → **平多 / 平空**（现货 `SELL_*` 默认平多；合约读 `score_breakdown.details.side` 或 `CLOSE_LONG`/`CLOSE_SHORT` 单号）。

---

## 2026-12-14 — 告警重建回放 + 样本外 UI + 按基线收紧入场

- 回测引擎 v4：波动分钟上用实盘 `ScoringEngine` + 4h 泵阈值重建 `PUMP_USDT_M`，走 `emit_futures_from_alert`（跟多）；泵峰跟踪与打分跟空路径仍在引擎内，默认策略暂不启用。
- Dashboard「回测」展示样本内 / 样本外指标与 holdout 月份；「策略分析」回测基线附带拆分摘要。
- 按 v3/v4 回测调参：中段趋势更严、追高更早跳过、反弹 scalp 抬门槛、告警跟多抬分；v4 试跑中 `SHORT_SCORE_FOLLOW` 大亏，空头侧暂只保留技术共振，跟空/衰竭阈值抬高后待复开。

---

## 2026-12-14 — 样本外门禁 + 收紧亏损空头 + 泵后开空回放能力

- 考卷最近 12 个月标为 holdout：策略对比看样本内，样本外另有最低成交 / 净盈亏地板 / 胜率下限。
- 关闭净亏的 `scalp_reversal.exhaustion_short`；`block_bottom_short=true`；技术共振空单独提高 `min_confluence_short` / `min_signal_count_short`。
- 回测引擎 v3：`maybe_open_short_exhaustion` 支持历史时钟；`simulation.synthetic_pump` 可选合成泵峰（默认关，避免无告警分时滥开）。纸面 `order_no` 加序列防止同秒撞库。仍不回放真实告警跟多、上新、现货。

---

## 2026-12-14 — 回测引擎 v2（分钟行情 + 两年考卷）

- 原始行情由 5m 改为 1m；每分钟收盘计算滚动 1m / 5m 涨跌幅与 24h 成交额，达标后直接调用实盘 `maybe_open_futures_technical`（可选历史 `signal_time`），冷却 / 熔断 / 成交共用同一时钟。
- 考卷扩至 2024-11 预热 + 2024-12～2026-11 共 24 个考核月；晚上市合约用 `first_archive_month` 从首个可用归档月加入。分段载入每批 3 个月，跨段保留账户、持仓、冷却与指标回看。
- 资金费按结算分钟开盘价估算；缺失费率归档写入 diagnostics。基线重建也必须满足 `min_trades`，且不把口径差异判为策略提升。
- 新基线 `20261214-063610-v2`：45 笔、胜率 51.11%、净盈 +30.33U（PF 1.373）。未改策略参数；与旧 5m/半年基线不可直接对比提升。

---

## 2026-12-14 — Dashboard「策略分析」

- 按开仓信号、来源、方向和离场原因查看平仓笔数、胜率、净盈亏、PF、平均亏损与持仓时间。实盘、币安模拟盘、本地纸面盘分开统计，可与最新门禁基线对照。
- 近 7 / 30 / 90 天和全部历史按北京时间最终平仓日筛选，分批平仓按完整仓位合并；回测保留固定区间。统计复用回测指标函数，不改变交易策略。

---

## 2026-12-14 — 策略参数禁止在线修改，只能走 PR + 回测门禁

- Dashboard「策略」页只保留风控 / 运维开关可在线修改：手动暂停开仓、账户熔断阈值、合约初始本金、Upbit 监控 / 推送 / 兜底通道。其余开平仓、评分、仓位、止盈止损参数改为只读，`PATCH /api/strategy/config` 返回 403。
- 在线修改不再写 `config.yaml`，改写 `data/config_overrides.yaml`（只认白名单键），部署时 `git reset --hard` 不会再冲掉；`config.yaml` 始终与仓库一致，回测测的就是线上跑的。
- 新增「手动暂停开仓」紧急刹车（`trading.circuit_breaker.manual_pause`），不受熔断总开关影响；顶栏显示「已暂停开仓」。
- monitor 启动时即读取在线覆盖，monitor / api 两个进程通过文件变更互相热加载。

---

## 2026-12-14 — 账户级熔断

- 新增 `trading.circuit_breaker`：当日（北京时间）已实现亏损达到 `daily_loss_limit_usdt`（默认 50U）后，暂停自动开仓到次日 0 点；连续 `max_consecutive_losses`（默认 4）笔亏损平仓后，暂停 `pause_hours`（默认 6）小时，恢复后重新计数。
- 只拦截新开仓（记 `open_skip` 事件），持仓的止损 / 止盈照常执行；状态由成交记录实时推算，重启不丢失。
- 每次触发只发一次 Telegram「【账户熔断】」通知；Dashboard 顶栏显示「熔断中」和原因（`GET /api/risk/circuit-breaker`）；「策略」页可调整阈值或关闭。
- 回测（同一套开仓代码）：20 → 19 笔，胜率 30.00% → 31.58%，净盈利 -29.24 → -23.35U，最大回撤 1.69% → 1.40%。

---

## 2026-12-14 — 策略回测门禁 + Dashboard「回测」页

- 新增 `python -m backtest.gate`：在固定考卷（2026-06 ~ 2026-11，68 个 USDT-M 永续，5m）上回放实盘的合约技术面开仓、巡检平仓与纸面撮合代码，计入手续费、5bp 滑点和真实资金费。
- CI「回测门禁」：策略行为有变化的 PR 必须附带回测记录，且净盈利提升、胜率不下降、成交不少于 15 笔才能合并。
- Dashboard 新增顶部导航「回测」：当前基线、每次策略调整的胜率 / 盈利变化与结论、资金曲线、按月 / 信号 / 离场原因拆分、最好与最差成交。
- 首个基线：20 笔，胜率 30%，净盈利 -29.24U（-1.46%），最大回撤 1.69%；亏损主要来自固定止损（6 笔 -32.14U）。

---

## 2026-12-02 — 现货卖出按 LOT_SIZE 取整 + 交易记录可见 Demo 成交

- 根因：本地仓 `manual_close` 直接用持仓数量下市价卖，未按 `stepSize` 向下取整，币安返回 `-1013 Filter failure: LOT_SIZE`（一键平仓先失败一串，再靠交易所余额清算补卖）。
- 现所有现货市价卖出路径先 `_clamp_sell_qty`（读 LOT_SIZE 后 floor），避免精度被拒。
- 交易记录页空白：`get_trades`/`count_trades` 默认只查 `mode=paper`，Demo 成交写入 `binance_demo` 被滤掉；现默认包含 paper/demo/live。

---

## 2026-12-01 — 买入评分改为「入场质量」

- 根因是评分标准本身：旧总分偏「涨得越猛越高」，≥90 追高单曾是最大亏损源，约 60 反而更接近可做点。
- 现按锚点重映射泵动力→入场质量（约 60→96，100→58），再用 RSI / 短时延伸轻量微调；动量极端涨幅衰减。
- 入场门槛回到高分档：现货/合约跟多 `min_score: 72`（`entry_quality.enabled` 可关；details 保留 `pump_score`）。

---

## 2026-12-01 — 已实现盈亏计入币安真实手续费

- 现货：从订单 `fills[].commission/commissionAsset` 解析；base 扣费计入净持仓，USDT/BNB 扣费在平仓盈亏中扣除。
- 合约：开平仓后拉 `/fapi/v1/userTrades?orderId=` 取成交手续费，并入 `pnl_usdt`。
- 日报/成交记录的 `fee_usdt` 与交易所回报对齐（不再只认 USDT 或订单里常为 0 的 commission 字段）。

---

## 2026-12-01 — 4h/1h 多周期 + 急跌/急拉快进快出

- 4h 定大趋势、1h 找点位；结构单对齐高周期，禁止顶部做多 / 底部开空（保住本金）。
- 急跌后锤子/长下影 → 短线反弹多；急拉后流星/长上影/乌云盖顶 → 短线回撤空；默认持仓≤4h、仓位×0.6。
- 现货买入同样过 4h 过滤与顶部拒收检查。

---

## 2026-12-01 — 合约 MA25/MA99 回踩与上抽点位

- 上升趋势：MA25 回踩接近 MA99 且未有效跌破 → 做多结构（需与看涨 K 线共振）。
- 下跌趋势：MA25 上抽接近 MA99 且未有效突破 → 做空结构（需与看跌 K 线共振）。
- 策略页可开关；接近容差默认 1.5%，有效突破容差默认 0.25%。

---

## 2026-12-01 — 盈利管理：亏小钱赚大钱 + 满仓替换

- 新增 `trading.profit_management`：现货偏长线、合约偏短线；开仓即生效的止损；分批止盈保留底仓；短时拉升/暴跌脉冲快盈；底仓在均线+形态失效时清仓。
- 板块轮动：热点板块加分并可放大仓位；可选现货不确定时小单合约对冲（默认关）。
- Dashboard 策略页增加「盈利管理」说明与可配置项（分批档位等复杂结构走默认）。
- 现货/合约各最多 5 仓；满仓时若新信号更好（`replace_when_full`）先平掉未实现盈亏最低的仓再开新仓。

---

## 2026-12-01 — 合约多空对称 + 技术共振策略

- 合约开多/开空同时启用，取消“默认只做空”偏好；方向由市场信号决定。
- 新增/完善 K 线形态：乌云盖顶、刺透、晨星/暮星、倒锤/吊颈、长上影/长下影、三乌鸦、M 顶/W 底、跌破前低等。
- **入场硬规则**：必须均线结构 + K 线形态同时满足。
  - 做多：1h/4h 上升趋势中回撤 MA25 未跌破 + 看涨形态。
  - 做空：下跌趋势中跌破 MA25 + 7/25/99 开口扩大 + 看跌形态。
- 辅助过滤：斐波那契、RSI、缩量下跌/无量上涨（加分不单独开仓）。
- 止损：固定止损收紧；MA25 支撑/压力失效果断平仓（`FUT_MA_INVALIDATION`）。
- 保留泵后衰竭开空与告警跟多；Dashboard 策略页增加「合约多空」说明。

---

## 2026-12-01 — Dashboard 移动端适配（iPhone 16 Plus）

- 窄屏导航：顶部横向滑条 + 汉堡菜单；安全区 / `100dvh` / 触控滑动表格。
- 持仓/行情/币种/告警/交易/策略页标题与操作区改为可换行、可横滑；K 线主图高度随屏宽收缩。

---

## 2026-12-01 — 月初基准改读币安模拟盘资金

- Demo/实盘模式下月初基准与总盈亏基准优先用交易所权益（`exchange_baseline_equity`），不再落回本地 `paper.initial_balance_usdt`（曾为 1500）。
- 首次成功读到 Demo 余额后写入基准；余额为 0 不写，避免污染。

---

## 2026-11-30 — 现货/合约切换币安 Demo Trading

- `trading.mode: binance_demo`（可用 `TRADING_MODE` 覆盖）：下单走 `demo-api` / `demo-fapi`，手续费与资金费由交易所结算。
- 新增 `LiveSpotExecutor`、完善 `LiveFuturesExecutor`；本地 paper 钱包充提在 Demo 模式下禁用。
- 密钥：`.env` 中 `BINANCE_DEMO_API_KEY` / `BINANCE_DEMO_API_SECRET`（勿提交）；compose 已注入。
- Portfolio / 钱包余额在 Demo 模式下读交易所账户。
- 切到交易所模式时自动清空本地纸面开单（`wipe_trading_data`）；成交写入 `exchange_order_id` / `client_order_id`。
- 手动清库：`docker compose run --rm monitor wipe-trading`；强制再清：`WIPE_TRADING_DATA=1`。

---

## 2026-11-30 — 修复：CI 部署默认重建前端 web

此前 Deploy 只 build `monitor api`，Dashboard 容器一直跑旧镜像，导致币种页「现货 / 永续」K 线 Tab 等 UI 上不了线。`remote_deploy.sh` 默认改为 `monitor api web`。

---

## 2026-11-30 — F3–F6：funding / UI / 开空信号 / 实盘骨架

### F3
- 纸面资金费 8h 结算（`premiumIndex.lastFundingRate`）；`maker/taker` 手续费档位。
- monitor `funding_settle_loop`；仓位累计 `funding_paid_usdt`。

### F4
- 总览双钱包/合约权益；币种页现货/永续 K 线 Tab；交易记录市场筛选与开平多空文案。

### F5
- 泵后衰竭开空（`open_triggers.short`）；合约巡检止盈止损（空头 trough 对称）。
- 合约跟多默认关（`open_triggers.long.enabled: false`）。

### F6
- `LiveFuturesExecutor` fapi 骨架（杠杆/保证金/市价开平），默认关，需 `LIVE_TRADING_CONFIRM`。

---

## 2026-11-30 — F1+F2：现货/合约双钱包 + USDT-M 纸面多空

### 能力

- **双钱包隔离**：`spot` / `usdt_m`，`account_snapshots.wallet` 分账；`wallet_transfers` 记录划转。
- **划转 API**：`POST /api/account/transfer`（现货 ↔ USDT-M）。
- **纸面合约**：`PaperFuturesExecutor` Hedge Mode 开多/开空、杠杆、逐仓、标记价盈亏、单仓平、合约一键平仓。
- **持仓页**：现货/合约 Tab、划转弹窗、合约方向/杠杆/保证金/强平价字段。

### 配置

`trading.futures_paper`（`enabled` / `default_leverage` / `fixed_margin_usdt` / `fee_rate` 等）。合约初始余额默认 0，需从现货划入。

### 说明

本阶段不含自动开仓策略信号、funding 定时结算、实盘 fapi（后续 F3–F6）。

---

## 2026-11-30 — 敏感配置迁入环境变量，`config.yaml` 可入库

### 变更

- Dashboard 登录、Telegram、内部 API secret **优先读环境变量**（覆盖 `config.yaml`）。
- 仓库提交无密钥的 `config.yaml`（不再 gitignore）；首次部署只需 `cp .env.example .env` 填密。
- `docker-compose.yml` / `docker-compose.prod.yml`：api 容器也加载 `.env` 与 Dashboard / INTERNAL_API_SECRET。

### 环境变量

| 变量 | 用途 |
|------|------|
| `DASHBOARD_USERNAME` | Dashboard 用户名 |
| `DASHBOARD_PASSWORD` | Dashboard 密码 |
| `DASHBOARD_AUTH_ENABLED` | 是否启用登录（可选） |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` / `TELEGRAM_ENABLED` | Telegram |
| `INTERNAL_API_SECRET` | monitor↔api 内部密钥 |

### 已有 VPS 迁移

1. 把旧 `config.yaml` 里的账号密码 / Telegram / `internal_api_secret` 写入 `.env`
2. `git pull`（采用仓库中的无密钥 `config.yaml`；若本地有改动的 `config.yaml` 先备份再覆盖）
3. `docker compose up -d`（或走 CI 部署）

---

## 2026-11-30 — 实盘亏损归因修正（移除 90 分豁免 / 僵尸单提前退出 / 巡检峰值）

### 背景

对 2026-08-22 ~ 11-29 实盘模拟数据（1,280 笔平仓，净亏 -526.6 U / -35.1%）做归因：

| 发现 | 数据 |
|------|------|
| 评分 ≥90 豁免单是最大亏损源 | 572 笔（占 45%），止损率 33.6%（其余 15.3%），贡献 -378 U ≈ 净亏损的 72% |
| 超时平仓持续流血 | 580 笔（45%）以 `SELL_TIME_STOP` 离场，均 -2.09%，合计 -850 U；亏损单持仓中位 16h = `max_hold` 上限，盈利单仅 4.7h |
| 止盈/止损两端基本对冲 | +2,498 U vs -2,252 U |
| 手续费 | 177 U，占净亏损 34% |
| RSI 单调恶化 | 买入时 RSI 50-60 组唯一稳定盈利（胜率 50.4%）；RSI 80+ 止损率 38.6% |

### 行为变更

1. **移除买入豁免**：删除 `confirm_1h_exempt_min_score`、`rsi_exempt_min_score`（代码级移除，配置残留键不再生效）。所有信号一视同仁过 `require_1h_confirm` 与 `max_rsi`。
2. **删除 `exclude_score_ranges`**：75-85 分挖洞属过拟合残留，代码级移除。
3. **新增 `SELL_STAGNANT` 硬规则**：`scoring.sell_risk.stagnant_exit`（默认 `enabled: true, min_hold_hours: 8, max_pnl_pct: 1.0`），持仓满 8h 浮盈不足 1% 即平仓；aggressive 模式同步。Dashboard 配置页与策略文档已同步。
4. **巡检峰值修正**：`position_patrol` 不再用形成中 1h bar 的盘中最高价（wick）更新 `peak_price`；改为入场后已收盘 bar 的 high/close + 实时 close。止盈/止损判定仍用实时价。
5. **`three_white_soldiers` 分值 50 → 10**。

### 部署

策略修正已写入仓库中的 `config.yaml`（含 `stagnant_exit`、形态分值等）。密钥走 `.env` 后：

```bash
git pull
docker compose build monitor api && docker compose up -d
```

（或 merge 到 `main` 后由 CI 自动执行同等步骤。）

## 2026-08-11 — Live 切换为 1h 混合策略

### 背景

对 2026-08-10 UTC 当日告警做日回放对比（`scripts/alert_day_replay.py`）：

| 方案 | 相对基线 |
|------|----------|
| 基线（5m 巡检 · 无长周期买入过滤） | — |
| **1h 混合**（1h 确认买入 · 1h 巡检） | 约 **+22 U**，优于基线 |
| 4h 混合 | 约 **−68 U**，劣于基线（止损过慢） |

结论：**Live 采用 1h，不采用 4h。**

### 行为变更

#### 买入 — 1h 确认

- **告警**：仍由 5m 滚动窗口触发（Spot / USDT-M 监控逻辑不变）。
- **模拟盘买入**（`PUMP_SPOT` / `RESONANCE`）：额外要求 1h 确认，满足其一即可：
  - `kline_1h` 窗口在 pump 阈值内触发；或
  - `change_1h_pct >= min_change_1h_pct`（默认 **5%**）。
- **例外**：`LISTING_LIVE` 仍直接买入（新币无可靠 1h 历史）。
- 未通过确认时：告警照常推送/入库，日志输出 `Skip paper buy …: no 1h confirm`。

#### 持仓巡检 — 1h K 线

- 巡检**频率**不变：`position_patrol_seconds: 15`（每 15 秒扫一次未平仓）。
- 巡检**K 线周期**改为 **1h**：拉取 1h K 线更新峰值价，止盈/止损/移动止损/超时按 1h 收盘价评估。
- 妖币激进模式下软卖出仍关闭（`disable_soft_sell: true`），主要依赖硬规则。

### 配置项（`config.yaml`）

```yaml
trading:
  buy_triggers:
    require_1h_confirm: true
    min_change_1h_pct: 5.0

runtime:
  position_patrol_seconds: 15
  position_patrol_kline_interval: "1h"
```

`aggressive_mode.trading.buy_triggers` 中同步包含上述 1h 确认项（`MONITOR_ARGS=--aggressive` 时生效）。

### 代码变更

| 文件 | 说明 |
|------|------|
| `core/pump_detector.py` | 新增 `passes_tf_buy_confirm()`、`interval_to_minutes()` |
| `monitor.py` | 买入前 1h 确认；巡检传入 `position_patrol_kline_interval` |
| `core/position_patrol.py` | 默认拉取 1h K 线，`sell_detector.check(..., interval_minutes=60)` |
| `scripts/alert_day_replay.py` | 复用 `passes_tf_buy_confirm()` |
| `api/strategy_docs.py` | Dashboard 策略说明文案同步 |

### 部署

修改后需重建 monitor 镜像（代码在镜像内，非 volume 挂载）：

```bash
docker compose build monitor && docker compose up -d monitor
```

启动日志应出现：

```
Position patrol started (every 15s, 1h klines)
```

### 回测命令（验证用）

```bash
docker compose run --rm monitor sh -c \
  "cd /app && PYTHONPATH=/app python scripts/alert_day_replay.py --day 2026-08-10"
```

> 注：脚本 `main()` 当前默认对比基线 vs **4h** 混合；验证 1h 时可调用 `AlertDayReplayer.replay(..., patrol_interval='1h', require_tf_confirm='1h')`，或后续将脚本默认改为 1h。
