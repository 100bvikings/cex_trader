#!/usr/bin/env bash
# Repair nginx reverse-proxy so ALL paths reach the Next.js dashboard (:3000).
#
# Confirmed production bug (realmanyu.com / the-ai-bubble.com default site):
#   location / {
#       proxy_pass http://127.0.0.1:3000;
#       proxy_set_header ...;
#       try_files $uri $uri/ =404;   # ← steals /login & /_next → nginx 404
#   }
# `/` may still reach Next; other paths 404. Browsers then show:
#   "Application error: a client-side exception has occurred while loading …"
#
# Also handles: location = / { proxy } + location / { try_files }.
#
# Usage:
#   ./deploy/fix-nginx-proxy.sh
#   ./deploy/fix-nginx-proxy.sh --check
#
# Env: WEB_UPSTREAM (127.0.0.1:3000), WEB_PUBLIC_HOST (realmanyu.com),
#      NGINX_CONF_GLOBS, SKIP_NGINX_RELOAD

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
  need_sudo sed -n '1,240p' "$f" 2>/dev/null | sed 's/^/[fix-nginx] /' || true
  log "---- end $f ----"
}

# Returns 0 if rewritten, 1 if unchanged.
rewrite_conf_py() {
  local f="$1"
  need_sudo python3 - "$f" "$WEB_UPSTREAM" <<'PY'
import re, sys, pathlib

path = pathlib.Path(sys.argv[1])
upstream = sys.argv[2]
text = path.read_text(encoding="utf-8", errors="replace")

def line_is_commented(s: str, idx: int) -> bool:
    """True if idx sits on a line whose first non-space char is #."""
    line_start = s.rfind("\n", 0, idx) + 1
    j = line_start
    while j < len(s) and s[j] in " \t":
        j += 1
    return j < len(s) and s[j] == "#"

loc_re = re.compile(
    r"(?P<indent>[ \t]*)location(?P<eq>\s*=)?\s*/\s*\{",
    re.MULTILINE,
)

def find_blocks(s: str):
    blocks = []
    for m in loc_re.finditer(s):
        if line_is_commented(s, m.start()):
            continue
        start = m.start()
        i = m.end() - 1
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
                "proxies": "proxy_pass" in body and upstream in body,
                "has_try_files": bool(re.search(r"(?m)^\s*try_files\b", body)),
            }
        )
    return blocks

def proxy_headers(indent: str) -> str:
    pad = indent + "    "
    return (
        f"{pad}proxy_pass http://{upstream};\n"
        f"{pad}proxy_http_version 1.1;\n"
        f"{pad}proxy_set_header Host $host;\n"
        f"{pad}proxy_set_header X-Real-IP $remote_addr;\n"
        f"{pad}proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;\n"
        f"{pad}proxy_set_header X-Forwarded-Proto $scheme;\n"
        f"{pad}proxy_set_header Upgrade $http_upgrade;\n"
        f"{pad}proxy_set_header Connection \"upgrade\";\n"
    )

def clean_proxy_body(indent: str, body: str) -> str:
    """Keep proxy_* lines; drop try_files; ensure proxy_pass present."""
    kept = []
    for line in body.splitlines(keepends=True):
        if re.match(r"^\s*try_files\b", line):
            continue
        # drop orphan comments left by removed try_files? keep other comments
        kept.append(line)
    body2 = "".join(kept)
    if "proxy_pass" not in body2:
        body2 = "\n" + proxy_headers(indent) + body2
    # Ensure body starts/ends with newlines for readability
    if not body2.startswith("\n"):
        body2 = "\n" + body2
    if not body2.endswith("\n"):
        body2 = body2 + "\n"
    return body2

blocks = find_blocks(text)
changed = False

# 1) location / that already proxies but still has try_files → strip try_files
for b in sorted([x for x in blocks if (not x["exact"]) and x["proxies"] and x["has_try_files"]],
                key=lambda x: x["start"], reverse=True):
    new_body = clean_proxy_body(b["indent"], b["body"])
    repl = f"{b['indent']}location / {{{new_body}{b['indent']}}}"
    text = text[: b["start"]] + repl + text[b["end"] :]
    changed = True

blocks = find_blocks(text)
exact_proxy = [b for b in blocks if b["exact"] and b["proxies"]]
prefix = [b for b in blocks if not b["exact"]]
prefix_proxy = [b for b in prefix if b["proxies"]]
prefix_static = [b for b in prefix if not b["proxies"]]

# 2) location = / { proxy } + location / { static try_files }
if exact_proxy and prefix_static:
    for b in sorted(prefix_static, key=lambda x: x["start"], reverse=True):
        text = text[: b["start"]] + text[b["end"] :]
        changed = True
    blocks = find_blocks(text)
    for b in sorted([x for x in blocks if x["exact"] and x["proxies"]],
                    key=lambda x: x["start"], reverse=True):
        new_body = clean_proxy_body(b["indent"], b["body"])
        repl = f"{b['indent']}location / {{{new_body}{b['indent']}}}"
        text = text[: b["start"]] + repl + text[b["end"] :]
        changed = True

# 3) only location = / proxy, no prefix /
elif exact_proxy and not prefix:
    for b in sorted(exact_proxy, key=lambda x: x["start"], reverse=True):
        new_body = clean_proxy_body(b["indent"], b["body"])
        repl = f"{b['indent']}location / {{{new_body}{b['indent']}}}"
        text = text[: b["start"]] + repl + text[b["end"] :]
        changed = True

# 4) static location / only, but file mentions upstream elsewhere → convert first static
elif prefix_static and upstream in text and not prefix_proxy:
    b = prefix_static[0]
    new_body = "\n" + proxy_headers(b["indent"])
    repl = f"{b['indent']}location / {{{new_body}{b['indent']}}}"
    text = text[: b["start"]] + repl + text[b["end"] :]
    changed = True

if not changed:
    sys.exit(1)

path.write_text(text, encoding="utf-8")
print(f"rewrote {path}")
sys.exit(0)
PY
}

nginx_test() {
  need_sudo nginx -t
}

restore_bak() {
  local real="$1"
  local bak
  bak="$(need_sudo ls -1t "${real}.bak."* 2>/dev/null | head -1 || true)"
  if [[ -n "$bak" ]]; then
    warn "restoring $real from $bak"
    need_sudo cp -a "$bak" "$real"
    return 0
  fi
  return 1
}

reload_nginx() {
  if [[ "$SKIP_NGINX_RELOAD" == "1" ]]; then
    return 0
  fi
  log "testing nginx config"
  if ! nginx_test; then
    return 1
  fi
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

  # If a previous run left an invalid conf, restore before diagnosing/editing.
  if command -v nginx >/dev/null 2>&1; then
    if ! nginx_test 2>/dev/null; then
      warn "nginx -t currently failing — attempting restore from latest .bak"
      # shellcheck disable=SC2086
      for f in $NGINX_CONF_GLOBS; do
        [[ -e "$f" ]] || continue
        real="$(need_sudo readlink -f "$f" 2>/dev/null || echo "$f")"
        restore_bak "$real" || true
      done
      nginx_test || warn "nginx -t still failing after restore"
    fi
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

    if need_sudo grep -qE "proxy_pass[[:space:]].*${WEB_UPSTREAM}|try_files" "$real" 2>/dev/null; then
      # Only touch files that look related to our dashboard proxy or try_files catch-all
      if ! need_sudo grep -qE "proxy_pass[[:space:]].*${WEB_UPSTREAM}|listen[[:space:]]+443" "$real" 2>/dev/null; then
        continue
      fi
      found=1
      log "candidate: $f → $real"
      dump_conf_snippet "$real"
      local bak="${real}.bak.$(date +%Y%m%d%H%M%S)"
      log "backing up $real → $bak"
      need_sudo cp -a "$real" "$bak"
      if rewrite_conf_py "$real"; then
        if nginx_test; then
          fixed=$((fixed + 1))
          log "updated $real"
          dump_conf_snippet "$real"
        else
          warn "rewrite made nginx -t fail — restoring $bak"
          need_sudo cp -a "$bak" "$real"
        fi
      else
        log "no rewrite applied to $real"
        need_sudo rm -f "$bak" 2>/dev/null || true
      fi
    fi
  done

  if [[ "$found" -eq 0 ]]; then
    warn "no matching nginx conf under default paths"
    warn "install/adapt deploy/nginx/dashboard.conf.example manually"
    exit 0
  fi

  if [[ "$fixed" -gt 0 ]]; then
    reload_nginx || exit 1
  else
    log "nothing rewritten (or rewrites rolled back)"
  fi

  log "diagnose after"
  if diagnose; then
    log "nginx proxy fix OK"
    exit 0
  fi

  warn "still unhealthy — see dumped configs / deploy/nginx/dashboard.conf.example"
  exit 1
}

main "$@"
