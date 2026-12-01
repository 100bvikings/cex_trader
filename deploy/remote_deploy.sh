#!/usr/bin/env bash
# VPS 本机部署：git pull 之后由 GitHub Actions SSH 调用（也可手动执行）。
# 等价于：docker compose build monitor api [web] && docker compose up -d
#
# 用法（在项目根目录）：
#   ./deploy/remote_deploy.sh
#
# 环境变量（可选）：
#   COMPOSE_FILE=docker-compose.yml   # 默认本机构建用的 compose
#   BUILD_SERVICES="monitor api web"  # 默认三者都重建；可在 .env 覆盖
#
# 前置：config.yaml 随仓库提供（无密钥）；密钥写在 .env

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.yml}"
ENV_FILE="${ENV_FILE:-.env}"
# 默认包含 web：Dashboard UI 变更否则不会出现在线上
BUILD_SERVICES="${BUILD_SERVICES:-monitor api web}"

log() { printf '[remote-deploy] %s\n' "$*"; }
die() { log "ERROR: $*" >&2; exit 1; }

command -v docker >/dev/null 2>&1 || die "docker 未安装"
[[ -f "$COMPOSE_FILE" ]] || die "找不到 $COMPOSE_FILE"
[[ -f "$ENV_FILE" ]] || die "找不到 $ENV_FILE（先 cp .env.example .env 并配置）"
[[ -f config.yaml ]] || die "找不到 config.yaml（git pull 后应已存在；密钥请写在 .env）"

compose() {
  docker compose -f "$COMPOSE_FILE" "$@"
}

health_ok() {
  curl -sf "http://127.0.0.1:${HEALTH_PORT:-8080}/health" >/dev/null \
    && curl -sf "http://127.0.0.1:${API_PORT:-8000}/api/health" >/dev/null
}

wait_healthy() {
  local tries="${1:-18}"
  local wait_secs="${HEALTH_WAIT_SECONDS:-5}"
  for _ in $(seq 1 "$tries"); do
    sleep "$wait_secs"
    if health_ok; then
      return 0
    fi
  done
  return 1
}

# shellcheck disable=SC1090
set -a && source "$ENV_FILE" && set +a

log "compose=$COMPOSE_FILE  build=[$BUILD_SERVICES]"

log "构建镜像: $BUILD_SERVICES"
# shellcheck disable=SC2086
compose build $BUILD_SERVICES

log "重启服务..."
compose up -d --remove-orphans

log "等待健康检查（最长约 90s）..."
if wait_healthy 18; then
  compose ps
  log "monitor/api 健康检查通过"

  # Dashboard 经 nginx HTTPS 反代时：必须是 location / 而不是 location = /
  # 否则 /login、/_next/static 404，浏览器表现为 Next.js Application error。
  if [[ "${FIX_NGINX_PROXY:-1}" != "0" && -x "$ROOT/deploy/fix-nginx-proxy.sh" ]]; then
    log "检查 / 修复 nginx → :3000 反代…"
    if "$ROOT/deploy/fix-nginx-proxy.sh"; then
      log "nginx 反代检查完成"
    else
      log "WARN: nginx 反代仍异常（不影响容器部署）。见 deploy/nginx/dashboard.conf.example"
    fi
  fi

  # 额外提示：本机 :3000 正常但 443 /login 404 时，站点对外仍会挂
  if curl -sf -m 5 "http://127.0.0.1:${WEB_PORT:-3000}/login" >/dev/null 2>&1; then
    login443="$(curl -sk -m 5 -o /dev/null -w '%{http_code}' "https://127.0.0.1/login" 2>/dev/null || echo 000)"
    if [[ "$login443" != "200" && "$login443" != "000" ]]; then
      log "WARN: :3000/login OK 但 https://127.0.0.1/login → $login443（nginx 未正确反代）"
    fi
  fi

  log "部署成功"
  exit 0
fi

compose ps || true
die "健康检查失败。请查日志: docker compose -f ${COMPOSE_FILE} logs monitor api --tail 100"
