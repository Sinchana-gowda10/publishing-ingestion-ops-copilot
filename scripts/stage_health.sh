#!/usr/bin/env bash
# Show the health of every pipeline stage. Exit 1 when any stage is above the limit.
# Usage: stage_health.sh [MAX_ERROR_RATE] [WINDOW_SECONDS]
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"
need curl awk
python="$(find_python)"
limit="${1:-0.10}"
window="${2:-300}"
[[ "$limit" =~ ^[0-9.]+$ && "$window" =~ ^[0-9]+$ ]] || { echo "limits must be numbers" >&2; exit 2; }

if ! curl -fsS --max-time 5 "$BASE_URL/health" >/dev/null; then
  fail "API at $BASE_URL is not healthy"
  exit 1
fi
pass "API at $BASE_URL"

status=0
while read -r stage runs errors rate latency; do
  line="$stage: $errors of $runs failed (rate $rate), average $latency ms"
  if [[ "$runs" == 0 ]]; then
    warn "$stage: no traffic in the last $window s"
  elif awk -v r="$rate" -v l="$limit" 'BEGIN {exit !(r > l)}'; then
    fail "$line"
    status=1
  else
    pass "$line"
  fi
done < <(curl -fsS "$BASE_URL/metrics/stages?window_s=$window" | "$python" -c '
import json, sys
for s in json.load(sys.stdin):
    print(s["stage"], s["invocations"], s["errors"], s["error_rate"], s["avg_latency_ms"])' | tr -d '\r')
exit "$status"
