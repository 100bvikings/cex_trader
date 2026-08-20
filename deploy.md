# 部署指南

Docker Compose 三服务架构：`monitor`（写库 + 策略）→ `api`（只读 REST/WS）→ `web`（Next.js Dashboard）。

详细设计见 [design.md](design.md) §20；实施进度见 [plan.md](plan.md)。

---

## 架构

```
Browser
  └─ web:3000（Next.js，SSR + 静态）
       └─ api:8000（只读 SQLite，REST + WebSocket）
            ├─ 读：直接查 data/trades.db
            └─ 写：proxy → monitor:8081/internal/...
monitor:8080 — Live 监控、模拟盘、DB 写入、Telegram
monitor:8081 — internal write API（Compose 内网，不映射宿主机）
Event forward: monitor → POST api:8000/internal/events → WS 客户端
```

| 服务 | 容器名 | 对外端口 | 职责 |
|------|--------|----------|------|
| `monitor` | binance-pump-monitor | 8080 | WebSocket ticker、策略、SQLite 写入、健康检查 |
| `api` | binance-pump-api | 8000 | Dashboard REST/WS（只读），写请求转发 monitor |
| `web` | binance-pump-dashboard | 3000 | Next.js 前端，服务端请求走 `API_INTERNAL_URL` |

---

## 首次部署

```bash
cd /path/to/money

# 1. 环境变量（必须）
cp .env.example .env
# 编辑 .env：TELEGRAM_BOT_TOKEN、TELEGRAM_CHAT_ID 等

# 2. 主配置（必须，仓库不跟踪 config.yaml）
# 从已有环境复制或按 design.md 创建 config.yaml
# 编辑 config.yaml：
#   dashboard.auth.username / password
#   runtime.api_mode: external
#   runtime.internal_api_secret（生产环境务必修改）

# 3. 构建并启动
docker compose up -d --build

# 4. 健康检查
curl http://localhost:8080/health          # monitor
curl http://localhost:8000/api/health        # api（应返回 mode: api-readonly）
curl -I http://localhost:3000                # web（307 → 登录页正常）

# 5. 浏览器登录
open http://localhost:3000
# 登录后 middleware 会设置 dashboard_auth cookie（SSR 需要）
```

---

## config.yaml 关键项（external 模式）

Docker 部署时使用 `runtime.api_mode: external`（默认推荐）：

```yaml
runtime:
  api_mode: external
  internal_api_port: 8081
  monitor_internal_url: http://monitor:8081
  event_forward_url: http://api:8000/internal/events
  internal_api_secret: change-me-in-production   # 生产必改

dashboard:
  auth:
    enabled: true
    username: admin
    password: change_me_strong_password
```

本地单进程开发可改为 `api_mode: embedded`，由 `monitor.py` 内嵌 `:8000`，无需单独起 `api` 容器。

---

## 日常运维

### 构建与重启

```bash
# 全量重建并启动（代码变更后）
docker compose up -d --build

# 仅重建某个服务
docker compose up -d --build api
docker compose up -d --build web
docker compose up -d --build monitor

# 重启（无镜像变更）
docker compose restart monitor
docker compose restart api
docker compose restart

# 停止
docker compose down
```

| 变更类型 | 命令 |
|----------|------|
| 改 Python / monitor 逻辑 | `docker compose up -d --build monitor api` |
| 改 `config.yaml` | `docker compose restart monitor api` |
| 改 `.env` 中 `MONITOR_ARGS` | `docker compose up -d --build monitor` |
| 改 `NEXT_PUBLIC_*` | `docker compose up -d --build web` |
| 改 web 前端 | `docker compose up -d --build web` |

### 日志与状态

```bash
docker compose ps
docker compose logs -f monitor
docker compose logs -f api
docker compose logs -f web
tail -f logs/monitor.log
```

### 一次性任务（回测 / 分析 / Telegram）

```bash
docker compose run --rm monitor test-telegram
docker compose run --rm monitor backtest run --aggressive --symbol TUTUSDT --start 2026-08-03 --end 2026-08-10
docker compose run --rm monitor analysis summary --mode paper
```

---

## VPS 公网部署

1. 防火墙放行：`3000`（Dashboard）、`8000`（API/WS，浏览器直连时）、`8080`（可选，仅运维健康检查）。
2. `.env` 中设置浏览器可达地址：

```bash
NEXT_PUBLIC_API_URL=http://YOUR_VPS_IP:8000
NEXT_PUBLIC_WS_URL=ws://YOUR_VPS_IP:8000
```

3. 重建 web：`docker compose up -d --build web`
4. 生产 checklist：
   - [ ] `dashboard.auth.password` 已改强密码
   - [ ] `runtime.internal_api_secret` 已改随机串
   - [ ] `.env` 未提交到 git
   - [ ] `config.yaml` 未提交到 git

---

## 数据持久化

以下目录通过 volume 挂载，容器重建不丢数据：

| 路径 | 内容 |
|------|------|
| `data/trades.db` | 告警、交易、持仓、余额 |
| `data/backtest_reports/` | 回测报告 |
| `logs/` | 运行日志 |
| `config.yaml` | 策略与 Dashboard 配置 |

---

## 故障排查

| 现象 | 可能原因 | 处理 |
|------|----------|------|
| Dashboard 空白 / 401 | 未登录或 cookie 过期 | 重新登录 `:3000` |
| API 写操作失败 | monitor internal 未就绪 | `docker compose logs monitor`，确认 `:8081` 已启动 |
| WS 无推送 | event forward 失败 | 检查 `event_forward_url`、`internal_api_secret` 两端一致 |
| `api` unhealthy | DB 只读或路径错误 | 确认 `data/` 挂载、`monitor` 先启动 |
| 改 config 不生效 | 仅 restart web | 需 `restart monitor api` |

---

## systemd（非 Docker）

参考 `deploy/monitor.service`。Docker 部署以根目录 `docker-compose.yml` 为准，不再使用 `deploy/docker-compose.yml`。
