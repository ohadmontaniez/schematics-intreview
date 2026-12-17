#!/usr/bin/env bash
set -euo pipefail

if [ ! -f .env ]; then
  cp .env.example .env
fi

case "${1:-}" in
  fast|--fast)
    shift
    set -- -m "not system" "$@"
    ;;
  stress|--stress)
    shift
    set -- -m system "$@"
    ;;
esac

exec docker compose -f docker-compose.yml -f docker-compose.test.yml run --rm app \
  sh -c "(python -c 'import pytest, httpx' 2>/dev/null || (printf 'Preparing test runner...\n' >&2 && pip install -q --root-user-action=ignore --disable-pip-version-check --no-cache-dir -r requirements-dev.txt)) && exec pytest \"\$@\"" _ "$@"
