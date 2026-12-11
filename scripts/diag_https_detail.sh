#!/usr/bin/env bash
set -euo pipefail
echo '=== nginx sites-available ==='
sudo ls -la /etc/nginx/sites-available/ || true
echo '=== default site (head) ==='
sudo sed -n '1,160p' /etc/nginx/sites-available/default || true
echo '=== openssl realmanyu.com:443 ==='
echo | openssl s_client -connect 127.0.0.1:443 -servername realmanyu.com 2>/dev/null | openssl x509 -noout -subject -issuer -dates 2>/dev/null || true
echo '=== openssl the-ai-bubble.com:443 ==='
echo | openssl s_client -connect 127.0.0.1:443 -servername the-ai-bubble.com 2>/dev/null | openssl x509 -noout -subject -issuer -dates 2>/dev/null || true
echo '=== certbot certificates ==='
sudo certbot certificates 2>/dev/null || true
echo '=== DNS A realmanyu.com ==='
getent hosts realmanyu.com || true
dig +short realmanyu.com A 2>/dev/null || true
echo '=== public IP ==='
curl -s -m 5 https://checkip.amazonaws.com || curl -s -m 5 ifconfig.me || true
echo
echo '=== done ==='
