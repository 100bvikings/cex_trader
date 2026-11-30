#!/usr/bin/env bash
# VPS 本机部署：git pull 之后由 GitHub Actions SSH 调用（也可手动执行）。
# 等价于：docker compose build monitor api [web] && docker compose up -d
#
# 用法（在项目根目录）：
#   ./deploy/remote_deploy.sh
#
# 环境变量（可选）：
#   COMPOSE_FILE=docker-compose.yml   # 默认本机构建用的 compose
#   BUILD_SERVICES="monitor api"      # 默认；需要前端时设为 "monitor api web"
#   SKIP_MIGRATE=1                    # 跳过 config 迁移脚本

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.yml}"
ENV_FILE="${ENV_FILE:-.env}"
BUILD_SERVICES="${BUILD_SERVICES:-monitor api}"
SKIP_MIGRATE="${SKIP_MIGRATE:-0}"

log() { printf '[remote-deploy] %s\n' "$*"; }
die() { log "ERROR: $*" >&2; exit 1; }

command -v docker >/dev/null 2>&1 || die "docker 未安装"
[[ -f "$COMPOSE_FILE" ]] || die "找不到 $COMPOSE_FILE"
[[ -f "$ENV_FILE" ]] || die "找不到 $ENV_FILE（先 cp .env.example .env 并配置）"
[[ -f config.yaml ]] || die "找不到 config.yaml"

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

if [[ "$SKIP_MIGRATE" != "1" && -f scripts/migrate_config.py ]]; then
  log "迁移 config.yaml（幂等）..."
  if command -v python3 >/dev/null 2>&1; then
    python3 scripts/migrate_config.py || die "config.yaml 迁移失败"
  else
    compose run --rm --no-deps -v "$ROOT:/app" -w /app monitor \
      sh -c "python scripts/migrate_config.py" || die "config.yaml 迁移失败"
  fi
fi

log "构建镜像: $BUILD_SERVICES"
# shellcheck disable=SC2086
compose build $BUILD_SERVICES

log "重启服务..."
compose up -d --remove-orphans

log "等待健康检查（最长约 90s）..."
if wait_healthy 18; then
  compose ps
  log "部署成功（monitor/api 健康检查通过）"
  exit 0
fi

compose ps || true
die "健康检查失败。请查日志: docker compose -f ${COMPOSE_FILE} logs monitor api --tail 100"
