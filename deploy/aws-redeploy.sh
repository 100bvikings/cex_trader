#!/usr/bin/env bash
# AWS 主机：git pull 之后执行，自动 bump 镜像 tag → build → push → 重启 compose。
#
# 用法（在项目根目录）：
#   ./deploy/aws-redeploy.sh
#
# 前置：
#   - 已 docker login（推送 Hub 需要）
#   - .env 含 TELEGRAM_* 等；脚本会维护 DOCKERHUB_USER / IMAGE_TAG
#
# 环境变量（可选覆盖）：
#   DOCKERHUB_USER=100bviking   默认 100bviking
#   API_PORT=8000               用于 web 构建 NEXT_PUBLIC_WS_PORT
#   PUSH_LATEST=1               同时 push :latest（默认 0，只 push 版本 tag）

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.prod.yml}"
ENV_FILE="${ENV_FILE:-.env}"
PUSH_LATEST="${PUSH_LATEST:-0}"

log() { printf '[aws-redeploy] %s\n' "$*"; }
die() { log "ERROR: $*" >&2; exit 1; }

command -v docker >/dev/null 2>&1 || die "docker 未安装"
[[ -f "$COMPOSE_FILE" ]] || die "找不到 $COMPOSE_FILE"
[[ -f Dockerfile ]] || die "请在项目根目录运行（缺少 Dockerfile）"
[[ -d web ]] || die "缺少 web/ 目录"

# shellcheck disable=SC1090
[[ -f "$ENV_FILE" ]] && set -a && source "$ENV_FILE" && set +a

DOCKERHUB_USER="${DOCKERHUB_USER:-100bviking}"
API_PORT="${API_PORT:-8000}"

current_tag="${IMAGE_TAG:-0.1}"
if [[ ! "$current_tag" =~ ^[0-9]+\.[0-9]+$ ]]; then
  die "IMAGE_TAG 须为 major.minor（当前: ${current_tag}）"
fi

major="${current_tag%%.*}"
minor="${current_tag##*.}"
new_tag="${major}.$((minor + 1))"

log "Docker Hub user: ${DOCKERHUB_USER}"
log "镜像版本: ${current_tag} → ${new_tag}"

set_env_kv() {
  local key="$1" val="$2"
  if [[ -f "$ENV_FILE" ]] && grep -q "^${key}=" "$ENV_FILE"; then
    sed -i "s|^${key}=.*|${key}=${val}|" "$ENV_FILE"
  else
    echo "${key}=${val}" >>"$ENV_FILE"
  fi
}

set_env_kv DOCKERHUB_USER "$DOCKERHUB_USER"
set_env_kv IMAGE_TAG "$new_tag"

# compose 读取更新后的 tag
export DOCKERHUB_USER IMAGE_TAG="$new_tag"

MONITOR_IMAGE="${DOCKERHUB_USER}/binance-pump-monitor:${new_tag}"
WEB_IMAGE="${DOCKERHUB_USER}/binance-pump-web:${new_tag}"

log "构建 monitor/api 镜像: ${MONITOR_IMAGE}"
docker build -t "$MONITOR_IMAGE" .

if [[ "$PUSH_LATEST" == "1" ]]; then
  docker tag "$MONITOR_IMAGE" "${DOCKERHUB_USER}/binance-pump-monitor:latest"
fi

log "构建 web 镜像: ${WEB_IMAGE} (WS port=${API_PORT})"
docker build \
  --build-arg "NEXT_PUBLIC_WS_PORT=${API_PORT}" \
  -t "$WEB_IMAGE" \
  ./web

if [[ "$PUSH_LATEST" == "1" ]]; then
  docker tag "$WEB_IMAGE" "${DOCKERHUB_USER}/binance-pump-web:latest"
fi

log "推送镜像到 Docker Hub..."
docker push "$MONITOR_IMAGE"
docker push "$WEB_IMAGE"
if [[ "$PUSH_LATEST" == "1" ]]; then
  docker push "${DOCKERHUB_USER}/binance-pump-monitor:latest"
  docker push "${DOCKERHUB_USER}/binance-pump-web:latest"
fi

log "重启服务 (IMAGE_TAG=${new_tag})..."
docker compose -f "$COMPOSE_FILE" up -d --remove-orphans

log "等待健康检查..."
sleep 5
docker compose -f "$COMPOSE_FILE" ps

if curl -sf "http://127.0.0.1:${HEALTH_PORT:-8080}/health" >/dev/null; then
  log "monitor health OK"
else
  log "WARN: monitor health 检查失败，请查日志: docker compose -f ${COMPOSE_FILE} logs monitor --tail 50"
fi

if curl -sf "http://127.0.0.1:${API_PORT}/api/health" >/dev/null; then
  log "api health OK"
else
  log "WARN: api health 检查失败，请查日志: docker compose -f ${COMPOSE_FILE} logs api --tail 50"
fi

log "完成。当前 IMAGE_TAG=${new_tag}（已写入 ${ENV_FILE}）"
