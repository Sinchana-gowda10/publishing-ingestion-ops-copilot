#!/usr/bin/env bash
# Shared helpers for the on-call scripts.

BASE_URL="${INKWELL_URL:-http://127.0.0.1:8000}"
export BASE_URL

pass() { printf 'ok    %s\n' "$*"; }
warn() { printf 'WARN  %s\n' "$*"; }
fail() { printf 'FAIL  %s\n' "$*"; }

need() {
  local tool
  for tool in "$@"; do
    command -v "$tool" >/dev/null || { echo "missing tool: $tool" >&2; exit 2; }
  done
}

# python3 on Linux and macOS, python on Windows
find_python() {
  local name
  for name in python3 python; do
    if "$name" -c 'import json' >/dev/null 2>&1; then
      echo "$name"
      return
    fi
  done
  echo "missing tool: python" >&2
  exit 2
}
