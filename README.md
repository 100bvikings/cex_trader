# 币安妖币爆拉监控

Spot + USDT-M 监控、六维度评分、模拟盘、回测、Telegram 告警。

详细设计见 [design.md](design.md)。策略与版本变更见 [CHANGELOG.md](CHANGELOG.md)。

### Live 策略（当前）

| 环节 | 周期 | 说明 |
|------|------|------|
| 监控 / 告警 | 5m | WebSocket ticker + 5m K 线触发 pump 评分 |
| 模拟买入 | **1h 确认** | `PUMP_SPOT` / `RESONANCE` 需 1h 涨幅或 `kline_1h` 窗口；`LISTING_LIVE` 豁免 |
| 持仓巡检 | **1h K 线** | 每 15s 扫描，止盈/止损按 1h 收盘价 |

配置：`config.yaml` → `trading.buy_triggers.require_1h_confirm`、`runtime.position_patrol_kline_interval`。

---

## 前置条件

- 已安装 [Docker Desktop](https://www.docker.com/products/docker-desktop/)（或 Docker Engine + Compose 插件）
- 启动前确认 Docker daemon 正在运行

> **首次启动必做**：仓库只提供 `.env.example` 模板，**必须先复制为 `.env` 才能启动**：
>
> ```bash
> cp .env.example .env
> ```
>
> 然后编辑 `.env` 填入 `TELEGRAM_BOT_TOKEN`、`TELEGRAM_CHAT_ID` 等变量。`.env` 含密钥，已在 `.gitignore` 中忽略，不会提交到 GitHub。

---

## 快速启动（Docker Compose）

项目以 **根目录 `docker-compose.yml`** 为主启动方式（不再使用 `deploy/docker-compose.yml`）。

```bash
cd /path/to/money

# 1. 复制环境变量模板（必须，否则无法启动）
cp .env.example .env
# 编辑 .env 填入 TELEGRAM_BOT_TOKEN、TELEGRAM_CHAT_ID

# 2. 配置 Dashboard 登录（config.yaml → dashboard.auth）
#    修改 username / password，勿使用默认密码

# 3. VPS 公网访问：编辑 .env 中的 NEXT_PUBLIC_API_URL / NEXT_PUBLIC_WS_URL
#    例如 http://YOUR_VPS_IP:8000 和 ws://YOUR_VPS_IP:8000

# 4. 构建并启动（监控 + API + Dashboard）
docker compose up -d --build

# 5. 打开 Dashboard
#    http://localhost:3000  （VPS 则为 http://YOUR_VPS_IP:3000）

# 6. 测试 Telegram
docker compose run --rm monitor test-telegram

# 7. 健康检查
curl http://localhost:8080/health
```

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
| 币种详情 | K 线（后端代理 Binance）、告警/交易历史 |

### 认证（Basic Auth）

用户名密码配置在 `config.yaml`：

```yaml
dashboard:
  auth:
    enabled: true
    username: "admin"
    password: "change_me_strong_password"
```

浏览器访问 `http://<host>:3000` → 登录页输入上述账号。

### 端口

| 服务 | 端口 | 说明 |
|------|------|------|
| `web` | 3000 | Next.js Dashboard |
| `monitor` | 8000 | FastAPI（REST + WebSocket） |
| `monitor` | 8080 | 健康检查 |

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
| `monitor` | 启动 Live 监控 + 内嵌 API（:8000） |
| `api` | 仅 API 服务（不跑监控时用） |
| `test-telegram` | 测试 Telegram 推送 |
| `backtest` | 运行回测，如 `backtest run --aggressive ...` |
| `analysis` | 数据分析，如 `analysis summary --mode paper` |

`monitor` 命令会读取 `.env` 中的 `MONITOR_ARGS`（例如 `--aggressive`）并传给 `monitor.py`。

---

## Docker Compose 运维命令

服务组成：`monitor`（监控 + API :8000 + 健康 :8080）+ `web`（Dashboard :3000）

### 生命周期

```bash
# 构建并后台启动（monitor + web）
docker compose up -d --build

# 仅构建/启动 web
docker compose up -d --build web

# 仅构建/启动 monitor
docker compose up -d --build monitor

# 停止全部
docker compose down

# 重启 monitor（改 config.yaml 后）
docker compose restart monitor

# 重启 web（改 NEXT_PUBLIC_* 后需 --build）
docker compose up -d --build web

# 重启全部
docker compose restart

# 查看状态
docker compose ps

# 查看 monitor 实时日志
docker compose logs -f monitor

# 查看 web 实时日志
docker compose logs -f web

# 进入 monitor 容器
docker compose exec monitor sh

# 进入 web 容器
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

修改 `config.yaml` 中 `dashboard.auth` 密码后，重启 monitor 即可（web 无需 rebuild）：

```bash
docker compose restart monitor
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
| `GET /api/health` | 8000 | API 健康（含余额等） |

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
| `TELEGRAM_ENABLED` | 启用推送 | `true` |
| `TELEGRAM_BOT_TOKEN` | Bot Token | 从 @BotFather 获取 |
| `TELEGRAM_CHAT_ID` | 聊天 ID | 从 @userinfobot 获取 |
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
| `config.yaml` | 主配置（挂载进容器，修改后 `restart` 生效） |
| `.env` | Telegram 密钥与启动参数 |
| `data/trades.db` | SQLite 交易/告警记录 |
| `data/backtest_reports/` | 回测报告 |
| `logs/monitor.log` | Live 主日志 |

修改 `config.yaml` 后：

```bash
docker compose restart monitor
```

修改 `.env`（如 `MONITOR_ARGS`）后需重新 up 以重建环境：

```bash
docker compose up -d --build
```

---

## 本地开发（可选）

### 后端（monitor + API）

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env

python -m notifier test
python monitor.py                    # 内嵌 API :8000 + 健康 :8080
python monitor.py --aggressive

# 仅 API（不跑监控，只读数据库）
python -m api --port 8000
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
docker compose up -d --build              # 启动 monitor + web
docker compose up -d --build web            # 仅重建 web
docker compose restart monitor              # 重启监控+API
docker compose down                         # 停止全部

# ── 日志 / 状态 ──
docker compose ps
docker compose logs -f monitor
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
├── docker-compose.yml      # monitor + web
├── Dockerfile
├── web/                    # Next.js Dashboard
├── api/                    # FastAPI REST + WebSocket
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
