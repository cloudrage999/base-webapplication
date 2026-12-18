#!/usr/bin/env bash
# The simulated test stack: everything the application talks to, on one machine, without Docker.
#   PostgreSQL (existing local server; the database is created and loaded from backend/schema.sql when missing)
#   Redis 6379 (app) + 6391 (backend tests) · fakeguacd (desktop gateway, 4822) · backend (REMOTE_SIM=1, port API_PORT)
#   Vite dev server (port UI_PORT) · test users (seed_users.py). Ports, database and Redis numbers: see env.sh
# Usage: testkit/stack.sh up | down | status | restart-backend | logs
set -u
. "$(cd "$(dirname "$0")" && pwd)/env.sh"
LOG=${LOG_DIR:-/tmp/appbase-kit}; mkdir -p "$LOG"; chmod 1777 "$LOG"

launch()  { local dir=$1 log=$2; shift 2; (cd "$dir" && setsid -f "$@" > "$log" 2>&1 < /dev/null); }   # fully detached
health()  { curl -s -m2 -o /dev/null -w '%{http_code}' localhost:$API_PORT/health 2>/dev/null; }
healthy() { [ "$(health)" = 200 ] && ! curl -s -m2 localhost:$API_PORT/health 2>/dev/null | grep -q degraded; }   # answering AND its Redis / DB fine
pg_up()   { pg_isready -h 127.0.0.1 -p 5432 -U postgres -q 2>/dev/null; }
start_pg() {
    pg_up && return 0
    local PGB; PGB=$(ls -d /usr/lib/postgresql/*/bin 2>/dev/null | tail -1)
    if [ -d "${PGDATA_DIR:-/tmp/pgmain}" ]; then           # the test cluster (has the trading user and data) wins over the system one
        su postgres -c "$PGB/pg_ctl -D ${PGDATA_DIR:-/tmp/pgmain} -l $LOG/pg.log -o '-k /tmp' start" >/dev/null 2>&1 \
            || "$PGB/pg_ctl" -D "${PGDATA_DIR:-/tmp/pgmain}" -l "$LOG/pg.log" -o '-k /tmp' start >/dev/null 2>&1 || true
    else
        service postgresql start >/dev/null 2>&1 || true
    fi
    for _ in $(seq 20); do pg_up && return 0; sleep 1; done
    echo "!! PostgreSQL is not answering on 127.0.0.1:5432"; return 1
}
ensure_db() {   # a fresh database gets the schema of a fresh install (what Postgres does with schema.sql on a new volume)
    local PSQL=(psql -h 127.0.0.1 -U trading -d postgres -qtAc); export PGPASSWORD=${PGPASSWORD:-trading}
    "${PSQL[@]}" "SELECT 1 FROM pg_database WHERE datname='$KIT_DB'" | grep -q 1 && return 0
    "${PSQL[@]}" "CREATE DATABASE $KIT_DB" && psql -h 127.0.0.1 -U trading -d "$KIT_DB" -q -v ON_ERROR_STOP=1 -f "$REPO/backend/schema.sql" >/dev/null \
        && echo "database $KIT_DB created from backend/schema.sql" || { echo "!! could not create $KIT_DB"; return 1; }
}
start_backend() {
    launch "$REPO/backend/app" "$LOG/backend.log" "$PY" -m uvicorn main:app --host 127.0.0.1 --port "$API_PORT" --log-level warning ${UVICORN_ARGS:-}
    for _ in $(seq 60); do [ "$(health)" = 200 ] && return 0; sleep 1; done
    echo "!! backend did not come up: $LOG/backend.log"; tail -5 "$LOG/backend.log"; return 1
}
start_redis() { for p in 6379 6391; do redis-cli -p $p ping >/dev/null 2>&1 || redis-server --port $p --daemonize yes --save '' >/dev/null; done; }
up() {
    start_pg || exit 1
    ensure_db || exit 1
    start_redis
    pgrep -f "[f]akeguacd.py" >/dev/null || launch "$KIT" "$LOG/fakeguacd.log" python3 "$KIT/sim/fakeguacd.py"
    if [ "$(health)" = 200 ] && ! healthy; then           # started while PostgreSQL or Redis was down: it would stay degraded
        echo "backend is degraded: restarting it"; pkill -f "uvicorn main:app --host 127.0.0.1 --port $API_PORT"; sleep 1
    fi
    [ "$(health)" = 200 ] || start_backend || exit 1
    curl -sf -o /dev/null "http://127.0.0.1:$UI_PORT/static/" || API_TARGET="http://localhost:$API_PORT" launch "$REPO/frontend-src" "$LOG/vite.log" npx vite --host 127.0.0.1 --port "$UI_PORT" --strictPort
    for _ in $(seq 40); do curl -sf -o /dev/null "http://127.0.0.1:$UI_PORT/static/" && break; sleep 1; done
    (cd "$REPO/backend/app" && "$PY" "$KIT/seed_users.py" 2>&1 | tail -1)
    status
}
down() {
    pkill -f "uvicorn main:app --host 127.0.0.1 --port $API_PORT"; pkill -f "[v]ite --host 127.0.0.1 --port $UI_PORT"
    [ -n "${KEEP_GUACD:-}" ] || pkill -f "[f]akeguacd.py"
    echo "stopped (PostgreSQL and Redis left running)"
}
status() {
    printf 'postgres:%s redis:%s fakeguacd:%s backend(%s):%s vite(%s):%s\n' \
        "$(pg_up && echo ok || echo DOWN)" "$(redis-cli -p 6379 ping 2>/dev/null || echo DOWN)" \
        "$(pgrep -f '[f]akeguacd.py' >/dev/null && echo ok || echo DOWN)" "$API_PORT" "$(health)" "$UI_PORT" "$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$UI_PORT/static/")"
}
case "${1:-status}" in
    up) up ;; down) down ;; status) status ;;
    restart-backend) start_pg && start_redis; pkill -f "uvicorn main:app --host 127.0.0.1 --port $API_PORT"; sleep 1; start_backend && status ;;
    logs) tail -n 30 "$LOG"/*.log ;;
    *) echo "usage: $0 up|down|status|restart-backend|logs"; exit 2 ;;
esac
