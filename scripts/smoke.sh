#!/usr/bin/env bash
set -euo pipefail

ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd "$ROOT"

PYTHONPATH=. python3 -m unittest discover -s tests -v

if [[ "${1:-}" == "--http" ]]; then
  PORT="${PORT:-8088}"
  curl --fail --silent --show-error "http://127.0.0.1:${PORT}/healthz" | python3 -m json.tool
fi
