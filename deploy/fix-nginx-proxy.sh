#!/usr/bin/env bash
# Repair nginx reverse-proxy so ALL paths reach the Next.js dashboard (:3000).
#
# Broken pattern seen in production:
#   location = / { proxy_pass http://127.0.0.1:3000; ... }
# Only the exact path "/" is proxied → /login and /_next/static/* are nginx 404s.
# Authenticated users still get HTML for "/", but JS/CSS fail → Next.js shows:
#   "Application error: a client-side exception has occurred while loading …"
#
# Usage (on the VPS, from repo root or anywhere):
#   ./deploy/fix-nginx-proxy.sh
#   ./deploy/fix-nginx-proxy.sh --check   # diagnose only
#
# Env:
#   NGINX_CONF_GLOBS  space-separated globs (default: common sites-*/conf.d paths)
#   WEB_UPSTREAM      host:port expected in proxy_pass (default: 127.0.0.1:3000)
#   SKIP_NGINX_RELOAD set to 1 to skip nginx -t / reload

set -euo pipefail

CHECK_ONLY=0
if [[ "${1:-}" == "--check" ]]; then
  CHECK_ONLY=1
fi

WEB_UPSTREAM="${WEB_UPSTREAM:-127.0.0.1:3000}"
WEB_PUBLIC_HOST="${WEB_PUBLIC_HOST:-realmanyu.com}"
SKIP_NGINX_RELOAD="${SKIP_NGINX_RELOAD:-0}"
NGINX_CONF_GLOBS="${NGINX_CONF_GLOBS:-/etc/nginx/sites-enabled/* /etc/nginx/sites-available/* /etc/nginx/conf.d/*.conf}"

log() { printf '[fix-nginx] %s\n' "$*"; }
warn() { printf '[fix-nginx] WARN: %s\n' "$*" >&2; }

need_sudo() {
  if [[ "$(id -u)" -eq 0 ]]; then
    "$@"
  elif command -v sudo >/dev/null 2>&1; then
    sudo "$@"
  else
    return 1
  fi
}

probe() {
  local url="$1"
  shift || true
  curl -sk -m 8 -o /dev/null -w '%{http_code}' "$@" "$url" 2>/dev/null || echo "000"
}

diagnose() {
  local host="${WEB_PUBLIC_HOST}"
  local code_root code_login code_asset code3000 asset
  code_root="$(probe "https://127.0.0.1/" -H "Host: ${host}")"
  code_login="$(probe "https://127.0.0.1/login" -H "Host: ${host}")"
  code3000="$(probe "http://127.0.0.1:3000/login")"
  asset="$(curl -s -m 8 "http://127.0.0.1:3000/login" 2>/dev/null | sed -n 's/.*href="\(\/_next\/static\/[^"]*\.css\)".*/\1/p' | head -1 || true)"
  if [[ -n "$asset" ]]; then
    code_asset="$(probe "https://127.0.0.1${asset}" -H "Host: ${host}")"
  else
    code_asset="n/a"
  fi
  log "probe https://${host}/ (via 127.0.0.1) → $code_root"
  log "probe https://${host}/login            → $code_login"
  log "probe https://${host}${asset:-/_next/…} → $code_asset"
  log "probe http://127.0.0.1:3000/login      → $code3000"

  if [[ "$code3000" == "200" && "$code_login" != "200" ]]; then
    warn "Next.js on :3000 is healthy but HTTPS /login is not — nginx proxy is broken"
    return 1
  fi
  if [[ "$code_login" == "200" && ( "$code_asset" == "200" || "$code_asset" == "n/a" ) ]]; then
    log "HTTPS /login looks OK"
    return 0
  fi
  if [[ "$code_login" == "200" && "$code_asset" != "200" ]]; then
    warn "HTTPS /login OK but static asset → $code_asset (JS/CSS still blocked)"
    return 1
  fi
  warn "Could not confirm a healthy HTTPS /login (codes above)"
  return 1
}

# Return 0 if file has location = / proxying WEB_UPSTREAM and no general location /
needs_fix() {
  local f="$1"
  need_sudo grep -qE "proxy_pass[[:space:]]+https?://${WEB_UPSTREAM//./\\.}([^0-9]|$)" "$f" 2>/dev/null || return 1
  need_sudo grep -qE 'location[[:space:]]+=[[:space:]]+/' "$f" 2>/dev/null || return 1
  # Already has a prefix location / (not = /) that likely covers static assets
  if need_sudo grep -qE 'location[[:space:]]+/[[:space:]]*\{' "$f" 2>/dev/null; then
    return 1
  fi
  return 0
}

fix_file() {
  local f="$1"
  local bak="${f}.bak.$(date +%Y%m%d%H%M%S)"
  log "backing up $f → $bak"
  need_sudo cp -a "$f" "$bak"
  # Only rewrite exact-match root location to prefix match.
  # Keep indentation / surrounding proxy_* headers intact.
  need_sudo sed -i -E 's/location[[:space:]]+=[[:space:]]+\/[[:space:]]*\{/location \/ {/' "$f"
  log "rewrote location = / → location / in $f"
}

main() {
  if ! command -v nginx >/dev/null 2>&1 && ! [[ -d /etc/nginx ]]; then
    log "nginx not installed on this host — skip"
    exit 0
  fi

  log "diagnose before"
  diagnose || true

  if [[ "$CHECK_ONLY" -eq 1 ]]; then
    exit 0
  fi

  local found=0 fixed=0
  # shellcheck disable=SC2086
  for f in $NGINX_CONF_GLOBS; do
    [[ -f "$f" ]] || continue
    if need_sudo grep -qE "proxy_pass[[:space:]].*${WEB_UPSTREAM}" "$f" 2>/dev/null; then
      found=1
      log "found upstream proxy in $f"
      if needs_fix "$f"; then
        fix_file "$f"
        fixed=$((fixed + 1))
      else
        log "no exact-match-only location = / pattern in $f (or already has location /)"
      fi
    fi
  done

  if [[ "$found" -eq 0 ]]; then
    warn "no nginx conf referencing ${WEB_UPSTREAM} under default paths"
    warn "install/adapt deploy/nginx/dashboard.conf.example manually"
    exit 0
  fi

  if [[ "$fixed" -eq 0 ]]; then
    log "nothing to rewrite; if site still 404s, compare against deploy/nginx/dashboard.conf.example"
  elif [[ "$SKIP_NGINX_RELOAD" != "1" ]]; then
    log "testing nginx config"
    need_sudo nginx -t
    log "reloading nginx"
    if need_sudo systemctl reload nginx 2>/dev/null; then
      :
    elif need_sudo nginx -s reload 2>/dev/null; then
      :
    else
      warn "reload failed — run: sudo nginx -t && sudo systemctl reload nginx"
      exit 1
    fi
  fi

  log "diagnose after"
  if diagnose; then
    log "nginx proxy fix OK"
  else
    warn "still unhealthy after fix — inspect site configs and SSL server_name"
    exit 1
  fi
}

main "$@"
