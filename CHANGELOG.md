# 变更记录

格式：按日期倒序；策略与架构细节见 [design.md](design.md)。

---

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
