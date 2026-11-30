#!/usr/bin/env bash
# CI/CD 远程部署：由 GitHub Actions 通过 SSH 调用（也可手动执行）。
# 只拉 Docker Hub 镜像，不在主机上 build；失败自动回滚到上一个镜像 tag。
#
# 用法（在项目根目录，或由 CI 调用）：
#   ./deploy/remote_deploy.sh <image_tag>        # 例如 ci-224ed26
#
# 前置：
#   - .env 含 DOCKERHUB_USER（镜像命名空间）；IMAGE_TAG 由本脚本维护
#   - 镜像为私有仓库时主机已 docker login
#   - config.yaml 存在（迁移脚本会在容器内幂等更新它）

set -euo pipefail

TAG="${1:?用法: remote_deploy.sh <image_tag>}"

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.prod.yml}"
ENV_FILE="${ENV_FILE:-.env}"

log() { printf '[remote-deploy] %s\n' "$*"; }
die() { log "ERROR: $*" >&2; exit 1; }

command -v docker >/dev/null 2>&1 || die "docker 未安装"
[[ -f "$COMPOSE_FILE" ]] || die "找不到 $COMPOSE_FILE"
[[ -f "$ENV_FILE" ]] || die "找不到 $ENV_FILE（先 cp .env.example .env 并配置）"
[[ -f config.yaml ]] || die "找不到 config.yaml（先 cp config.example.yaml config.yaml 并配置）"

# shellcheck disable=SC1090
set -a && source "$ENV_FILE" && set +a
[[ -n "${DOCKERHUB_USER:-}" ]] || die ".env 缺少 DOCKERHUB_USER"

PREV_TAG="${IMAGE_TAG:-latest}"

set_env_kv() {
  local key="$1" val="$2"
  if grep -q "^${key}=" "$ENV_FILE"; then
    sed -i "s|^${key}=.*|${key}=${val}|" "$ENV_FILE"
  else
    echo "${key}=${val}" >>"$ENV_FILE"
  fi
}

compose() {
  DOCKERHUB_USER="$DOCKERHUB_USER" IMAGE_TAG="$1" docker compose -f "$COMPOSE_FILE" "${@:2}"
}

health_ok() {
  curl -sf "http://127.0.0.1:${HEALTH_PORT:-8080}/health" >/dev/null \
    && curl -sf "http://127.0.0.1:${API_PORT:-8000}/api/health" >/dev/null
}

wait_healthy() {
  local tries="${1:-12}"
  local wait_secs="${HEALTH_WAIT_SECONDS:-5}"
  for _ in $(seq 1 "$tries"); do
    sleep "$wait_secs"
    if health_ok; then
      return 0
    fi
  done
  return 1
}

log "部署镜像 tag: ${PREV_TAG} → ${TAG}"

log "拉取镜像..."
compose "$TAG" pull

log "迁移 config.yaml（容器内执行，幂等）..."
compose "$TAG" run --rm --no-deps monitor sh -c "cd /app && python scripts/migrate_config.py" \
  || die "config.yaml 迁移失败，未重启服务（当前仍运行 ${PREV_TAG}）"

log "重启服务..."
set_env_kv IMAGE_TAG "$TAG"
compose "$TAG" up -d --remove-orphans

log "等待健康检查（最长 60s）..."
if wait_healthy 12; then
  compose "$TAG" ps
  log "部署成功：IMAGE_TAG=${TAG}（monitor/api 健康检查通过）"
  exit 0
fi

log "健康检查失败，回滚到 ${PREV_TAG} ..."
set_env_kv IMAGE_TAG "$PREV_TAG"
compose "$PREV_TAG" up -d --remove-orphans
if wait_healthy 12; then
  die "新版本 ${TAG} 健康检查失败，已回滚到 ${PREV_TAG}（服务正常）。请查 CI 日志与: docker compose -f ${COMPOSE_FILE} logs monitor api --tail 100"
fi
die "新版本 ${TAG} 失败且回滚 ${PREV_TAG} 后仍不健康，请立即登录主机排查: docker compose -f ${COMPOSE_FILE} logs monitor api --tail 100"
