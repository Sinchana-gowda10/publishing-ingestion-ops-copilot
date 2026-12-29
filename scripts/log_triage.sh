#!/usr/bin/env bash
# Summarise job logs: counts by level, failing stages, most common errors.
# Usage: log_triage.sh FILE...      read log files
#        log_triage.sh --job ID     read one job's log from the API
#        some-command | log_triage.sh
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"

if [[ "${1:-}" == "--job" ]]; then
  need curl
  job="${2:?job id missing}"
  [[ "$job" =~ ^[A-Z]+-[0-9]+$ ]] || { echo "not a job id: $job" >&2; exit 2; }
  python="$(find_python)"
  lines="$(curl -fsS "$BASE_URL/jobs/$job/logs" | "$python" -c 'import json,sys; print("\n".join(json.load(sys.stdin)))')"
else
  lines="$(cat -- "$@")"
fi

[[ -n "$lines" ]] || { echo "no log lines"; exit 0; }

echo "== Lines by level"
awk '{count[$2]++} END {for (l in count) printf "%6d %s\n", count[l], l}' <<<"$lines" | sort -rn

echo "== Errors by stage"
awk '$2 == "ERROR" {gsub(/[][]/, "", $3); count[$3]++} END {for (s in count) printf "%6d %s\n", count[s], s}' \
  <<<"$lines" | sort -rn

# Numbers are masked so that the same error on different jobs counts as one.
echo "== Most common errors"
{ grep ' ERROR ' <<<"$lines" || true; } | sed -E 's/^[^ ]+ +ERROR +//; s/[0-9]+/N/g' | cut -c1-160 | sort | uniq -c | sort -rn | head -5

echo "== Last error"
{ grep ' ERROR ' <<<"$lines" || echo "none"; } | tail -1
