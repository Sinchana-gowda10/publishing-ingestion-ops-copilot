#!/usr/bin/env bash
# Check a storefront step by step: DNS, then TCP, then HTTP. Stops at the first layer that fails.
# Usage: network_check.sh URL
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"
need curl timeout
url="${1:?usage: network_check.sh URL}"
[[ "$url" =~ ^(https?)://([A-Za-z0-9.-]+)(:([0-9]+))?(/.*)?$ ]] || { echo "not an http(s) URL: $url" >&2; exit 2; }
scheme="${BASH_REMATCH[1]}"
host="${BASH_REMATCH[2]}"
port="${BASH_REMATCH[4]}"
if [[ -z "$port" ]]; then
  port=80
  [[ "$scheme" == https ]] && port=443
fi
python="$(find_python)"

if address="$("$python" -c 'import socket,sys; print(socket.getaddrinfo(sys.argv[1], None)[0][4][0])' "$host" 2>/dev/null)"; then
  pass "DNS: $host is ${address%$'\r'}"
else
  fail "DNS: $host does not resolve. Check the hostname and its DNS record."
  exit 1
fi

if timeout 3 bash -c 'exec 3<>"/dev/tcp/$1/$2"' _ "$host" "$port" 2>/dev/null; then
  pass "TCP: $host:$port accepts connections"
else
  fail "TCP: no connection to $host:$port within 3 s. Check routing, firewall rules and the host."
  exit 1
fi

code=0
answer="$(curl -sS -o /dev/null --max-time 5 -w '%{http_code} in %{time_total}s' "$url" 2>&1)" || code=$?
if [[ "$code" == 60 || "$code" == 51 || "$code" == 35 ]]; then
  fail "TLS: certificate or handshake problem. Never turn off verification. ${answer//$'\n'/ }"
  exit 1
elif [[ "$code" != 0 ]]; then
  fail "HTTP: curl error $code. ${answer//$'\n'/ }"
  exit 1
elif [[ "$answer" =~ ^[45] ]]; then
  fail "HTTP: status $answer"
  exit 1
fi
pass "HTTP: status $answer"
