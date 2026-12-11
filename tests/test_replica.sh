#!/usr/bin/env bash
# End-to-end check of docker/replica/standby-entrypoint.sh against REAL PostgreSQL binaries (no Docker): a primary with a
# password, the standby copied from it, rows streaming across, the password kept out of postgresql.auto.conf, a missing slot
# refused cleanly, a restart reusing the copy, and promotion turning the standby writable.
# Needs initdb/pg_ctl/pg_basebackup/psql on PATH and a NON-root user (initdb refuses root).   Run: bash tests/test_replica.sh
set -u
for b in initdb pg_ctl pg_basebackup psql pg_isready; do command -v $b >/dev/null || { echo "!! $b not on PATH (PostgreSQL server binaries, e.g. /usr/lib/postgresql/16/bin)"; exit 2; }; done
[ "$(id -u)" != 0 ] || { echo "!! run as a non-root user (initdb refuses root)"; exit 2; }
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; EP="$ROOT/docker/replica/standby-entrypoint.sh"
W="$(mktemp -d)"; P1=55441; P2=55442; fail=0
ok()  { if eval "$2"; then echo "ok    $1"; else echo "FAIL  $1"; fail=1; fi; }
cleanup() { pg_ctl -D "$W/pg1" -m immediate stop >/dev/null 2>&1; [ -n "${SB:-}" ] && kill "$SB" 2>/dev/null; pg_ctl -D "$W/sb" -m immediate stop >/dev/null 2>&1; sleep 1; rm -rf "$W"; }
trap cleanup EXIT
# test shims: the container runs as root and drops to postgres with su-exec; here we already are the unprivileged user
mkdir -p "$W/bin"; printf '#!/bin/sh\nshift; exec "$@"\n' > "$W/bin/su-exec"; printf '#!/bin/sh\nexit 0\n' > "$W/bin/chown"; chmod +x "$W/bin/"*
export PATH="$W/bin:$PATH"
echo 'S3cret-pw' > "$W/pw"
initdb -D "$W/pg1" -U postgres --auth-host=scram-sha-256 --auth-local=trust --pwfile="$W/pw" >/dev/null
echo "host replication postgres 127.0.0.1/32 scram-sha-256" >> "$W/pg1/pg_hba.conf"
pg_ctl -D "$W/pg1" -o "-p $P1 -k $W -c listen_addresses=127.0.0.1" -l "$W/pg1.log" -w start >/dev/null
q1() { psql -h "$W" -p $P1 -U postgres -d postgres -Atqc "$1"; }
q2() { psql -h "$W" -p $P2 -U postgres -d postgres -Atqc "$1"; }
q1 "create table t(v text); insert into t values ('before')"

run_sb() {  # start the entrypoint in the background on the standby port
    PGDATA="$W/sb" PRIMARY_HOST=127.0.0.1 PRIMARY_PORT=$P1 REPLICA_SLOT=sbslot POSTGRES_PASSWORD_FILE="$W/pw" \
        sh "$EP" -p $P2 -k "$W" -c listen_addresses=127.0.0.1 > "$W/sb.log" 2>&1 & SB=$!
}
wait_up() { for _ in $(seq 60); do pg_isready -h "$W" -p $P2 -q && return 0; kill -0 "$SB" 2>/dev/null || return 1; sleep 1; done; return 1; }

echo "== a missing slot is refused and leaves no half copy"
run_sb; wait "$SB"; rc=$?
ok "entrypoint exits non-zero" "[ $rc != 0 ]"
ok "the volume holds no PG_VERSION and no .incoming" "[ ! -e $W/sb/PG_VERSION ] && [ ! -e $W/sb/.incoming ]"
ok "the log says to run replica-enable" "grep -q replica-enable $W/sb.log"

echo "== first start copies the primary and follows it"
q1 "select pg_create_physical_replication_slot('sbslot')" >/dev/null
run_sb
ok "standby comes up" "wait_up"
ok "it is in recovery (read-only)" "[ \"\$(q2 'select pg_is_in_recovery()')\" = t ]"
ok "rows copied" "[ \"\$(q2 'select min(v) from t')\" = before ]"
q1 "insert into t values ('after')"; sleep 2
ok "new rows stream across" "[ \"\$(q2 'select count(*) from t')\" = 2 ]"
ok "the primary sees it streaming on the slot" "[ \"\$(q1 \"select active from pg_replication_slots where slot_name='sbslot'\")\" = t ]"
ok "a write on the standby is refused" "! q2 \"insert into t values ('x')\" 2>/dev/null"
ok "no password in postgresql.auto.conf" "! grep -q 'S3cret-pw' $W/sb/postgresql.auto.conf && grep -q 'passfile=' $W/sb/postgresql.auto.conf"
ok "passfile is private" "[ \"\$(stat -c %a $W/sb/.pgpass)\" = 600 ]"

echo "== restart reuses the copy"
pg_ctl -D "$W/sb" -m fast stop >/dev/null; wait "$SB" 2>/dev/null
run_sb
ok "standby comes back" "wait_up"
ok "log shows no second copy" "! grep -q 'copying the primary' $W/sb.log"
q1 "insert into t values ('third')"; sleep 2
ok "streaming resumes" "[ \"\$(q2 'select count(*) from t')\" = 3 ]"

echo "== promotion"
ok "pg_promote succeeds" "[ \"\$(q2 'select pg_promote(true, 30)')\" = t ]"
ok "it is writable now" "q2 \"insert into t values ('promoted')\" && [ \"\$(q2 'select count(*) from t')\" = 4 ]"
ok "standby.signal is gone" "[ ! -e $W/sb/standby.signal ]"

[ $fail = 0 ] && echo "ALL REPLICA CHECKS PASSED" || { echo "--- standby log"; tail -20 "$W/sb.log"; exit 1; }
