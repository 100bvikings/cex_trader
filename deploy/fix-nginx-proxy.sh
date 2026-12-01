#!/usr/bin/env bash
# Repair nginx reverse-proxy so ALL paths reach the Next.js dashboard (:3000).
#
# Broken production pattern (confirmed on realmanyu.com):
#   location = / { proxy_pass http://127.0.0.1:3000; ... }   # only exact "/"
#   location /  { try_files $uri $uri/ =404; }               # everything else → nginx 404
# Result: /login and /_next/static/* 404; browsers show Next.js
#   "Application error: a client-side exception has occurred while loading …"
#
# Usage:
#   ./deploy/fix-nginx-proxy.sh
#   ./deploy/fix-nginx-proxy.sh --check
#
# Env:
#   NGINX_CONF_GLOBS  (default: sites-enabled/available + conf.d)
#   WEB_UPSTREAM      (default: 127.0.0.1:3000)
#   WEB_PUBLIC_HOST   (default: realmanyu.com)
#   SKIP_NGINX_RELOAD (default: 0)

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
    sudo -n "$@" 2>/dev/null || sudo "$@"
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

dump_conf_snippet() {
  local f="$1"
  log "---- begin $f ----"
  need_sudo sed -n '1,220p' "$f" 2>/dev/null | sed 's/^/[fix-nginx] /' || true
  log "---- end $f ----"
}

# Rewrite a conf file with Python for reliable block edits.
# Returns 0 if file changed, 1 if unchanged, 2 on error.
rewrite_conf_py() {
  local f="$1"
  local upstream="$WEB_UPSTREAM"
  need_sudo python3 - "$f" "$upstream" <<'PY'
import re, sys, pathlib

path = pathlib.Path(sys.argv[1])
upstream = sys.argv[2]
text = path.read_text(encoding="utf-8", errors="replace")
orig = text

# Match "location = / { ... }" or "location / { ... }" blocks (brace-balanced).
loc_re = re.compile(
    r"(?P<indent>[ \t]*)location(?P<eq>\s*=)?\s*/\s*\{",
    re.MULTILINE,
)

def find_blocks(s: str):
    blocks = []
    for m in loc_re.finditer(s):
        start = m.start()
        i = m.end() - 1  # at '{'
        depth = 0
        j = i
        while j < len(s):
            if s[j] == "{":
                depth += 1
            elif s[j] == "}":
                depth -= 1
                if depth == 0:
                    j += 1
                    break
            j += 1
        body = s[m.end() : j - 1]
        blocks.append(
            {
                "start": start,
                "end": j,
                "exact": bool(m.group("eq")),
                "indent": m.group("indent"),
                "body": body,
                "full": s[start:j],
                "proxies": upstream in body and "proxy_pass" in body,
            }
        )
    return blocks

blocks = find_blocks(text)
exact_proxy = [b for b in blocks if b["exact"] and b["proxies"]]
prefix = [b for b in blocks if not b["exact"]]
prefix_proxy = [b for b in prefix if b["proxies"]]
prefix_static = [b for b in prefix if not b["proxies"]]

changed = False

def proxy_block(indent: str, body_from: str | None = None) -> str:
    if body_from and "proxy_pass" in body_from:
        # Keep existing proxy_* lines; just ensure it's location /
        return f"{indent}location / {{{body_from}}}"
    return (
        f"{indent}location / {{\n"
        f"{indent}    proxy_pass http://{upstream};\n"
        f"{indent}    proxy_http_version 1.1;\n"
        f"{indent}    proxy_set_header Host $host;\n"
        f"{indent}    proxy_set_header X-Real-IP $remote_addr;\n"
        f"{indent}    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;\n"
        f"{indent}    proxy_set_header X-Forwarded-Proto $scheme;\n"
        f"{indent}    proxy_set_header Upgrade $http_upgrade;\n"
        f"{indent}    proxy_set_header Connection \"upgrade\";\n"
        f"{indent}}}"
    )

# Case A: exact = / proxies, and there is a non-proxy location /
# → turn exact into location /, remove static location / blocks
if exact_proxy and prefix_static:
    # rebuild from the end so indices stay valid
    for b in sorted(prefix_static, key=lambda x: x["start"], reverse=True):
        text = text[: b["start"]] + text[b["end"] :]
        changed = True
    # refresh after deletions
    blocks = find_blocks(text)
    exact_proxy = [b for b in blocks if b["exact"] and b["proxies"]]
    for b in sorted(exact_proxy, key=lambda x: x["start"], reverse=True):
        repl = proxy_block(b["indent"], b["body"])
        text = text[: b["start"]] + repl + text[b["end"] :]
        changed = True

# Case B: only exact = / proxies, no location / at all
elif exact_proxy and not prefix:
    for b in sorted(exact_proxy, key=lambda x: x["start"], reverse=True):
        repl = proxy_block(b["indent"], b["body"])
        text = text[: b["start"]] + repl + text[b["end"] :]
        changed = True

# Case C: prefix location / exists but does NOT proxy, while somewhere
# there is proxy to upstream (maybe wrong location). Force prefix to proxy.
elif prefix_static and any(upstream in b["full"] for b in blocks):
    # Prefer converting the first static location / into a proxy block,
    # borrowing headers from any exact proxy if present.
    donor = exact_proxy[0]["body"] if exact_proxy else (prefix_proxy[0]["body"] if prefix_proxy else None)
    b = prefix_static[0]
    repl = proxy_block(b["indent"], donor)
    text = text[: b["start"]] + repl + text[b["end"] :]
    changed = True
    # drop leftover exact = / proxy to avoid duplicate location /
    blocks = find_blocks(text)
    for b in sorted([x for x in blocks if x["exact"]], key=lambda x: x["start"], reverse=True):
        text = text[: b["start"]] + text[b["end"] :]
        changed = True

# Case D: no location / proxy at all, but file mentions upstream somehow
elif upstream in text and not prefix_proxy and not exact_proxy:
    # Insert a location / proxy before the last closing brace of first server {}
    m = re.search(r"server\s*\{", text)
    if m:
        # find matching close of that server
        i = m.end() - 1
        depth = 0
        j = i
        while j < len(text):
            if text[j] == "{":
                depth += 1
            elif text[j] == "}":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        insert = "\n    " + proxy_block("    ").lstrip() + "\n"
        # fix indent
        insert = "\n" + proxy_block("    ") + "\n"
        text = text[:j] + insert + text[j:]
        changed = True

if not changed:
    sys.exit(1)

path.write_text(text, encoding="utf-8")
print(f"rewrote {path}")
sys.exit(0)
PY
}

reload_nginx() {
  if [[ "$SKIP_NGINX_RELOAD" == "1" ]]; then
    return 0
  fi
  log "testing nginx config"
  need_sudo nginx -t
  log "reloading nginx"
  if need_sudo systemctl reload nginx 2>/dev/null; then
    return 0
  fi
  if need_sudo nginx -s reload 2>/dev/null; then
    return 0
  fi
  warn "reload failed — run: sudo nginx -t && sudo systemctl reload nginx"
  return 1
}

main() {
  if ! command -v nginx >/dev/null 2>&1 && ! [[ -d /etc/nginx ]]; then
    log "nginx not installed on this host — skip"
    exit 0
  fi
  if ! command -v python3 >/dev/null 2>&1; then
    warn "python3 required for nginx rewrite"
    exit 1
  fi

  log "diagnose before"
  diagnose || true

  if [[ "$CHECK_ONLY" -eq 1 ]]; then
    exit 0
  fi

  local found=0 fixed=0
  local -A seen=()
  # shellcheck disable=SC2086
  for f in $NGINX_CONF_GLOBS; do
    [[ -e "$f" ]] || continue
    local real
    real="$(need_sudo readlink -f "$f" 2>/dev/null || readlink -f "$f" 2>/dev/null || echo "$f")"
    [[ -f "$real" ]] || continue
    [[ -n "${seen[$real]:-}" ]] && continue
    seen[$real]=1
    # Prefer real files (skip dangling) and configs that mention the upstream
    if need_sudo grep -qE "proxy_pass[[:space:]].*${WEB_UPSTREAM}|${WEB_UPSTREAM}" "$real" 2>/dev/null; then
      found=1
      log "candidate: $f → $real"
      dump_conf_snippet "$real"
      local bak="${real}.bak.$(date +%Y%m%d%H%M%S)"
      log "backing up $real → $bak"
      need_sudo cp -a "$real" "$bak"
      if rewrite_conf_py "$real"; then
        fixed=$((fixed + 1))
        log "updated $real"
        dump_conf_snippet "$real"
      else
        log "no rewrite applied to $real"
        need_sudo rm -f "$bak" 2>/dev/null || true
      fi
    fi
  done

  if [[ "$found" -eq 0 ]]; then
    warn "no nginx conf referencing ${WEB_UPSTREAM} under default paths"
    warn "install/adapt deploy/nginx/dashboard.conf.example manually"
    # Still dump enabled sites for operators
    # shellcheck disable=SC2086
    for f in /etc/nginx/sites-enabled/*; do
      [[ -f "$f" ]] || continue
      dump_conf_snippet "$f"
    done
    exit 0
  fi

  if [[ "$fixed" -gt 0 ]]; then
    reload_nginx || exit 1
  else
    log "nothing rewritten by heuristics"
  fi

  log "diagnose after"
  if diagnose; then
    log "nginx proxy fix OK"
    exit 0
  fi

  warn "still unhealthy — see dumped configs above / deploy/nginx/dashboard.conf.example"
  exit 1
}

main "$@"
