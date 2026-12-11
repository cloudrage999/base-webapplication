#!/usr/bin/env bash
# The whole browser + live-stack test kit, one line per suite and a summary at the end.
#   bash testkit/e2e/run_all.sh            (starts the test stack if it is not running)
# Needs: the test stack (testkit/stack.sh: Postgres, Redis, fake hub, simulated Oracle and servers, desktop gateway stand-in,
# backend, Vite) and Playwright with Chromium for python3.
set -uo pipefail
cd "$(dirname "$0")/../.."
PY=${PY:-/home/claude/venv311/bin/python}; [ -x "$PY" ] || PY=python3
LOG=/tmp/e2e/logs; mkdir -p "$LOG"
bash testkit/stack.sh status >/dev/null 2>&1 || bash testkit/stack.sh up
clear_locks() { redis-cli -p 6379 -n 1 --scan --pattern "login_*" | xargs -r redis-cli -p 6379 -n 1 del >/dev/null 2>&1 || true; }
pass=0; fail=0; summary=()
suite() {   # name, command...
  local name=$1; shift; clear_locks
  local t0=$SECONDS
  if "$@" >"$LOG/$name.log" 2>&1; then pass=$((pass+1)); summary+=("  ok    $name ($((SECONDS-t0)) s)  $(tail -1 "$LOG/$name.log")")
  else fail=$((fail+1)); summary+=("  FAIL  $name ($((SECONDS-t0)) s)  see $LOG/$name.log: $(tail -1 "$LOG/$name.log")"); fi
  printf '%s\n' "${summary[-1]}"
}
suite crawl-en-fa      python3 testkit/e2e/crawl.py --lang both
suite flows            python3 testkit/e2e/flows.py
suite dbcompare        bash -c "$PY testkit/e2e/dbcompare_seed.py && $PY testkit/e2e/dbcompare_check.py"
suite simulated-ssh    "$PY" testkit/sim_ssh_check.py
suite task-cycle       "$PY" testkit/task_cycle_check.py
suite live-sessions    "$PY" testkit/live_session_check.py
suite remote-access    "$PY" testkit/remote_access_check.py
suite mfa              python3 testkit/mfa_ui_check.py
suite scenario-report  python3 testkit/e2e/scenario_report_check.py
suite tab-access       python3 testkit/e2e/tab_access_check.py
suite tab-motion       python3 testkit/e2e/motion.py
echo; echo "E2E: $pass suite(s) passed, $fail failed. Logs: $LOG, screenshots: /tmp/e2e/shots, /tmp/e2e/flows, /tmp/shots"
exit $((fail > 0))
