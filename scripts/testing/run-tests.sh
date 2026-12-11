#!/usr/bin/env bash
# One entry point per test category. Heavy tools are only needed by the category that uses them.
#   unit         backend unit tests that need nothing running (no Redis / Postgres / Oracle)
#   backend      the whole backend suite (starts a throw-away Redis on :6390 when redis-server is installed)
#   go           Go services (hubd, respd, genworker, dockerhealth, mockhub)
#   frontend     type-check + lint + production build (Node 22)
#   infra        installer / export / backup flows against a simulated Docker daemon (tests/*.sh)
#   perf         benchmarks (scripts/bench, tools/loadtest): needs a running stack, never part of CI gates
set -Eeuo pipefail
cd "$(dirname "$0")/../.."
what=${1:-unit}
case "$what" in
  unit)     cd backend/app && ENVIRONMENT=development python3 -m pytest ../tests -q -W ignore \
              ../tests/test_query_builder.py ../tests/test_trades_history.py ../tests/test_order_generator_accounts_balance.py \
              ../tests/test_capture_clock_and_saving.py ;;
  backend)  cd backend/app && ENVIRONMENT=development python3 -m pytest ../tests -q -W ignore ;;
  go)       for m in tools/hubd tools/respd tools/genworker tools/dockerhealth tools/mockhub; do echo "== $m"; (cd "$m" && go test ./...); done ;;
  frontend) cd frontend-src && npm ci && npm run build ;;
  infra)    for t in tests/test_*.sh; do echo "== $t"; bash "$t"; done ;;
  perf)     echo "see scripts/bench/README.md and tools/README.md (needs a running stack)"; exit 0 ;;
  *)        sed -n 2,9p "$0"; exit 2 ;;
esac
