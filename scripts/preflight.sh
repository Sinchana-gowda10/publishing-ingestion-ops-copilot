#!/usr/bin/env bash
# Checks to run before every push: author identity, banned words, secrets in the full history.
set -euo pipefail
cd "$(dirname "$0")/.."

expected="Sinchana H M <sinchanagowda2016@gmail.com>"
authors="$(git log --all --format='%an <%ae>%n%cn <%ce>' | sort -u)"
if [[ "$authors" != "$expected" ]]; then
  echo "FAIL: unexpected author or committer:" >&2
  echo "$authors" >&2
  exit 1
fi
echo "ok: only author is $authors"

if git grep -nIiE 'ama''zon|kin''dle' -- . ':!requirements*.txt'; then
  echo "FAIL: real brand name found" >&2
  exit 1
fi
echo "ok: no real brand names"

scanner="${GITLEAKS:-gitleaks}"
"$scanner" git . --no-banner --redact
echo "ok: no secrets in history"
