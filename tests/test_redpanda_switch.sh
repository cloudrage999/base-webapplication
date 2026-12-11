#!/usr/bin/env bash
# manage.sh redpanda-canary / -switch / -rollback against a tiny docker shim (no daemon, no real Redpanda).
# Proves the control flow only: the canary gate, the .env edits, the NEW volume, rollback. It does NOT prove a real Redpanda build runs.
set -Eeuo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
mkdir -p "$T/dep/docker" "$T/bin"
cp "$HERE/manage.sh" "$T/dep/"; : > "$T/dep/docker/docker-compose.yml"; printf 'APP_VERSION=x1\n' > "$T/dep/docker/.env"
cat > "$T/bin/docker" <<'SH'
#!/usr/bin/env bash
echo "$*" >> "$SHIM_LOG"
case "$1" in
  image) [ "${SHIM_NO_IMAGE:-0}" = 1 ] && exit 1 || exit 0 ;;
  rm) exit 0 ;;
  run) exit 0 ;;
  logs) echo "fake log"; exit 0 ;;
  inspect) case "$*" in *ExitCode*State.Status*|*"exit code"*) echo "exited (exit code ${SHIM_EXIT:-132})";; *"{{.State.ExitCode}}"*) echo "${SHIM_EXIT:-132}";; *) [ "${SHIM_UP:-1}" = 1 ] && echo running || echo exited;; esac; exit 0 ;;
  exec) case "$*" in *"cluster health"*) [ "${SHIM_UP:-1}" = 1 ] && echo "Healthy: true" || echo "Healthy: false";; *"topic consume"*) echo canary-ok;; esac; exit 0 ;;
  compose) case "$*" in *"ps -a -q"*) ;; esac; exit 0 ;;
esac
exit 0
SH
chmod +x "$T/bin/docker"
export PATH="$T/bin:$PATH" SHIM_LOG="$T/log"; : > "$SHIM_LOG"
M="$T/dep/manage.sh"; E="$T/dep/docker/.env"; fail=0
ok()  { echo "ok   $1"; }
bad() { echo "FAIL $1"; fail=1; }

"$M" redpanda-canary v24.3.1 >"$T/o1" 2>&1 && ok "canary passes on a healthy shim" || { bad "canary pass"; cat "$T/o1"; }
grep -q -- "--network none" "$SHIM_LOG" && ok "canary runs with no network" || bad "canary network flag"
grep -q "compose" "$SHIM_LOG" && bad "canary must not touch compose" || ok "canary does not touch compose"

SHIM_UP=0 SHIM_EXIT=132 "$M" redpanda-canary v24.3.1 >"$T/o2" 2>&1 && bad "canary should fail" || ok "canary fails when unhealthy"
grep -q "illegal instruction" "$T/o2" && ok "exit 132 hint shown" || bad "132 hint"

SHIM_NO_IMAGE=1 "$M" redpanda-canary v24.3.1 >"$T/o3" 2>&1 && bad "missing image must fail" || ok "missing image refused"
"$M" redpanda-canary 'v1;rm -rf' >/dev/null 2>&1 && bad "odd tag accepted" || ok "odd tag rejected"

SHIM_UP=0 bash -c 'echo SWITCH | "$0" redpanda-switch v24.3.1' "$M" >/dev/null 2>&1 && bad "switch should be refused after failed canary" || ok "switch refused after failed canary"
grep -q REDPANDA_TAG "$E" && bad ".env changed despite failed canary" || ok ".env untouched after failed canary"

echo SWITCH | "$M" redpanda-switch v24.3.1 --skip-canary >"$T/o4" 2>&1 && ok "switch (canary skipped) succeeds" || { bad "switch"; cat "$T/o4"; }
grep -q '^REDPANDA_TAG=v24.3.1$' "$E" && grep -q '^REDPANDA_VOLUME=marketsim_redpanda-data-v24-3-1$' "$E" && ok "new tag + NEW volume written" || { bad "env after switch"; cat "$E"; }
grep -q '^REDPANDA_PREV_TAG=default$' "$E" && ok "previous (default) recorded" || bad "prev recorded"

"$M" redpanda-rollback >"$T/o5" 2>&1 && ok "rollback succeeds" || { bad "rollback"; cat "$T/o5"; }
grep -q 'REDPANDA_' "$E" && { bad "rollback left redpanda keys"; cat "$E"; } || ok "rollback restores the compose defaults"
[ "$fail" = 0 ] && echo "ALL OK" || { echo "FAILED"; exit 1; }
