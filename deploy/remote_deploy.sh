#!/usr/bin/env bash
# VPS 本机部署：git pull 之后由 GitHub Actions SSH 调用（也可手动执行）。
# 默认：重建并强制重启 compose 内全部服务（monitor + api + web）。
#
# 用法（在项目根目录）：
#   ./deploy/remote_deploy.sh
#
# 环境变量（可选）：
#   COMPOSE_FILE=docker-compose.yml
#   DEPLOY_ALL_SERVICES=1          # 默认 1：忽略 .env 里的 BUILD_SERVICES，始终全量
#   BUILD_SERVICES="monitor api"   # 仅当 DEPLOY_ALL_SERVICES=0 时生效
#
# 前置：config.yaml 随仓库提供（无密钥）；密钥写在 .env

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.yml}"
ENV_FILE="${ENV_FILE:-.env}"
# 合并后自动部署默认全量；勿被 .env 里旧的 BUILD_SERVICES=monitor api 盖掉 web
ALL_SERVICES="monitor api web"
DEPLOY_ALL_SERVICES="${DEPLOY_ALL_SERVICES:-1}"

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

# .env 可能改写了 DEPLOY_ALL_SERVICES / BUILD_SERVICES；合并部署仍默认全量
if [[ "${DEPLOY_ALL_SERVICES:-1}" == "1" ]]; then
  BUILD_SERVICES="$ALL_SERVICES"
else
  BUILD_SERVICES="${BUILD_SERVICES:-$ALL_SERVICES}"
fi

log "compose=$COMPOSE_FILE  build=[$BUILD_SERVICES]  force-recreate=all"

log "构建镜像: $BUILD_SERVICES（串行，降低 VPS OOM / SSH 中断风险）"
# 并行 build web+api 易把小内存 VPS 打到 Connection reset；串行更稳
export COMPOSE_PARALLEL_LIMIT="${COMPOSE_PARALLEL_LIMIT:-1}"
# shellcheck disable=SC2086
compose build $BUILD_SERVICES

log "强制重建并重启全部服务（含 web）..."
# --force-recreate：即使镜像 tag 未变也换新容器，避免旧 web 残留
compose up -d --force-recreate --remove-orphans

log "等待健康检查（最长约 90s）..."
if wait_healthy 18; then
  compose ps
  log "monitor/api 健康检查通过"

  # 确认 web 容器在跑且能响应登录页
  if ! compose ps --status running --services 2>/dev/null | grep -qx web; then
    # 旧版 compose 无 --status 时退回 docker ps
    if ! docker ps --format '{{.Names}}' | grep -q 'binance-pump-dashboard'; then
      die "web 服务未在运行（总览 UI 不会更新）"
    fi
  fi
  if curl -sf -m 8 "http://127.0.0.1:${WEB_PORT:-3000}/login" >/dev/null 2>&1; then
    log "web :${WEB_PORT:-3000}/login OK"
  else
    log "WARN: web :${WEB_PORT:-3000}/login 无响应，请查: docker compose -f ${COMPOSE_FILE} logs web --tail 50"
  fi

  # 轻量提示：本机 :3000 正常但 443 /login 异常时，对外 HTTPS 仍可能挂
  if curl -sf -m 5 "http://127.0.0.1:${WEB_PORT:-3000}/login" >/dev/null 2>&1; then
    login443="$(curl -sk -m 5 -o /dev/null -w '%{http_code}' "https://127.0.0.1/login" -H "Host: ${HTTPS_DOMAIN:-realmanyu.com}" 2>/dev/null || echo 000)"
    if [[ "$login443" != "200" && "$login443" != "000" ]]; then
      log "WARN: :3000/login OK 但 https://127.0.0.1/login → $login443（sudo ./deploy/setup_https.sh）"
    elif [[ "$login443" == "200" ]]; then
      log "HTTPS /login OK (Host=${HTTPS_DOMAIN:-realmanyu.com})"
    fi
  fi

  log "部署成功（monitor + api + web 已重建）"
  exit 0
fi

compose ps || true
die "健康检查失败。请查日志: docker compose -f ${COMPOSE_FILE} logs monitor api web --tail 100"
