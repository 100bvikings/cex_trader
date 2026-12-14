# 币安妖币爆拉监控

Spot + USDT-M 监控、六维度评分、模拟盘、回测、Telegram 告警。

详细设计见 [design.md](design.md)。部署运维见 [deploy.md](deploy.md)。策略与版本变更见 [CHANGELOG.md](CHANGELOG.md)。

### Live 策略（当前）

| 环节 | 周期 | 说明 |
|------|------|------|
| 监控 / 告警 | 5m | WebSocket ticker + 5m K 线触发 pump 评分 |
| 模拟买入 | **1h 确认** | `PUMP_SPOT` / `RESONANCE` 需 1h 涨幅或 `kline_1h` 窗口；`LISTING_LIVE` 豁免 |
| 持仓巡检 | **1h K 线** | 每 15s 扫描，止盈/止损按 1h 收盘价 |
| 账户熔断 | 已实现盈亏 | 当日（北京时间）亏损 ≥ 50U 暂停开仓到次日 0 点；连续 4 笔亏损暂停 6 小时；触发时发 Telegram，Dashboard 顶栏显示「熔断中」。只拦新开仓，不影响止损/止盈 |

配置：`config.yaml` → `trading.buy_triggers.require_1h_confirm`、`runtime.position_patrol_kline_interval`、`trading.circuit_breaker`（熔断阈值和「手动暂停开仓」可在 Dashboard「策略」页在线修改）。

---

## 前置条件

- 已安装 [Docker Desktop](https://www.docker.com/products/docker-desktop/)（或 Docker Engine + Compose 插件）
- 启动前确认 Docker daemon 正在运行

> **首次启动必做**：仓库已包含无密钥的 `config.yaml`；只需复制环境变量模板：
>
> ```bash
> cp .env.example .env
> ```
>
> 编辑 `.env` 填入 `DASHBOARD_USERNAME` / `DASHBOARD_PASSWORD`、`TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID`、`INTERNAL_API_SECRET`，以及币安 Demo Trading 的 `BINANCE_DEMO_API_KEY` / `BINANCE_DEMO_API_SECRET`（在 [demo.binance.com → API Management](https://demo.binance.com/en/my/settings/api-management) 创建）。`.env` 含密钥，已在 `.gitignore` 中忽略；**切勿把密钥贴到聊天**。

---

## 快速启动（Docker Compose）

项目以 **根目录 `docker-compose.yml`** 为主启动方式（不再使用 `deploy/docker-compose.yml`）。

```bash
cd /path/to/money

# 1. 复制环境变量模板（必须）
cp .env.example .env
# 编辑 .env 填入：
#   DASHBOARD_USERNAME / DASHBOARD_PASSWORD
#   TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID
#   INTERNAL_API_SECRET（生产务必改成随机串）
#   TRADING_MODE=binance_demo
#   BINANCE_DEMO_API_KEY / BINANCE_DEMO_API_SECRET（demo.binance.com 创建）

# 2. VPS 公网访问：编辑 .env 中的 NEXT_PUBLIC_API_URL / NEXT_PUBLIC_WS_URL
#    例如 http://YOUR_VPS_IP:8000 和 ws://YOUR_VPS_IP:8000

# 3. 构建并启动（监控 + API + Dashboard）
docker compose up -d --build

# 4. 打开 Dashboard
#    http://localhost:3000  （VPS 则为 http://YOUR_VPS_IP:3000）

# 5. 测试 Telegram
docker compose run --rm monitor test-telegram

# 6. 健康检查
curl http://localhost:8080/health          # monitor
curl http://localhost:8000/api/health      # api（只读）
```

三服务：`monitor`（策略 + 写库）+ `api`（REST/WS 只读）+ `web`（Dashboard）。详见 [deploy.md](deploy.md)。

妖币激进模式：在 `.env` 中设置 `MONITOR_ARGS=--aggressive`，然后重启：

```bash
docker compose up -d --build
```

---

## Dashboard（Web 前端）

Binance 终端风格暗色 Dashboard，包含：

| 页面 | 功能 |
|------|------|
| 总览 | 余额、胜率、资金曲线、异动雷达、实时告警 |
| 实时告警 | WebSocket 推送 + 历史筛选（S/A/B） |
| 持仓 | 模拟盘 open positions |
| 交易 | 买卖记录与 PnL |
| 策略分析 | 按开仓信号、信号来源、多空方向、离场原因对比实盘、币安模拟盘、本地纸面盘与回测基线 |
| 币种详情 | K 线（后端代理 Binance）、告警/交易历史 |

### 策略分析

`GET /api/strategy/analysis?days=30` 只读本地币安成交与最新门禁记录。`days` 支持 7、30（默认）、90 或 0（全部历史）。点击账户卡片可单独查看。日期按北京时间自然日计算，包含今天；回测始终展示门禁数据集的完整区间，不随日期筛选。

- 仅统计能关联开仓记录、已全部平仓且平仓盈亏完整的仓位。分批平仓合并为一笔，按最终平仓日和最后一次离场原因归类，包括区间开始前的分批盈亏。无仓位关联的外部平仓不计入，合计不等同于账户余额变动。
- 净盈亏为各次平仓的净额之和减去仓位已记录的资金费，不重复扣手续费。胜率与回测一致，盈利仓数除以全部平仓数；PF 为总盈利除以总亏损绝对值，无亏损时显示「—」。
- 开仓信号按首次开仓的 `alert_type` 分组；来源优先取关联告警的 `signal_source`，缺失时按信号类型推断。手动开仓单列，现货不并入合约做多。回测目前只覆盖币安合约技术策略。

### 认证（Basic Auth）

用户名密码配置在 `.env`（优先于 `config.yaml`）：

```bash
DASHBOARD_USERNAME=admin
DASHBOARD_PASSWORD=your_strong_password
```

浏览器访问 `http://<host>:3000` → 登录页输入上述账号。

### 端口

| 服务 | 端口 | 说明 |
|------|------|------|
| `web` | 3000 | Next.js Dashboard |
| `api` | 8000 | FastAPI（REST + WebSocket，只读 SQLite） |
| `monitor` | 8080 | Live 监控健康检查 |
| `monitor` | 8081 | internal write API（Compose 内网，不映射宿主机） |

浏览器与 WebSocket 均连 `:8000`（api）；写操作由 api 转发至 monitor internal API。

### VPS 部署

`.env` 中 `NEXT_PUBLIC_API_URL` / `NEXT_PUBLIC_WS_URL` 必须是**浏览器能访问的公网地址**：

```bash
NEXT_PUBLIC_API_URL=http://123.45.67.89:8000
NEXT_PUBLIC_WS_URL=ws://123.45.67.89:8000
```

修改后重新 build：`docker compose up -d --build web`

### 持久化（重启不丢数据）

写入 SQLite `data/trades.db`，重启自动恢复：

- 模拟盘余额、持仓、买入锁
- 共振 pending 状态
- 异动快照（雷达 Top N）
- 监控统计与告警/交易历史

---

## Docker 文件说明

| 文件 | 作用 |
|------|------|
| `docker-compose.yml` | 主启动配置（项目根目录） |
| `Dockerfile` | 镜像构建（Python 3.12） |
| `deploy/entrypoint.sh` | 容器入口脚本，支持多种子命令 |
| `.env.example` | 环境变量模板（含 `MONITOR_ARGS`、`HEALTH_PORT`） |
| `.dockerignore` | 构建时排除 `.venv`、`data/`、`logs/` 等 |

`deploy/` 目录仅保留 `entrypoint.sh` 和 systemd 参考文件 `monitor.service`，不再包含重复的 Dockerfile / docker-compose。

### 容器入口命令（entrypoint）

| 命令 | 说明 |
|------|------|
| `monitor` | Live 监控 + internal write API（:8081）；`api_mode: embedded` 时另启 :8000 |
| `api` | 独立只读 API（Docker 默认，`python -m api`） |
| `test-telegram` | 测试 Telegram 推送 |
| `backtest` | 运行回测，如 `backtest run --aggressive ...` |
| `analysis` | 数据分析，如 `analysis summary --mode paper` |

`monitor` 命令会读取 `.env` 中的 `MONITOR_ARGS`（例如 `--aggressive`）并传给 `monitor.py`。

---

## Docker Compose 运维命令

服务组成：`monitor`（:8080 健康 + :8081 internal）+ `api`（:8000）+ `web`（:3000）。完整运维见 [deploy.md](deploy.md)。

### 生命周期

```bash
# 构建并后台启动（monitor + api + web）
docker compose up -d --build

# 仅构建/启动单个服务
docker compose up -d --build web
docker compose up -d --build api
docker compose up -d --build monitor

# 停止全部
docker compose down

# 重启（改 config.yaml 后）
docker compose restart monitor api

# 重启 web（改 NEXT_PUBLIC_* 后需 --build）
docker compose up -d --build web

# 重启全部
docker compose restart

# 查看状态 / 日志
docker compose ps
docker compose logs -f monitor
docker compose logs -f api
docker compose logs -f web

# 进入容器
docker compose exec monitor sh
docker compose exec api sh
docker compose exec web sh
```

### Dashboard / API

```bash
# 浏览器打开 Dashboard
open http://localhost:3000          # macOS
# VPS: http://YOUR_VPS_IP:3000

# API 健康检查（无需认证）
curl http://localhost:8000/api/health

# API 认证验证（替换用户名密码）
curl -u admin:your_password http://localhost:8000/api/auth/verify -X POST

# 总览数据
curl -u admin:your_password http://localhost:8000/api/dashboard/summary

# 最近告警
curl -u admin:your_password "http://localhost:8000/api/alerts?limit=20"

# 持仓
curl -u admin:your_password http://localhost:8000/api/positions/open

# 交易记录
curl -u admin:your_password "http://localhost:8000/api/trades?limit=50"

# 资金曲线
curl -u admin:your_password http://localhost:8000/api/balance-curve

# 异动雷达
curl -u admin:your_password "http://localhost:8000/api/market/hot?limit=10"

# K 线（后端代理 Binance）
curl -u admin:your_password "http://localhost:8000/api/klines/TUTUSDT?interval=5m&limit=100"

# 币种详情
curl -u admin:your_password http://localhost:8000/api/symbols/TUTUSDT

# WebSocket 实时告警（wscat 示例，auth 为 base64(username:password)）
# echo -n 'admin:your_password' | base64  →  YWRtaW46eW91cl9wYXNzd29yZA==
# wscat -c "ws://localhost:8000/ws/alerts?auth=YWRtaW46eW91cl9wYXNzd29yZA=="
```

修改 Dashboard 公网地址（`.env` 中 `NEXT_PUBLIC_API_URL` / `NEXT_PUBLIC_WS_URL`）后：

```bash
docker compose up -d --build web
```

修改 `.env` 中 `DASHBOARD_USERNAME` / `DASHBOARD_PASSWORD` 后，重启 monitor 与 api（web 无需 rebuild）：

```bash
docker compose up -d monitor api
```

### Telegram

```bash
# 测试推送
docker compose run --rm monitor test-telegram
```

### 回测（一次性任务）

```bash
# 标准回测
docker compose run --rm monitor backtest run \
  --symbol TUTUSDT \
  --start 2026-08-03 \
  --end 2026-08-10

# 妖币模式回测
docker compose run --rm monitor backtest run --aggressive \
  --symbol TUTUSDT \
  --start 2026-08-03 \
  --end 2026-08-10

# 参数扫描
docker compose run --rm monitor backtest sweep \
  --symbol TUTUSDT \
  --start 2026-08-03 \
  --end 2026-08-10
```

回测报告：`data/backtest_reports/`  
数据库：`data/trades.db`

### 策略回测门禁（合并前强制）

改动策略代码或 `config.yaml` 的 PR，必须在固定考卷上回测并有提升才能合并（CI 检查「回测门禁」）。v3 使用 68 个币安 USDT-M 永续的 1m 归档，2024-11 预热，2024-12 至 2026-11 共 24 个归档月参与考核；其中最近 12 个月为样本外（holdout）。6 个晚上市合约从各自首个可用归档月加入，不补造历史；具体清单与规则见 `backtest/spec.yaml`。

- 每分钟以收盘价计算滚动 1m / 5m 涨跌幅和最近 24h 成交额。波动达标后调用实盘 `maybe_open_futures_technical`，共用成交额、冷却、趋势、信号及下单规则。冷却和熔断使用历史时钟。预热仅供指标计算，未收盘的高周期 K 线只聚合到当前分钟。
- `simulation.replay_alerts`（默认开）：波动分钟上按实盘 `ScoringEngine` + `buy_alert_kline_interval`（4h）泵行情重建 `PUMP_USDT_M` 并走告警跟多。这不是生产库 `alert_log` 导出，而是与实盘同一套评分在历史 K 线上的可复现重建。
- 泵后打分跟空 / 衰竭空的回放路径仍在引擎内；当前 `config.yaml` 空头 `modes` 仅保留 `technical`（v4 试跑中跟空大亏）。`synthetic_pump` 默认关。
- 已有仓位先检查分钟内不利价格触发的止损，再按收盘价巡检，最后处理新开仓。结算资金费使用历史费率和结算分钟开盘价估算；缺失的费率归档在门禁摘要中列出。每边滑点 5 bp 并入手续费。
- 每次载入 3 个考核月的行情，跨段保留前一个月的分钟线供指标回看（当前最长 140 根 4h 线）。账户、持仓、冷却和熔断连续计算，只在整个考核期结束时强制平仓。
- 策略对比看样本内指标；样本外另有门槛；Dashboard「回测」页并排展示样本内 / 外。新币上线与现货仍缺事件归档。

```bash
# 只跑回测，与 main 上的最新基线对比（首次运行会下载约 2.7 GB 历史数据到 data/backtest_cache/）
python -m backtest.gate run --base-ref origin/main

# 策略行为有变化时：合并最新 main 后生成记录，并与改动一起提交
python -m backtest.gate record --title "收紧技术入场" --description "为什么这么改"
```

- 回测成交明细与基线完全一致 → 视为策略未变化，直接通过，不需要记录。
- 行为有变化 → PR 必须带 `backtest/history/` 下的一条新记录；样本内净盈利提升、胜率不下降、全样本成交不少于 15 笔，且样本外达到 `gate.oos` 门槛。
- 修改数据集、模拟参数或回测引擎版本 → 满足全样本最低成交与样本外门槛后标记为「基线重建」，需人工审阅，不将不同口径的差异判为策略提升。CI 复核新增记录的归档指纹、考卷、引擎版本、汇总指标及成交指纹；同一考卷的归档指纹漂移也会被拒绝。
- 所有记录在 Dashboard 顶部导航「回测」页展示。
- Dashboard「策略」页里策略参数只读，在线只能改风控 / 运维开关（手动暂停开仓、账户熔断阈值、合约初始本金、Upbit 监控与推送），白名单见 `core/config_manager.py` 的 `ONLINE_EDITABLE_KEYS`。这些修改写入 `data/config_overrides.yaml`，部署不会覆盖。

### 数据分析

```bash
docker compose run --rm monitor analysis summary --mode paper
docker compose run --rm monitor analysis trades --symbol TUTUSDT
docker compose run --rm monitor analysis balance_curve
docker compose run --rm monitor analysis alert_conversion
```

### 健康检查

| 端点 | 端口 | 说明 |
|------|------|------|
| `GET /health` | 8080 | Monitor 进程健康 |
| `GET /api/health` | 8000 | api 服务健康（`mode: api-readonly`） |

```bash
curl http://localhost:8080/health
curl http://localhost:8000/api/health
```

### 日志（宿主机）

`config.yaml`、`data/`、`logs/` 通过 volume 挂载到宿主机，可直接查看：

```bash
tail -f logs/monitor.log
tail -f logs/debug/c_signals.log
```

---

## 环境变量（`.env`）

| 变量 | 说明 | 示例 |
|------|------|------|
| `DASHBOARD_USERNAME` | Dashboard 登录用户名 | `admin` |
| `DASHBOARD_PASSWORD` | Dashboard 登录密码 | 强密码 |
| `DASHBOARD_AUTH_ENABLED` | 是否启用登录（可选） | `true` |
| `TELEGRAM_ENABLED` | 启用推送 | `true` |
| `TELEGRAM_BOT_TOKEN` | Bot Token | 从 @BotFather 获取 |
| `TELEGRAM_CHAT_ID` | 聊天 ID | 从 @userinfobot 获取 |
| `INTERNAL_API_SECRET` | monitor↔api 内部通信密钥 | `openssl rand -hex 32` |
| `MONITOR_ARGS` | Live 额外参数 | `--aggressive` |
| `HEALTH_PORT` | 健康检查宿主机端口 | `8080` |
| `API_PORT` | API 宿主机端口 | `8000` |
| `WEB_PORT` | Dashboard 宿主机端口 | `3000` |
| `NEXT_PUBLIC_API_URL` | 浏览器访问 API 地址 | `http://localhost:8000` |
| `NEXT_PUBLIC_WS_URL` | 浏览器 WebSocket 地址 | `ws://localhost:8000` |

```bash
cp .env.example .env
```

**本地默认值**（`.env.example` 已包含）：

```bash
HEALTH_PORT=8080
API_PORT=8000
WEB_PORT=3000
NEXT_PUBLIC_API_URL=http://localhost:8000
NEXT_PUBLIC_WS_URL=ws://localhost:8000
```

**VPS 公网示例**：

```bash
HEALTH_PORT=8080
API_PORT=8000
WEB_PORT=3000
NEXT_PUBLIC_API_URL=http://123.45.67.89:8000
NEXT_PUBLIC_WS_URL=ws://123.45.67.89:8000
```

修改 `NEXT_PUBLIC_*` 后必须 rebuild web：`docker compose up -d --build web`

Bot Token：Telegram `@BotFather` → `/newbot`  
Chat ID：Telegram `@userinfobot`，或 `https://api.telegram.org/bot<TOKEN>/getUpdates`

---

## 配置文件

| 文件 | 说明 |
|------|------|
| `config.yaml` | 主配置（挂载进容器，修改后 `restart` 生效；策略参数改动需走 PR + 回测门禁） |
| `data/config_overrides.yaml` | Dashboard 在线修改的风控 / 运维开关，叠加在 `config.yaml` 之上 |
| `.env` | Telegram 密钥与启动参数 |
| `data/trades.db` | SQLite 交易/告警记录 |
| `data/backtest_reports/` | 回测报告 |
| `logs/monitor.log` | Live 主日志 |

修改 `config.yaml` 后：

```bash
docker compose restart monitor api
```

修改 `.env`（如 `MONITOR_ARGS`）后需重新 up 以重建环境：

```bash
docker compose up -d --build
```

---

## 本地开发（可选）

### 后端

**单进程（embedded，本地调试）：** `config.yaml` → `runtime.api_mode: embedded`

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env

python -m notifier test
python monitor.py                    # 内嵌 API :8000 + 健康 :8080
python monitor.py --aggressive
```

**三进程（与 Docker 一致，external）：** `runtime.api_mode: external`

```bash
python monitor.py                    # :8080 健康 + :8081 internal
python -m api                          # :8000 只读 API
```

### 前端（Dashboard）

```bash
cd web
npm install
export NEXT_PUBLIC_API_URL=http://localhost:8000
export NEXT_PUBLIC_WS_URL=ws://localhost:8000
npm run dev                          # http://localhost:3000
```

---

## 常用命令速查

```bash
# ── 启动 / 停止 ──
docker compose up -d --build              # monitor + api + web
docker compose up -d --build web            # 仅重建 web
docker compose restart monitor api          # 重启监控 + API
docker compose down                         # 停止全部

# ── 日志 / 状态 ──
docker compose ps
docker compose logs -f monitor
docker compose logs -f api
docker compose logs -f web

# ── Dashboard ──
open http://localhost:3000                  # 登录 Dashboard

# ── 健康 / API ──
curl http://localhost:8080/health
curl http://localhost:8000/api/health
curl -u admin:password http://localhost:8000/api/dashboard/summary

# ── Telegram / 回测 / 分析 ──
docker compose run --rm monitor test-telegram
docker compose run --rm monitor backtest run --aggressive --symbol TUTUSDT --start 2026-08-03 --end 2026-08-10
docker compose run --rm monitor analysis summary --mode paper

# ── 日志文件 ──
tail -f logs/monitor.log
```

---

## 目录结构

```
money/
├── docker-compose.yml      # monitor + api + web
├── deploy.md               # 部署与运维
├── Dockerfile
├── web/                    # Next.js Dashboard
├── api/                    # FastAPI REST + WebSocket（只读 + 写代理）
├── .dockerignore
├── config.yaml
├── monitor.py
├── .env.example
├── backtest/
├── analysis/
├── notifier/
├── core/
├── trading/
├── binance/
├── runtime/
├── deploy/
│   ├── entrypoint.sh       # Docker 容器入口
│   └── monitor.service     # systemd 参考（非 Docker 部署时用）
├── data/
└── logs/
```
