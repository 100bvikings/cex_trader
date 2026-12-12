# 部署指南

Docker Compose 三服务：`monitor`（写库 + 策略）→ `api`（只读 REST/WS）→ `web`（Next.js Dashboard）。

- 本地开发 / 本机构建：根目录 `docker-compose.yml`
- 推 Docker Hub 后在 AWS 只拉镜像跑：`docker-compose.prod.yml`

详细设计见 [design.md](design.md) §20。

---

## 架构

```
Browser
  └─ web:3000（Next.js，SSR + 静态；浏览器 API 走同源代理）
       └─ api:8000（只读 SQLite，REST + WebSocket）
            ├─ 读：直接查 data/trades.db
            └─ 写：proxy → monitor:8081/internal/...
monitor:8080 — Live 监控、模拟盘、DB 写入、Telegram
monitor:8081 — internal write API（Compose 内网，不映射宿主机）
Event forward: monitor → POST api:8000/internal/events → WS 客户端
```

| 服务 | 镜像 | 容器名 | 对外端口 | 职责 |
|------|------|--------|----------|------|
| `monitor` | `binance-pump-monitor` | binance-pump-monitor | 8080 | WebSocket ticker、策略、SQLite 写入、健康检查 |
| `api` | 同上（不同 command） | binance-pump-api | 8000 | Dashboard REST/WS（只读），写请求转发 monitor |
| `web` | `binance-pump-web` | binance-pump-dashboard | 3000 | Next.js 前端，服务端请求走 `API_INTERNAL_URL` |

两个镜像即可跑完全部服务：Python 镜像同时充当 monitor / api。

---

## 〇、CI/CD 自动部署（GitHub Actions）

合并 / 推送到 `main` 后自动部署，流程（`.github/workflows/deploy.yml`）：

```
push main → Actions SSH 到 VPS
         → git reset --hard origin/main（丢掉 VPS 脏文件，保留 .env/data/logs）
         → DEPLOY_ALL_SERVICES=1 ./deploy/remote_deploy.sh
              → docker compose build monitor api web
              → docker compose up -d --force-recreate（全部服务）
              → 健康检查 monitor:8080 / api:8000，并确认 web :3000
```

默认在 **VPS 本机 build**（`docker-compose.yml`）并**强制重建重启全部服务**（monitor + api + web）。  
`.env` 里的 `BUILD_SERVICES=monitor api` **不再**影响合并后自动部署（避免漏掉 web）。  
仅手动调试后端时可：`DEPLOY_ALL_SERVICES=0 BUILD_SERVICES="monitor api" ./deploy/remote_deploy.sh`。

> 若 Deploy 日志出现 `local changes would be overwritten by merge`，说明旧流程被 VPS 脏工作树挡住；现行 workflow 已改为 `reset --hard` + `git clean`（不删 `.env` / `data` / `logs`）。

### 0.1 一次性配置（配好后 merge 就会自动部署）

**① 生成专用部署密钥（不要复用个人密钥）：**

```bash
ssh-keygen -t ed25519 -f deploy_key -N "" -C "github-actions-deploy"
# 在 VPS 上追加公钥：
cat deploy_key.pub >> ~/.ssh/authorized_keys
```

**② GitHub 仓库 → Settings → Secrets and variables → Actions，添加：**

| Secret | 值 | 必填 |
|--------|----|------|
| `VPS_HOST` | VPS IP 或域名（如 `realmanyu.com`） | ✅ |
| `VPS_USER` | SSH 用户（如 `ubuntu`） | ✅ |
| `VPS_SSH_KEY` | `deploy_key` **私钥全文**（含 BEGIN/END） | ✅ |
| `VPS_PORT` | SSH 端口 | 默认 22 |
| `VPS_DEPLOY_DIR` | 项目目录 | 默认 `$HOME/money` |

> 私钥只贴进 GitHub Secrets，不要发到聊天。配好后本地 `deploy_key` 私钥可删。

**③ VPS 前置条件：**

- 项目目录是 git 仓库，能无交互 `git pull origin main`（已配 GitHub 凭据或 deploy key）
- 当前跟踪 `main`；`config.yaml` 随仓库提供（无密钥）
- `.env` 已填 `DASHBOARD_*` / `TELEGRAM_*` / `INTERNAL_API_SECRET`
- 已安装 Docker Compose 插件

### 0.2 怎么触发

| 方式 | 操作 |
|------|------|
| 自动 | 任意 PR **merge 进 `main`**，或直接 push 到 `main` |
| 手动 | GitHub → **Actions** → **Deploy** → **Run workflow** |

部署结果看 Actions 日志里 `[remote-deploy]` 输出。VPS 上也可手动：`./deploy/remote_deploy.sh`。

---


## 一、本地首次部署（本机构建）

```bash
cd /path/to/money

# 1. 环境变量（必须；敏感项全部在这里）
cp .env.example .env
# 编辑 .env：
#   DASHBOARD_USERNAME / DASHBOARD_PASSWORD
#   TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID
#   INTERNAL_API_SECRET（生产：openssl rand -hex 32）

# 2. 策略配置已入库：直接使用仓库中的 config.yaml（无需再改密）

# 3. 构建并启动
docker compose up -d --build

# 4. 健康检查
curl http://localhost:8080/health            # monitor
curl http://localhost:8000/api/health          # api（应返回 mode: api-readonly）
curl -I http://localhost:3000                  # web（307 → 登录页正常）

# 5. 浏览器
open http://localhost:3000
```

### 敏感项 → 环境变量

| 环境变量 | 用途 |
|----------|------|
| `DASHBOARD_USERNAME` / `DASHBOARD_PASSWORD` | Dashboard Basic Auth |
| `DASHBOARD_AUTH_ENABLED` | 是否启用登录（可选，默认 true） |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` / `TELEGRAM_ENABLED` | Telegram 告警 |
| `INTERNAL_API_SECRET` | monitor ↔ api 内部通信 |

`config.yaml` 中的 `runtime.api_mode: external` 等非敏感项保持入库即可。本地单进程开发可改为 `api_mode: embedded`，由 `monitor.py` 内嵌 `:8000`，无需单独起 `api` 容器。

---

## 二、打包镜像并上传 Docker Hub

目标：在开发机 build → 打标签 → push 到 Docker Hub；AWS 上只 `pull`，不装源码、不 build。

### 2.1 准备 Docker Hub

1. 注册 / 登录 [https://hub.docker.com](https://hub.docker.com)
2. 记下用户名，下文用 `YOUR_DOCKERHUB_USER` 代替（例如 `viking`）
3. （可选）在 Hub 上创建两个仓库，也可首次 `push` 时自动创建：
   - `YOUR_DOCKERHUB_USER/binance-pump-monitor`
   - `YOUR_DOCKERHUB_USER/binance-pump-web`
4. 若仓库设为 **Private**，AWS 主机上也要 `docker login`

### 2.2 本机登录

```bash
docker login
# Username: YOUR_DOCKERHUB_USER
# Password: 使用 Access Token（推荐：Hub → Account Settings → Personal access tokens）
```

### 2.3 构建两个镜像（必须打成 linux/amd64）

Lightsail / 多数 AWS Linux 主机是 **amd64**。若在 Apple Silicon（M1/M2/M3）上默认 build，会得到 **arm64**，pull 后启动会报：

`The requested image's platform (linux/arm64) does not match the detected host platform (linux/amd64...)`

Dockerfile 不要写死 `FROM --platform=linux/amd64`（会触发 `FromPlatformFlagConstDisallowed`）。平台在 **build 命令**里指定：

```bash
export DOCKERHUB_USER=YOUR_DOCKERHUB_USER
export IMAGE_TAG=latest   # 或日期 / git sha

# 一次性：启用 buildx（Docker Desktop 一般已自带）
docker buildx create --name multi --use 2>/dev/null || docker buildx use multi

# Python：monitor + api 共用 → 直接推到 Hub（推荐）
docker buildx build --platform linux/amd64 \
  -t ${DOCKERHUB_USER}/binance-pump-monitor:${IMAGE_TAG} \
  -t ${DOCKERHUB_USER}/binance-pump-monitor:latest \
  --push .

# Next.js Dashboard
docker buildx build --platform linux/amd64 \
  --build-arg NEXT_PUBLIC_WS_PORT=8000 \
  -t ${DOCKERHUB_USER}/binance-pump-web:${IMAGE_TAG} \
  -t ${DOCKERHUB_USER}/binance-pump-web:latest \
  --push ./web
```

若不用 `--push`、只在本机落盘再 push：

```bash
docker buildx build --platform linux/amd64 --load \
  -t ${DOCKERHUB_USER}/binance-pump-monitor:${IMAGE_TAG} .
docker buildx build --platform linux/amd64 --load \
  --build-arg NEXT_PUBLIC_WS_PORT=8000 \
  -t ${DOCKERHUB_USER}/binance-pump-web:${IMAGE_TAG} ./web

docker push ${DOCKERHUB_USER}/binance-pump-monitor:${IMAGE_TAG}
docker push ${DOCKERHUB_USER}/binance-pump-web:${IMAGE_TAG}
# 需要 latest 时再 tag + push
```

本机构建后确认架构（应为 `amd64`）：

```bash
docker image inspect ${DOCKERHUB_USER}/binance-pump-monitor:latest \
  --format '{{.Os}}/{{.Architecture}}'
# 期望输出：linux/amd64
```

### 2.4 推送到 Docker Hub

若上一步已用 `buildx ... --push`，可跳过。否则：

```bash
docker push ${DOCKERHUB_USER}/binance-pump-monitor:${IMAGE_TAG}
docker push ${DOCKERHUB_USER}/binance-pump-monitor:latest
docker push ${DOCKERHUB_USER}/binance-pump-web:${IMAGE_TAG}
docker push ${DOCKERHUB_USER}/binance-pump-web:latest
```

验证：打开 `https://hub.docker.com/r/YOUR_DOCKERHUB_USER/binance-pump-monitor` 应能看到 tags。

### 2.5 版本建议

| 做法 | 说明 |
|------|------|
| 同时推 `latest` + 带日期/sha 的 tag | AWS 可钉死版本，回滚方便 |
| 私有仓库 | 镜像含策略逻辑时更安全；主机需 `docker login` |
| 勿把 `.env` 打进镜像 | 已由 `.dockerignore` 排除 `.env`；`config.yaml` 无密钥、可入库并挂载；密钥一律走 `.env` |
| 始终 `--platform linux/amd64` | 与 Lightsail x86 一致；Mac ARM 上会走模拟构建，稍慢属正常 |

---

## 三、在 AWS / Lightsail 主机上运行

以下以 **Lightsail 或 EC2（Ubuntu 22.04 / 24.04，amd64）** 为例。

### 3.1 创建 EC2

1. AWS Console → EC2 → Launch instance
2. 建议配置：
   - **AMI**：Ubuntu Server 22.04/24.04 LTS
   - **实例类型**：`t3.small` 起（内存建议 ≥ 2GB；监控 + Next 偏吃内存）
   - **存储**：≥ 20GB gp3
   - **密钥对**：创建并下载 `.pem`，本地 `chmod 400 your-key.pem`
3. **安全组入站规则**（先能跑通，再按需收紧）：

| 类型 | 端口 | 来源 | 用途 |
|------|------|------|------|
| SSH | 22 | 你的公网 IP /32 | 登录 |
| Custom TCP | 3000 | 0.0.0.0/0 或仅你的 IP | Dashboard |
| Custom TCP | 8000 | 0.0.0.0/0 或仅你的 IP | API / WebSocket |
| Custom TCP | 8080 | 仅你的 IP（可选） | monitor 健康检查 |

出站保持默认放行（访问 Binance、Telegram、Docker Hub）。

4. 启动后记下 **公网 IP**（或绑定 Elastic IP，避免重启变 IP）。

### 3.2 SSH 登录并安装 Docker

```bash
ssh -i /path/to/your-key.pem ubuntu@YOUR_EC2_PUBLIC_IP
```

Ubuntu：

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc

echo \
  "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] \
  https://download.docker.com/linux/ubuntu \
  $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
  | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null

sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
sudo usermod -aG docker ubuntu
# 重新登录 SSH 使 docker 组生效
exit
```

重新登录后确认：

```bash
ssh -i /path/to/your-key.pem ubuntu@YOUR_EC2_PUBLIC_IP
docker version
docker compose version
```

Amazon Linux 2023 可改用：

```bash
sudo dnf install -y docker
sudo systemctl enable --now docker
sudo usermod -aG docker ec2-user
# 安装 compose 插件：https://docs.docker.com/compose/install/linux/
```

### 3.3 在主机上准备运行目录（无需完整源码）

镜像已在 Hub 时，主机只需配置与数据目录：

```bash
mkdir -p ~/money/{data,logs,data/backtest_reports}
cd ~/money
```

用 `scp` 从开发机拷必要文件：

```bash
# 在开发机执行
scp -i /path/to/your-key.pem \
  docker-compose.prod.yml \
  .env.example \
  config.yaml \
  ubuntu@YOUR_EC2_PUBLIC_IP:~/money/
```

或在 EC2 上 `git clone` 整个仓库后只用 `docker-compose.prod.yml`（同样不需要本机构建）。

### 3.4 配置密钥与环境

```bash
cd ~/money
cp .env.example .env
nano .env
```

`.env` 至少设置：

```bash
DOCKERHUB_USER=YOUR_DOCKERHUB_USER
IMAGE_TAG=latest

TELEGRAM_ENABLED=true
TELEGRAM_BOT_TOKEN=你的_bot_token
TELEGRAM_CHAT_ID=你的_chat_id

# 可选：妖币模式
# MONITOR_ARGS=--aggressive

HEALTH_PORT=8080
API_PORT=8000
WEB_PORT=3000
```

说明：浏览器请求走 Dashboard 同源代理；WebSocket 使用 **同 hostname + `API_PORT`（默认 8000）**。安全组需放行 3000 与 8000。若改了 `API_PORT`，需用对应 `NEXT_PUBLIC_WS_PORT` **重新 build 并推送** web 镜像。

确认 `.env` 已填敏感项（无需再改 `config.yaml` 里的密码）：

```bash
DASHBOARD_USERNAME=admin
DASHBOARD_PASSWORD=换成强密码
TELEGRAM_BOT_TOKEN=...
TELEGRAM_CHAT_ID=...
INTERNAL_API_SECRET=$(openssl rand -hex 32)
```

### 3.5 登录 Hub（私有镜像必做；公有可跳过）

```bash
docker login
```

### 3.6 拉取并启动

```bash
cd ~/money
docker compose -f docker-compose.prod.yml pull
docker compose -f docker-compose.prod.yml up -d
docker compose -f docker-compose.prod.yml ps
```

**已在主机 build 镜像时**（不经过 Hub pull），`git pull` 后可直接：

```bash
cd ~/money
git pull
./deploy/aws-redeploy.sh
```

脚本会：读取 `.env` 的 `IMAGE_TAG`（如 `0.2`）→ 自动 bump 为 `0.3` → build monitor/web → push 到 `100bviking/*` → 更新 `.env` → `compose up -d`。需事先 `docker login`。

### 3.7 验证

在 EC2 上：

```bash
curl -s http://127.0.0.1:8080/health
curl -s http://127.0.0.1:8000/api/health
curl -sI http://127.0.0.1:3000
```

在本地浏览器打开：

```text
http://YOUR_EC2_PUBLIC_IP:3000
```

用 `.env` 里的 `DASHBOARD_USERNAME` / `DASHBOARD_PASSWORD` 登录。

### 3.8 更新镜像（发新版本后）

开发机重新 build + push 后，在 AWS：

```bash
cd ~/money
# 若钉死了 IMAGE_TAG，先改 .env 里的 IMAGE_TAG
docker compose -f docker-compose.prod.yml pull
docker compose -f docker-compose.prod.yml up -d
```

只改 `config.yaml` / `.env`（非镜像内变量）时：

```bash
docker compose -f docker-compose.prod.yml restart monitor api
# .env 中 MONITOR_ARGS 等变更后建议：
docker compose -f docker-compose.prod.yml up -d
```

### 3.9 日志与数据

```bash
docker compose -f docker-compose.prod.yml logs -f monitor
docker compose -f docker-compose.prod.yml logs -f api
docker compose -f docker-compose.prod.yml logs -f web
```

| 宿主机路径 | 内容 |
|------------|------|
| `~/money/data/trades.db` | 告警、交易、持仓 |
| `~/money/logs/` | 运行日志 |
| `~/money/config.yaml` | 策略配置（无密钥，可入库） |

备份重点：`data/` + `.env`（不要提交含密钥的 `.env`）。

---

## 四、生产 checklist

- [ ] Docker Hub 两个镜像已 push，且 tag 明确
- [ ] EC2 安全组仅对必要 IP 开放 22；3000/8000 按暴露策略收紧
- [ ] `.env` 中 `DASHBOARD_PASSWORD` 已改强密码
- [ ] `.env` 中 `INTERNAL_API_SECRET` 已改随机串
- [ ] `.env` 仅存在于主机，未提交 git（`config.yaml` 可入库）
- [ ] 已验证 `/health`、`/api/health`、Dashboard 登录
- [ ] Telegram `test-telegram`（可选）：

```bash
docker compose -f docker-compose.prod.yml run --rm monitor test-telegram
```

---

## 五、日常运维（本地 compose）

### 构建与重启

```bash
docker compose up -d --build
docker compose up -d --build api
docker compose up -d --build web
docker compose up -d --build monitor
docker compose restart monitor
docker compose restart api
docker compose down
```

| 变更类型 | 命令 |
|----------|------|
| 改 Python / monitor 逻辑 | `docker compose up -d --build monitor api` |
| 改 `config.yaml` | `docker compose restart monitor api` |
| 改 `.env` 中 `MONITOR_ARGS` | `docker compose up -d --build monitor` |
| 改 web / `NEXT_PUBLIC_WS_PORT` | `docker compose up -d --build web` |

### 日志

```bash
docker compose ps
docker compose logs -f monitor
docker compose logs -f api
docker compose logs -f web
tail -f logs/monitor.log
```

### 一次性任务

```bash
docker compose run --rm monitor test-telegram
docker compose run --rm monitor backtest run --aggressive --symbol TUTUSDT --start 2026-08-03 --end 2026-08-10
docker compose run --rm monitor analysis summary --mode paper
```

---

## 六、数据持久化

| 路径 | 内容 |
|------|------|
| `data/trades.db` | 告警、交易、持仓、余额 |
| `data/backtest_reports/` | 回测报告 |
| `logs/` | 运行日志 |
| `config.yaml` | 策略配置（可提交 git；密钥走 `.env`） |
| `config.example.yaml` | 与 `config.yaml` 同步的兼容副本 |

容器重建不丢上述挂载内容。

---

## 七、故障排查

| 现象 | 可能原因 | 处理 |
|------|----------|------|
| **Application error: a client-side exception…**（域名 HTTPS） | nginx `location /` 里 `proxy_pass` 与 `try_files … =404` 并存（或只有 `location = /`），`/login` 与 `/_next/static/*` 404 | 对照 `deploy/nginx/dashboard.conf.example`：用前缀 `location /` 反代 `:3000`，**不要**在同块写 `try_files`；改完 `nginx -t && systemctl reload nginx` |
| `/` 能开、登录页 nginx 404 | 同上（常见是 `try_files` 抢在 `proxy_pass` 前返回 404） | 同上；可用 `curl -I http://127.0.0.1:3000/login`（应 200）对比 `curl -Ik https://域名/login` |
| Dashboard 空白 / 401 | 未登录或 cookie 过期 | 重新登录 `:3000` |
| API 写操作失败 | monitor internal 未就绪 | `logs monitor`，确认 `:8081` |
| WS 无推送 | 安全组未放行 8000，或 event forward 失败 | 查 SG、`event_forward_url`、两端 `internal_api_secret` |
| `api` unhealthy | DB 路径或挂载错误 | 确认 `data/` 挂载、`monitor` 先启动 |
| `pull` 失败 | 未 login / 仓库名错误 | `docker login`；核对 `DOCKERHUB_USER` |
| platform mismatch（arm64 vs amd64） | Mac 打了 arm64 镜像，Lightsail 是 amd64 | 本机用 `--platform linux/amd64` 重新 buildx + push，主机 `pull` 后再 `up -d` |
| 改 config 不生效 | 只 restart 了 web | 需 `restart monitor api` |
| 内存不足 OOM | 实例过小 | 升到 ≥2GB，或 `docker stats` 排查 |

---

## 八、HTTPS（Let's Encrypt + nginx）

推荐入口：`https://realmanyu.com/`（443）。Docker 端口默认只绑 `127.0.0.1`，由 nginx 反代。

```bash
# 在 VPS 项目根（需 sudo；域名 DNS 已指向本机）
sudo DOMAIN=realmanyu.com ./deploy/setup_https.sh
# 或 GitHub Actions → Setup HTTPS → Run workflow
```

要点：
1. 证书目录：`/etc/letsencrypt/live/<DOMAIN>/`；`certbot.timer` 自动续期并 reload nginx。
2. 站点配置：`deploy/nginx/realmanyu.com.conf`（`/ws/` → `:8000`，`/` → `:3000`）。
3. 云安全组放行 **80/443**；收回公网 **3000/8000/8080**。
4. 浏览器请改用 `https://域名/`，勿再依赖 `http://域名:3000`。

与本机 VPN（如 AmneziaWG / `awg-quick`）共用 443：**不冲突**。  
Dashboard 走 **TCP 443**（nginx）；VPN 常见为 **UDP 443**（本机 iptables 再转到内部端口）。二者协议不同，可同机同端口号并存，无需把网站改到 8443。

其它加固：SSH 限制来源 IP；轮换 Dashboard/Telegram 密钥；磁盘告警。

---

## systemd（非 Docker）

参考 `deploy/monitor.service`。Docker 部署以根目录 `docker-compose.yml` / `docker-compose.prod.yml` 为准，不再使用已移除的 `deploy/docker-compose.yml`。
