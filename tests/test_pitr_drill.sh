#!/bin/bash
# End-to-end drill of docker/backup/pitr.sh against a REAL PostgreSQL (no Docker needed): stream WAL, take a base backup, commit rows at known
# moments, "lose" the database, and rebuild it at a chosen moment. Needs the PostgreSQL server binaries (initdb, pg_ctl, pg_receivewal,
# pg_basebackup) and must run as a normal user (PostgreSQL refuses root):   runuser -u postgres -- bash tests/test_pitr_drill.sh
set -Eeuo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BIN="${PG_BIN:-$(ls -d /usr/lib/postgresql/*/bin 2>/dev/null | sort -V | tail -n1)}"; export PATH="$BIN:$PATH"
W="${PITR_TEST_DIR:-/tmp/pitr-drill}"; rm -rf "$W"; mkdir -p "$W"; cd "$W"
P1=55432; P2=55433
fail() { echo "FAIL: $*"; exit 1; }
ok()   { echo "ok    $*"; }
echo secretpw > pw.txt; echo 'correct horse battery staple' > pass.txt; chmod 600 pw.txt pass.txt
initdb -D pg1 -U postgres --auth-host=scram-sha-256 --auth-local=trust --pwfile=pw.txt >/dev/null
echo "host replication postgres 127.0.0.1/32 scram-sha-256" >> pg1/pg_hba.conf
pg_ctl -D pg1 -o "-p $P1 -k $W -c listen_addresses=127.0.0.1 -c max_slot_wal_keep_size=2GB" -l pg1.log -w start >/dev/null
trap 'pg_ctl -D pg1 -m immediate stop >/dev/null 2>&1 || true; pg_ctl -D pg2 -m immediate stop >/dev/null 2>&1 || true; kill $(jobs -p) 2>/dev/null || true' EXIT
export PGPASSWORD=secretpw
PSQL=(psql -h 127.0.0.1 -p $P1 -U postgres -Atq)
"${PSQL[@]}" -d postgres -c "create database trading_db"
"${PSQL[@]}" -d trading_db -c "create table t(id serial primary key, note text, at timestamptz default now())"
ins() { "${PSQL[@]}" -d trading_db -c "insert into t(note) values ('$1')"; }
ins before-everything

# the code under test
export OUT="$W/auto" PGH=127.0.0.1 PGP=$P1 PGU=postgres PGD=trading_db BACKUP_PASSPHRASE_FILE="$W/pass.txt"
mkdir -p "$OUT/recent/2026-01-01"
# shellcheck disable=SC1091
. "$HERE/docker/backup/pitr.sh"
pitr_status | grep -q "PITR: off" && ok "status says off before enabling"
mkdir -p "$OUT/wal"; touch "$OUT/wal/.pitr"
pitr_receiver_loop > recv.log 2>&1 &
sleep 4
pitr_base "$OUT/recent/2026-01-01" && ok "base backup taken"
ls "$OUT"/recent/2026-01-01/pitr-base-*.info >/dev/null && ok ".info written: $(tr '\n' ' ' < "$OUT"/recent/2026-01-01/pitr-base-*.info)"
openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass file:pass.txt -in "$OUT"/recent/2026-01-01/pitr-base-*.tar.gz.enc | tar -tz > base.lst; grep -qx "PG_VERSION" base.lst && ok "base archive decrypts and holds a data directory"
! grep -q "PG_VERSION" <(head -c 2000 "$OUT"/recent/2026-01-01/pitr-base-*.tar.gz.enc | strings) && ok "base archive is not plaintext"
ins one; ins two
sleep 2; T1="$(date '+%Y-%m-%d %H:%M:%S%z')"; sleep 2        # <- the moment we will want to go back to
ins three-after-T1; ins four-after-T1
"${PSQL[@]}" -d trading_db -c "select pg_switch_wal()" >/dev/null; sleep 3
pitr_seal && ok "segments sealed"; ls "$OUT/wal/enc" | head -n3
pitr_status || true
# the live data is destroyed
pg_ctl -D pg1 -m immediate stop >/dev/null
rm -rf pg1; ok "primary destroyed"
# --- restore to T1
info="$(pitr_pick_base "$OUT" "$T1")" || fail "no base picked"; ok "picked base $(basename "$info")"
pitr_stage_wal "$OUT" "$W/stage" && ok "WAL staged ($(ls "$W/stage" | wc -l) files)"
mkdir -m 700 pg2; pitr_prepare "$info" "$W/pg2" "$W/stage" "$T1"
pg_ctl -D pg2 -o "-p $P2 -k $W -c listen_addresses=127.0.0.1" -l pg2.log -w -t 120 start >/dev/null || { cat pg2.log; fail "restored cluster did not start"; }
for i in $(seq 60); do [ "$(psql -h 127.0.0.1 -p $P2 -U postgres -Atq -d postgres -c 'select pg_is_in_recovery()')" = f ] && break; sleep 1; done
got="$(psql -h 127.0.0.1 -p $P2 -U postgres -Atq -d trading_db -c "select string_agg(note, ',' order by id) from t")"
echo "      restored to $T1 -> rows: $got"
[ "$got" = "before-everything,one,two" ] && ok "point-in-time restore stops exactly at the chosen moment" || fail "wrong rows at T1: $got"
pg_ctl -D pg2 -m fast stop >/dev/null
# --- restore to latest
rm -rf pg2; mkdir -m 700 pg2; pitr_prepare "$info" "$W/pg2" "$W/stage" latest
pg_ctl -D pg2 -o "-p $P2 -k $W -c listen_addresses=127.0.0.1" -l pg2.log -w -t 120 start >/dev/null || { cat pg2.log; fail "latest restore did not start"; }
for i in $(seq 60); do [ "$(psql -h 127.0.0.1 -p $P2 -U postgres -Atq -d postgres -c 'select pg_is_in_recovery()')" = f ] && break; sleep 1; done
got="$(psql -h 127.0.0.1 -p $P2 -U postgres -Atq -d trading_db -c "select string_agg(note, ',' order by id) from t")"
[ "$got" = "before-everything,one,two,three-after-T1,four-after-T1" ] && ok "restore to the latest commit has every row" || fail "wrong rows at latest: $got"
# --- the restored server is the new primary: start a NEW chain on it, keep archiving, and restore again from that
pitr_new_chain; ok "new chain started (old WAL set aside: $(ls -d "$OUT"/wal.chain-* | wc -l) folder)"
export PGP=$P2
pitr_receiver_loop > recv2.log 2>&1 &
sleep 5
set2="$OUT/recent/2026-01-02"; mkdir -p "$set2"; pitr_base "$set2" && ok "base backup on the new timeline"
P2Q=(psql -h 127.0.0.1 -p $P2 -U postgres -Atq -d trading_db)
"${P2Q[@]}" -c "insert into t(note) values ('tl2-a'),('tl2-b')"; sleep 2; T2="$(date '+%Y-%m-%d %H:%M:%S%z')"; sleep 2
"${P2Q[@]}" -c "insert into t(note) values ('tl2-late')"; "${P2Q[@]}" -c "select pg_switch_wal()" >/dev/null; sleep 3; pitr_seal
pg_ctl -D pg2 -m immediate stop >/dev/null; rm -rf pg2 stage
info2="$(pitr_pick_base "$OUT" "$T2")" || fail "no base for the new chain"
case "$info2" in *2026-01-02*) ok "only the current chain's base is picked ($(basename "$info2"))";; *) fail "picked a base from the old chain: $info2";; esac
pitr_stage_wal "$OUT" "$W/stage"; mkdir -m 700 pg2; pitr_prepare "$info2" "$W/pg2" "$W/stage" "$T2"
pg_ctl -D pg2 -o "-p $P2 -k $W -c listen_addresses=127.0.0.1" -l pg2b.log -w -t 120 start >/dev/null || { cat pg2b.log; fail "second restore did not start"; }
for i in $(seq 60); do [ "$(psql -h 127.0.0.1 -p $P2 -U postgres -Atq -d postgres -c 'select pg_is_in_recovery()')" = f ] && break; sleep 1; done
got="$("${P2Q[@]}" -c "select string_agg(note, ',' order by id) from t")"
[ "$got" = "before-everything,one,two,three-after-T1,four-after-T1,tl2-a,tl2-b" ] && ok "a second restore (on the new timeline) stops at its chosen moment" || fail "wrong rows after 2nd restore: $got"
# --- prune keeps what the base needs
n0="$(ls "$OUT/wal/enc" | wc -l)"; pitr_prune "$OUT"; n1="$(ls "$OUT/wal/enc" | wc -l)"; [ "$n1" -ge 1 ] && ok "prune keeps segments the oldest base needs ($n0 -> $n1)"
# --- a wrong passphrase must not restore
echo wrong > pass2.txt; BACKUP_PASSPHRASE_FILE="$W/pass2.txt" bash -c ". $HERE/docker/backup/pitr.sh; mkdir -m 700 $W/pg3; pitr_prepare '$info' $W/pg3 $W/stage latest" >/dev/null 2>&1 && fail "wrong passphrase was accepted" || ok "a wrong passphrase is refused"
echo "ALL PITR DRILL CHECKS PASSED"
