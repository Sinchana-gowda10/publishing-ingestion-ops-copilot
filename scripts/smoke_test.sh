#!/usr/bin/env bash
# Smoke test against a running API: health, publish a book, fail a book, month-end gate.
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"
python="$(find_python)"
base="${1:-http://127.0.0.1:8000}"
field() { "$python" -c 'import json,sys; print(json.load(sys.stdin)[sys.argv[1]])' "$1" | tr -d "\r"; }
key=(-H "X-API-Key: ${INKWELL_API_KEY:-}")

book() {
  cat <<JSON
{"title": "Smoke Test", "author": "Test Author", "isbn": "$1", "language": "en", "categories": ["Fiction"],
 "prices": {"US": {"amount": 10, "currency": "USD"}, "UK": {"amount": 7.9, "currency": "GBP"},
            "DE": {"amount": 9.2, "currency": "EUR"}, "IN": {"amount": 840, "currency": "INR"},
            "JP": {"amount": 1500, "currency": "JPY"}},
 "cover": {"width": 1600, "height": 2560}, "text": "$(printf 'word %.0s' {1..60})"}
JSON
}
expect() {
  if [[ "$2" != "$3" ]]; then
    echo "FAIL: $1: expected $3, got $2" >&2
    exit 1
  fi
  echo "ok: $1"
}

expect "health" "$(curl -fsS "$base/health" | field status)" "ok"
good="$(book 9790306406156 | curl -fsS "${key[@]}" -H 'Content-Type: application/json' -d @- "$base/submissions")"
expect "valid book is published" "$(field status <<<"$good")" "PUBLISHED"
bad="$(book 9790306406157 | curl -fsS "${key[@]}" -H 'Content-Type: application/json' -d @- "$base/submissions")"
expect "bad ISBN is refused" "$(field status <<<"$bad")" "FAILED"
job="$(field job_id <<<"$bad")"
diagnosis="$(curl -fsS "${key[@]}" -X POST "$base/jobs/$job/diagnosis?use_model=false")"
expect "diagnosis" "$(field root_cause_category <<<"$diagnosis")" "invalid_isbn_checksum"
expect "month-end dry run" "$(curl -fsS "${key[@]}" -X POST "$base/month-end/2025-12/run?dry_run=true" | field status)" "DRY_RUN"
expect "month-end waits for approval" "$(curl -fsS "${key[@]}" -X POST "$base/month-end/2025-12/run" | field status)" "AWAITING_APPROVAL"
