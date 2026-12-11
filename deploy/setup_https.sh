#!/usr/bin/env bash
# 在 VPS 上为域名申请/续期 Let's Encrypt 证书并启用 nginx HTTPS。
#
# 用法（项目根目录）：
#   sudo DOMAIN=realmanyu.com ./deploy/setup_https.sh
#
# 环境变量：
#   DOMAIN              主域名（默认 realmanyu.com）
#   EXTRA_DOMAINS       额外域名，空格分隔（默认空；有 DNS 时可设 "www.realmanyu.com"）
#   LETSENCRYPT_EMAIL   可选；不设则 --register-unsafely-without-email
#   SKIP_CERTBOT=0      设 1 则只装 nginx 配置、不申请证书
#   SKIP_COMPOSE=0      设 1 则不重启 docker compose
#   COMPOSE_FILE / ENV_FILE  同 remote_deploy.sh

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

DOMAIN="${DOMAIN:-realmanyu.com}"
EXTRA_DOMAINS="${EXTRA_DOMAINS:-}"
SKIP_CERTBOT="${SKIP_CERTBOT:-0}"
SKIP_COMPOSE="${SKIP_COMPOSE:-0}"
COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.yml}"
ENV_FILE="${ENV_FILE:-.env}"
NGINX_SRC="$ROOT/deploy/nginx/realmanyu.com.conf"
NGINX_AVAILABLE="/etc/nginx/sites-available/${DOMAIN}"
NGINX_ENABLED="/etc/nginx/sites-enabled/${DOMAIN}"
WEBROOT="/var/www/certbot"

log() { printf '[setup-https] %s\n' "$*"; }
die() { log "ERROR: $*" >&2; exit 1; }

need_cmd() { command -v "$1" >/dev/null 2>&1 || die "缺少命令: $1"; }

[[ "$(id -u)" -eq 0 ]] || die "请用 sudo 运行（需要写 /etc/nginx 与 certbot）"
need_cmd nginx
need_cmd curl
need_cmd openssl
[[ -f "$NGINX_SRC" ]] || die "找不到 $NGINX_SRC"

export DEBIAN_FRONTEND=noninteractive
if ! command -v certbot >/dev/null 2>&1; then
  log "安装 certbot..."
  apt-get update -y
  apt-get install -y certbot python3-certbot-nginx
fi

mkdir -p /etc/letsencrypt
if [[ ! -f /etc/letsencrypt/options-ssl-nginx.conf ]]; then
  log "写入 options-ssl-nginx.conf..."
  cat >/etc/letsencrypt/options-ssl-nginx.conf <<'EOF'
ssl_session_cache shared:le_nginx_SSL:10m;
ssl_session_timeout 1440m;
ssl_session_tickets off;
ssl_protocols TLSv1.2 TLSv1.3;
ssl_prefer_server_ciphers off;
ssl_ciphers "ECDHE-ECDSA-AES128-GCM-SHA256:ECDHE-RSA-AES128-GCM-SHA256:ECDHE-ECDSA-AES256-GCM-SHA384:ECDHE-RSA-AES256-GCM-SHA384";
EOF
fi
if [[ ! -f /etc/letsencrypt/ssl-dhparams.pem ]]; then
  log "生成 ssl-dhparams.pem（首次较慢）..."
  openssl dhparam -out /etc/letsencrypt/ssl-dhparams.pem 2048
fi

mkdir -p "$WEBROOT"
chown -R www-data:www-data "$WEBROOT" 2>/dev/null || true

disable_default_site() {
  # 默认保留 default：本机可能还托管其它域名（如 the-ai-bubble.com）。
  # 仅当明确要求时禁用：DISABLE_DEFAULT_SITE=1
  if [[ "${DISABLE_DEFAULT_SITE:-0}" != "1" ]]; then
    return 0
  fi
  if [[ -L /etc/nginx/sites-enabled/default || -f /etc/nginx/sites-enabled/default ]]; then
    log "禁用 nginx default site（DISABLE_DEFAULT_SITE=1）"
    rm -f /etc/nginx/sites-enabled/default
  fi
}

install_http_bootstrap() {
  local names="$DOMAIN"
  [[ -n "$EXTRA_DOMAINS" ]] && names="$DOMAIN $EXTRA_DOMAINS"
  cat >"$NGINX_AVAILABLE" <<EOF
server {
    listen 80;
    listen [::]:80;
    server_name ${names};

    location ^~ /.well-known/acme-challenge/ {
        root ${WEBROOT};
        default_type "text/plain";
    }

    location / {
        return 301 https://\$host\$request_uri;
    }
}
EOF
  ln -sfn "$NGINX_AVAILABLE" "$NGINX_ENABLED"
  disable_default_site
  nginx -t
  systemctl reload nginx
}

domains_args=("-d" "$DOMAIN")
for d in $EXTRA_DOMAINS; do
  [[ -n "$d" ]] || continue
  domains_args+=("-d" "$d")
done

CERT_LIVE="/etc/letsencrypt/live/${DOMAIN}/fullchain.pem"
if [[ "$SKIP_CERTBOT" != "1" ]]; then
  if [[ ! -f "$CERT_LIVE" ]]; then
    log "尚无证书，先装 HTTP bootstrap 再申请 Let's Encrypt..."
    install_http_bootstrap
    email_args=(--register-unsafely-without-email)
    if [[ -n "${LETSENCRYPT_EMAIL:-}" ]]; then
      email_args=(--email "$LETSENCRYPT_EMAIL" --no-eff-email)
    fi
    certbot certonly --webroot -w "$WEBROOT" \
      "${domains_args[@]}" \
      --agree-tos --non-interactive \
      "${email_args[@]}" \
      --keep-until-expiring
  else
    log "已有证书: $CERT_LIVE（跳过申请；续期靠 certbot.timer）"
  fi
else
  [[ -f "$CERT_LIVE" ]] || die "SKIP_CERTBOT=1 但缺少 $CERT_LIVE"
fi

log "安装完整 HTTPS nginx 配置..."
if [[ "$DOMAIN" == "realmanyu.com" ]]; then
  cp "$NGINX_SRC" "$NGINX_AVAILABLE"
else
  sed "s/realmanyu\\.com/${DOMAIN}/g" "$NGINX_SRC" >"$NGINX_AVAILABLE"
fi
# 若未配置 www，去掉 www server_name，避免 nginx 告警
if [[ -z "$EXTRA_DOMAINS" ]] || ! grep -qw "www.${DOMAIN}" <<<"$EXTRA_DOMAINS"; then
  sed -i "s/ www\\.${DOMAIN}//g" "$NGINX_AVAILABLE"
fi
ln -sfn "$NGINX_AVAILABLE" "$NGINX_ENABLED"
disable_default_site

nginx -t
systemctl reload nginx
log "nginx HTTPS 已启用"

systemctl enable --now certbot.timer 2>/dev/null || true
mkdir -p /etc/letsencrypt/renewal-hooks/deploy
cat >/etc/letsencrypt/renewal-hooks/deploy/reload-nginx.sh <<'EOF'
#!/bin/sh
systemctl reload nginx
EOF
chmod +x /etc/letsencrypt/renewal-hooks/deploy/reload-nginx.sh

if [[ "$SKIP_COMPOSE" != "1" ]]; then
  need_cmd docker
  [[ -f "$ENV_FILE" ]] || die "找不到 $ENV_FILE"
  # 确保绑定本机；清空 NEXT_PUBLIC_WS_PORT 以走同源 wss
  if ! grep -q '^WEB_BIND=' "$ENV_FILE" 2>/dev/null; then
    printf '\nWEB_BIND=127.0.0.1\nAPI_BIND=127.0.0.1\nHEALTH_BIND=127.0.0.1\n' >>"$ENV_FILE"
  fi
  if grep -q '^NEXT_PUBLIC_WS_PORT=' "$ENV_FILE" 2>/dev/null; then
    sed -i 's/^NEXT_PUBLIC_WS_PORT=.*/NEXT_PUBLIC_WS_PORT=/' "$ENV_FILE"
  else
    printf 'NEXT_PUBLIC_WS_PORT=\n' >>"$ENV_FILE"
  fi
  # shellcheck disable=SC1090
  set -a && source "$ENV_FILE" && set +a
  log "重启 compose（端口绑 127.0.0.1；web 需重建以带上同源 WS）..."
  docker compose -f "$COMPOSE_FILE" build web
  docker compose -f "$COMPOSE_FILE" up -d --remove-orphans
fi

log "自检..."
sleep 2
code3000="$(curl -s -o /dev/null -w '%{http_code}' -m 8 "http://127.0.0.1:3000/login" || echo 000)"
code443="$(curl -sk -o /dev/null -w '%{http_code}' -m 8 "https://127.0.0.1/login" -H "Host: ${DOMAIN}" || echo 000)"
code80="$(curl -s -o /dev/null -w '%{http_code}' -m 8 "http://127.0.0.1/" -H "Host: ${DOMAIN}" || echo 000)"
subj="$(echo | openssl s_client -connect 127.0.0.1:443 -servername "$DOMAIN" 2>/dev/null | openssl x509 -noout -subject 2>/dev/null || true)"
log "local :3000/login → $code3000"
log "https :443/login (Host=$DOMAIN) → $code443"
log "http  :80/ (Host=$DOMAIN) → $code80 (期望 301)"
log "cert subject: $subj"

if [[ "$code443" != "200" ]]; then
  die "HTTPS /login 未返回 200（got $code443）。检查 nginx 与 web 容器。"
fi
if ! grep -qi "$DOMAIN" <<<"$subj"; then
  log "WARN: 证书 subject 未包含 $DOMAIN：$subj"
fi

log "完成。请访问 https://${DOMAIN}/ （勿再依赖公网 :3000）。"
log "请在云安全组放行 80/443，并收回 3000/8000/8080 公网入站。"
