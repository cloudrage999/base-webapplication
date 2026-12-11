#!/usr/bin/env bash
# Backup layout + rotation + size limit, run against stub pg_dump / redis-cli (no Docker needed).
set -u
HERE="$(cd "$(dirname "$0")/.." && pwd)"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin" "$T/run/secrets" "$T/backups/auto"
echo pw > "$T/run/secrets/postgres_password"; echo pw > "$T/run/secrets/redis_password"; echo test-passphrase > "$T/run/secrets/backup_passphrase"
cat > "$T/bin/pg_dump" <<'S'
#!/bin/sh
while [ $# -gt 0 ]; do [ "$1" = -f ] && out="$2"; shift; done; head -c "${FAKE_PG_BYTES:-2048}" /dev/zero > "$out"
S
cat > "$T/bin/pg_restore" <<'S'
#!/bin/sh
exit 0
S
cat > "$T/bin/redis-cli" <<'S'
#!/bin/sh
while [ $# -gt 0 ]; do [ "$1" = --rdb ] && out="$2"; shift; done; printf 'REDIS0011....' > "$out"
S
cat > "$T/bin/psql" <<'S'
#!/bin/sh
# answers "SELECT value FROM app_config WHERE key='X'" from $FAKE_CFG ("KEY=VALUE" lines)
k="$(printf '%s' "$*" | sed -n "s/.*key='\([A-Z_]*\)'.*/\1/p")"; grep "^$k=" "$FAKE_CFG" 2>/dev/null | head -n1 | cut -d= -f2
S
chmod +x "$T/bin/"*
sed -e "s#OUT=/backups/auto#OUT=$T/backups/auto#" -e "s#/run/secrets#$T/run/secrets#g" -e "s#/backups/auto#$T/backups/auto#g" "$HERE/docker/backup/backup.sh" > "$T/backup.sh"
export PATH="$T/bin:$PATH" FAKE_CFG="$T/cfg"; : > "$FAKE_CFG"
run() { sh "$T/backup.sh" once "$@" >"$T/out.log" 2>&1 || { cat "$T/out.log"; return 1; }; }
fail() { echo "FAIL: $*"; cat "$T/out.log" 2>/dev/null | tail -n 20; exit 1; }
today="$(date +%Y-%m-%d)"

run recent || fail "first backup"
[ -f "$T/backups/auto/recent/$today/MANIFEST" ] || fail "recent/<date>/MANIFEST missing"
ls "$T/backups/auto/recent/$today"/pg-*.dump* >/dev/null 2>&1 || fail "pg dump not in recent/<date>"
ls "$T/backups/auto/daily/$today"/pg-* >/dev/null 2>&1 || fail "daily copy missing"
read -r _ ok tag < "$T/backups/auto/.last"; [ "$ok" = 1 ] && [ "$tag" = recent ] || fail ".last"
echo "ok  layout: recent/<date> + daily/<date> + MANIFEST + .last"

# recent rotation: keep newest 3 sets (from System Configuration)
echo "BACKUP_RECENT_KEEP=3" > "$FAKE_CFG"
for i in 1 2 3 4 5; do sleep 1; run recent || fail "loop $i"; done
n="$(find "$T/backups/auto/recent" -name 'pg-*' | wc -l)"; [ "$n" = 3 ] || fail "expected 3 recent sets, got $n"
echo "ok  recent rotation keeps the newest 3 (System Configuration value)"

# age rotation: an old daily folder goes, the newest one stays
mkdir -p "$T/backups/auto/daily/2020-01-01" "$T/backups/auto/manual/2020-01-02"; echo x > "$T/backups/auto/daily/2020-01-01/pg-000000.dump"; echo x > "$T/backups/auto/manual/2020-01-02/pg-000000.dump"
echo "BACKUP_RETENTION_DAYS=30" > "$FAKE_CFG"; run manual || fail "manual"
[ ! -d "$T/backups/auto/daily/2020-01-01" ] && [ ! -d "$T/backups/auto/manual/2020-01-02" ] || fail "old day folders not removed"
[ -d "$T/backups/auto/daily/$today" ] || fail "newest daily must stay"
echo "ok  folders older than BACKUP_RETENTION_DAYS are removed, newest daily kept"

# size limit: 1 GB limit, ~1.2 GB of old sets -> oldest removed, newest set of each tag survives
rm -rf "$T/backups/auto"/*; mkdir -p "$T/backups/auto"
for d in 2026-01-01 2026-01-02 2026-01-03; do mkdir -p "$T/backups/auto/recent/$d"; head -c 420000000 /dev/zero > "$T/backups/auto/recent/$d/pg-010101.dump"; done
printf 'BACKUP_MAX_TOTAL_GB=1\nBACKUP_RECENT_KEEP=50\n' > "$FAKE_CFG"; run recent || fail "size run"
used=$(du -sk "$T/backups/auto" | awk '{print int($1/1024)}'); [ "$used" -le 1024 ] || fail "still $used MB above the 1 GB limit"
[ -d "$T/backups/auto/recent/$today" ] || fail "newest set was removed by the size limit"
echo "ok  size limit trims the oldest sets and never the newest"
echo "ALL OK"
