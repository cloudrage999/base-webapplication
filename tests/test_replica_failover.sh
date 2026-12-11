#!/usr/bin/env bash
# Runs the REAL drctl.sh replica commands (enable / status / promote / enable again / disable) against REAL PostgreSQL servers.
# Docker is replaced by a small stand-in (DOCKER=...) that maps the two containers onto two local postgres instances and the
# named volumes onto folders, so the volume swap that replica-promote does is exercised for real.
# Needs initdb/pg_ctl/pg_basebackup/psql on PATH and a NON-root user.   Run: bash tests/test_replica_failover.sh
set -u
for b in initdb pg_ctl pg_basebackup psql pg_isready; do command -v $b >/dev/null || { echo "!! $b not on PATH (PostgreSQL server binaries, e.g. /usr/lib/postgresql/16/bin)"; exit 2; }; done
[ "$(id -u)" != 0 ] || { echo "!! run as a non-root user (initdb refuses root)"; exit 2; }
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
W="$(mktemp -d)"; export W P1=55461 P2=55462; fail=0
ok() { if eval "$2"; then echo "ok    $1"; else echo "FAIL  $1"; fail=1; fi; }
mkdir -p "$W/bin" "$W/vol" "$W/deploy"; cp -r "$ROOT/docker" "$W/deploy/docker"; DK="$W/deploy/docker"; export DK
printf '#!/bin/sh\nshift; exec "$@"\n' > "$W/bin/su-exec"; printf '#!/bin/sh\nexit 0\n' > "$W/bin/chown"
cat > "$W/bin/docker" <<'SH'
#!/usr/bin/env bash
# docker stand-in: marketsim-postgres -> port P1 on volume POSTGRES_VOLUME, marketsim-postgres-replica -> P2 on POSTGRES_REPLICA_VOLUME
envv() { grep -E "^$1=" "$DK/.env" 2>/dev/null | tail -n1 | cut -d= -f2-; }
pvol() { local v; v="$(envv POSTGRES_VOLUME)"; echo "$W/vol/${v:-marketsim_postgres-data}"; }
rvol() { local v; v="$(envv POSTGRES_REPLICA_VOLUME)"; echo "$W/vol/${v:-marketsim_postgres-replica-data}"; }
port() { [ "$1" = marketsim-postgres-replica ] && echo "$P2" || echo "$P1"; }
up_p() { pg_isready -h "$W" -p "$P1" -q && return 0; pg_ctl -D "$(pvol)" -o "-p $P1 -k $W -c listen_addresses=127.0.0.1" -l "$W/p.log" -w start >/dev/null; }
up_r() { pg_isready -h "$W" -p "$P2" -q && return 0; ( PGDATA="$(rvol)" PRIMARY_HOST=127.0.0.1 PRIMARY_PORT=$P1 REPLICA_SLOT=marketsim_standby POSTGRES_PASSWORD_FILE="$W/pw" \
           setsid sh "$DK/replica/standby-entrypoint.sh" -p "$P2" -k "$W" -c listen_addresses=127.0.0.1 >> "$W/r.log" 2>&1 & echo $! > "$W/r.pid" ); }
stop_d() { pg_ctl -D "$1" -m fast -w stop >/dev/null 2>&1 || true; }
echo "$*" >> "$W/docker.calls"
case "$1" in
  exec) shift; c="$1"; shift
        case "$1" in
          psql) shift; exec psql -h "$W" -p "$(port "$c")" "$@" ;;
          pg_isready) shift; exec pg_isready -h "$W" -p "$(port "$c")" "$@" ;;
          sh) shift; [ "$c" = marketsim-postgres ] && export PGDATA="$(pvol)"; exec sh "$@" ;;
          /usr/local/bin/backup.sh) exit 0 ;;
          *) exit 0 ;;
        esac ;;
  inspect) shift; [ "$1" = -f ] && shift 2; c="$1"
           if [ "$c" = marketsim-postgres-replica ]; then [ -f "$W/r.pid" ] || exit 1; fi
           [ "$c" = marketsim-postgres-replica ] && pg_isready -h "$W" -p "$P2" -q && echo "running (healthy)" || echo "running (starting)"; exit 0 ;;
  compose) shift; args=(); while [ $# -gt 0 ]; do case "$1" in -f|--profile) shift 2 ;; *) args+=("$1"); shift ;; esac; done
           set -- "${args[@]}"; sub="$1"; shift; svc="${*: -1}"
           case "$sub" in
             up)   if [ "$svc" = postgres-replica ]; then up_r; else up_p; fi ;;
             stop) [ "$svc" = postgres ] && stop_d "$(pvol)" ;;
             rm)   [ "$svc" = postgres-replica ] && { [ -f "$W/r.pid" ] && stop_d "$(rvol)"; rm -f "$W/r.pid"; } ;;
           esac; exit 0 ;;
  *) exit 0 ;;
esac
SH
chmod +x "$W/bin/"*; export PATH="$W/bin:$PATH"
cleanup() { for d in "$W"/vol/*; do pg_ctl -D "$d" -m immediate stop >/dev/null 2>&1; done; sleep 1; rm -rf "$W"; }
trap cleanup EXIT
DR() { DOCKER="$W/bin/docker" bash "$DK/drctl.sh" "$@"; }
pq() { psql -h "$W" -p "$1" -U postgres -d trading_db -AtqXc "$2"; }

echo 'Pw-for-repl' > "$W/pw"
printf 'APP_VERSION=1\nCOMPOSE_PROFILES=logs\n' > "$DK/.env"
initdb -D "$W/vol/marketsim_postgres-data" -U postgres --auth-host=scram-sha-256 --auth-local=trust --pwfile="$W/pw" >/dev/null
"$W/bin/docker" compose up -d >/dev/null
psql -h "$W" -p $P1 -U postgres -d postgres -qc "create database trading_db"
pq $P1 "create table orders(id int); insert into orders select generate_series(1,1000)"

echo "== replica-status before anything"
DR replica-status > "$W/o" 2>&1; rc=$?
ok "says not set up, exit non-zero" "[ $rc != 0 ] && grep -q 'not set up' $W/o"

echo "== replica-enable"
REPLICA_WAIT=90 DR replica-enable > "$W/o" 2>&1; rc=$?
[ $rc = 0 ] || tail -n 15 "$W/o" "$W/r.log"
ok "exits 0" "[ $rc = 0 ]"
ok "status printed: streaming" "grep -q 'stream            : streaming' $W/o"
ok "profile added next to the existing one" "grep -qx 'COMPOSE_PROFILES=logs,replica' $DK/.env"
ok "WAL cap set on the primary" "[ \"\$(pq $P1 'show max_slot_wal_keep_size')\" = 20GB ]"
ok "standby has all rows" "[ \"\$(pq $P2 'select count(*) from orders')\" = 1000 ]"
pq $P1 "insert into orders values (1001)"; sleep 2
ok "new commit visible on the standby" "[ \"\$(pq $P2 'select max(id) from orders')\" = 1001 ]"
DR replica-status > "$W/o" 2>&1; rc=$?
ok "replica-status exit 0 and read-only role" "[ $rc = 0 ] && grep -q 'standby (read-only)' $W/o"
REPLICA_WAIT=30 DR replica-enable > "$W/o" 2>&1; rc=$?
ok "running replica-enable again is harmless" "[ $rc = 0 ] && grep -qx 'COMPOSE_PROFILES=logs,replica' $DK/.env && [ \$(grep -c '^host replication' $W/vol/marketsim_postgres-data/pg_hba.conf) = 1 ]"

echo "== dr-status mentions it"
DR dr-status > "$W/o" 2>&1 || true
ok "hot standby line shows streaming" "grep -q 'hot standby: streaming' $W/o"

echo "== replica-promote (the primary is lost)"
echo n | DR replica-promote > "$W/o" 2>&1; rc=$?
ok "without typing PROMOTE nothing happens" "[ $rc != 0 ] && pg_isready -h $W -p $P1 -q && [ \"\$(pq $P2 'select pg_is_in_recovery()')\" = t ]"
pg_ctl -D "$W/vol/marketsim_postgres-data" -m immediate stop >/dev/null   # crash the primary
DR replica-promote --yes > "$W/o" 2>&1; rc=$?
[ $rc = 0 ] || tail -n 15 "$W/o"
ok "promote exits 0" "[ $rc = 0 ]"
ok "warned that the primary did not answer" "grep -q 'does not answer' $W/o"
ok "POSTGRES_VOLUME now the former standby volume" "grep -qx 'POSTGRES_VOLUME=marketsim_postgres-replica-data' $DK/.env"
ok "old primary volume recorded and kept" "[ \"\$(cat $DK/.replica-previous-volume)\" = marketsim_postgres-data ] && [ -s $W/vol/marketsim_postgres-data/PG_VERSION ]"
ok "a fresh standby volume name is set" "grep -qE '^POSTGRES_REPLICA_VOLUME=marketsim_postgres-replica-[0-9]{14}$' $DK/.env"
ok "profile replica removed, logs kept" "grep -qx 'COMPOSE_PROFILES=logs' $DK/.env"
ok "the application's database is writable with every row" "pq $P1 'insert into orders values (1002)' && [ \"\$(pq $P1 'select count(*) from orders')\" = 1002 ]"
ok "it is not in recovery" "[ \"\$(pq $P1 'select pg_is_in_recovery()')\" = f ]"

echo "== replica-enable after the failover builds a new standby from the new primary"
REPLICA_WAIT=90 DR replica-enable > "$W/o" 2>&1; rc=$?
[ $rc = 0 ] || tail -n 15 "$W/o" "$W/r.log"
ok "exits 0 and streams" "[ $rc = 0 ] && grep -q 'stream            : streaming' $W/o"
ok "new standby is on the new volume" "[ -n \"\$(ls $W/vol | grep -E 'replica-[0-9]{14}')\" ]"
ok "it has every row incl. the post-failover one" "[ \"\$(pq $P2 'select count(*) from orders')\" = 1002 ]"

echo "== replica-disable"
DR replica-disable > "$W/o" 2>&1; rc=$?
ok "exits 0" "[ $rc = 0 ]"
ok "slot released on the primary" "[ \"\$(pq $P1 \"select count(*) from pg_replication_slots where slot_name='marketsim_standby'\")\" = 0 ]"
ok "profile removed" "grep -qx 'COMPOSE_PROFILES=logs' $DK/.env"
ok "standby stopped" "! pg_isready -h $W -p $P2 -q"

[ $fail = 0 ] && echo "ALL FAILOVER CHECKS PASSED" || exit 1
