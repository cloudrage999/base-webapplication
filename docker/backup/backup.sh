#!/bin/sh
# Scheduled backups of Postgres (pg_dump -Fc, verified with pg_restore -l) and Redis (RDB via replication, verified by header).
# Optional AES-256 encryption when /run/secrets/backup_passphrase exists.
#
# Layout (everything under /backups/auto, i.e. <install dir>/backups/auto):
#   recent/<YYYY-MM-DD>/        every BACKUP_INTERVAL_HOURS (tag "recent"): the newest BACKUP_RECENT_KEEP sets are kept
#   daily/<YYYY-MM-DD>/         the first good set of each day (tag "daily"): kept BACKUP_RETENTION_DAYS days
#   manual/<YYYY-MM-DD>/        made with `backup.sh once manual` (./manage.sh backup-now): kept BACKUP_RETENTION_DAYS days
#   pre-update/<YYYY-MM-DD>/    made before an update (./manage.sh backup-now pre-update): newest BACKUP_PRE_UPDATE_KEEP kept
#   (files of older versions that lie directly in auto/ are still found, rotated by age and counted in the size)
# Each folder holds   pg-HHMMSS.dump[.enc]   and   redis-HHMMSS.rdb.gz[.enc]   and a   MANIFEST   line per file (size, sha256).
#
# Limits are System Configuration keys (Configuration tab > System Configuration), read from the database before every run;
# the environment values below are only the fallback when the database cannot be read:
#   BACKUP_RETENTION_DAYS (30)  BACKUP_RECENT_KEEP (8)  BACKUP_PRE_UPDATE_KEEP (5)  BACKUP_MAX_TOTAL_GB (50)  BACKUP_INTERVAL_HOURS (6)
# When the total size is above BACKUP_MAX_TOTAL_GB the oldest backups are removed (recent first, then old daily/manual), but the
# newest complete set of every tag is never removed - the limit can never leave you with no backup at all.
#
# Optional point-in-time recovery (pitr.sh, ./manage.sh pitr-enable): continuous WAL in wal/live + encrypted copies in wal/enc, and a
# pitr-base-HHMMSS.tar.gz.enc (+ .info) in every set. Off by default.
#
# One-shot: backup.sh once [tag]   |   daemon (default): every BACKUP_INTERVAL_HOURS
set -eu
# Locations are overridable so the whole script can be exercised on a plain machine (tests/test_backup_drill.py does exactly that).
OUT="${BACKUP_OUT:-/backups/auto}"
PGH="${BACKUP_PG_HOST:-postgres}"; PGU="${BACKUP_PG_USER:-postgres}"; PGD="${BACKUP_PG_DB:-trading_db}"; PGP="${BACKUP_PG_PORT:-5432}"
RDH="${BACKUP_REDIS_HOST:-redis}"; RDP="${BACKUP_REDIS_PORT:-6379}"
CFG="${BACKUP_CFG_DIR:-/cfg}"                 # the docker/ folder, mounted read-only: .env, secrets, certs, nginx.conf, monitoring/...
GRAF="${BACKUP_GRAFANA_DIR:-/grafana}"        # the Grafana data volume, mounted read-only
PGPASSWORD="$(cat "${BACKUP_PG_PASSWORD_FILE:-/run/secrets/postgres_password}")"; export PGPASSWORD
REDISCLI_AUTH="$(cat "${BACKUP_REDIS_PASSWORD_FILE:-/run/secrets/redis_password}" 2>/dev/null || true)"
if [ -n "$REDISCLI_AUTH" ]; then export REDISCLI_AUTH; else unset REDISCLI_AUTH; fi
PASS="${BACKUP_PASSPHRASE_FILE:-/run/secrets/backup_passphrase}"
log() { echo "$(date -Iseconds) backup: $*"; }
# Point-in-time recovery (opt-in, see pitr.sh): continuous WAL + a base backup in every set while it is switched on
PITR_LIB="${PITR_LIB:-$(dirname "$0")/pitr.sh}"; [ -f "$PITR_LIB" ] || PITR_LIB=/usr/local/bin/pitr.sh
# shellcheck disable=SC1090
[ -f "$PITR_LIB" ] && . "$PITR_LIB"
pitr_active() { command -v pitr_on >/dev/null 2>&1 && pitr_on; }

# cfg KEY DEFAULT_FROM_ENV  -> value from the app_config table, else the environment, else the default; always a positive integer
cfg() {
    v="$(psql -h "$PGH" -p "$PGP" -U "$PGU" -d "$PGD" -Atc "SELECT value FROM app_config WHERE key='$1'" 2>/dev/null | head -n1 | tr -cd '0-9')" || v=""
    [ -n "$v" ] || v="$(eval "printf %s \"\${$1:-}\"" | tr -cd '0-9')"
    [ -n "$v" ] || v="$2"
    echo "$v"
}
settings() {
    RETENTION_DAYS="$(cfg BACKUP_RETENTION_DAYS 30)"; RECENT_KEEP="$(cfg BACKUP_RECENT_KEEP 8)"
    PRE_KEEP="$(cfg BACKUP_PRE_UPDATE_KEEP 5)"; MAX_GB="$(cfg BACKUP_MAX_TOTAL_GB 50)"; INTERVAL_H="$(cfg BACKUP_INTERVAL_HOURS 6)"
    [ "$RETENTION_DAYS" -ge 1 ] || RETENTION_DAYS=30; [ "$RECENT_KEEP" -ge 1 ] || RECENT_KEEP=8
    [ "$PRE_KEEP" -ge 1 ] || PRE_KEEP=5; [ "$MAX_GB" -ge 1 ] || MAX_GB=50; [ "$INTERVAL_H" -ge 1 ] || INTERVAL_H=6
}
enc() { # enc <file>  -> file.enc, original removed. No passphrase = the backup is REFUSED (unless BACKUP_ALLOW_PLAINTEXT=1)
    if [ ! -s "$PASS" ]; then
        [ "${BACKUP_ALLOW_PLAINTEXT:-0}" = 1 ] && return 0
        log "NO PASSPHRASE: refusing to leave an unencrypted backup (set BACKUP_PASSPHRASE in docker/.env and run ./secretsctl.sh render)"; rm -f "$1"; return 1
    fi
    openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -salt -pass "file:$PASS" -in "$1" -out "$1.enc" && rm -f "$1"
}
manifest() { # manifest <dir> <file...>
    d="$1"; shift; for f in "$@"; do [ -f "$f" ] && echo "$(basename "$f") $(wc -c < "$f") $(sha256sum "$f" | cut -d' ' -f1)" >> "$d/MANIFEST"; done
}
day_dir() { echo "$OUT/$1/$(date +%Y-%m-%d)"; }

sign_manifest() { # sign_manifest <dir>: HMAC-SHA256 of the MANIFEST with the passphrase, so a tampered manifest/file is detected on restore
    [ -s "$PASS" ] && [ -f "$1/MANIFEST" ] || return 0
    openssl dgst -sha256 -hmac "$(cat "$PASS")" "$1/MANIFEST" | awk '{print $NF}' > "$1/MANIFEST.hmac"
}
readme() { # a self-explaining note next to the backups, so whoever copies the folder to another machine knows what to do
    [ -f "$OUT/RESTORE.txt" ] && return 0
    cat > "$OUT/RESTORE.txt" <<'EOT'
BACKUP FOLDER LAYOUT
  recent/<date>/       every few hours, the newest sets only            daily/<date>/   first good set of each day (kept N days)
  manual/<date>/       made by hand (./manage.sh backup-now)            pre-update/<date>/   made before an update
  in every folder:  pg-HHMMSS.dump.enc (PostgreSQL)  redis-HHMMSS.rdb.gz.enc (Redis)  config-HHMMSS.tgz.enc (.env without the passphrase,
                    secrets incl. ENCRYPTION_KEY, certificates, nginx/monitoring config)  grafana-HHMMSS.tgz.enc (Grafana data)
                    MANIFEST (size + sha256 of every file)  MANIFEST.hmac (signature of the manifest)
  Files are AES-256 encrypted with the BACKUP PASSPHRASE. The passphrase is NOT in these folders: keep it elsewhere (password manager / safe).

OPEN A FILE ON ANY MACHINE THAT HAS OPENSSL (no application needed):
  printf %s 'THE-PASSPHRASE' > pass.txt
  openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass file:pass.txt -in pg-120000.dump.enc -out pg.dump        # then: pg_restore -d <db> pg.dump
  openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass file:pass.txt -in config-120000.tgz.enc | tar -tz           # list the configuration archive
CHECK A SET:  ./manage.sh backup-verify <folder>      FULL RECOVERY ON A NEW SERVER:  docs/en/5_Backup_and_Disaster_Recovery_Guide_EN.pdf  (./manage.sh restore-all <folder>)
EOT
}
verify_dir() { # verify_dir <dir>: every file matches the manifest, the manifest signature is valid, every .enc decrypts
    d="$1"; bad=0
    [ -f "$d/MANIFEST" ] || { echo "no MANIFEST in $d"; return 1; }
    while read -r name size sum; do
        [ -f "$d/$name" ] || { echo "MISSING $name"; bad=1; continue; }
        [ "$(wc -c < "$d/$name")" = "$size" ] && [ "$(sha256sum "$d/$name" | cut -d' ' -f1)" = "$sum" ] || { echo "CORRUPT $name"; bad=1; continue; }
        case "$name" in *.enc) openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass "file:$PASS" -in "$d/$name" >/dev/null 2>&1 || { echo "CANNOT DECRYPT $name (wrong passphrase?)"; bad=1; continue; } ;; esac
        echo "ok      $name"
    done < "$d/MANIFEST"
    if [ -f "$d/MANIFEST.hmac" ]; then
        [ -s "$PASS" ] && [ "$(openssl dgst -sha256 -hmac "$(cat "$PASS")" "$d/MANIFEST" | awk '{print $NF}')" = "$(cat "$d/MANIFEST.hmac")" ] && echo "ok      MANIFEST signature" || { echo "BAD SIGNATURE on MANIFEST (tampered, or the wrong passphrase)"; bad=1; }
    else echo "note    no MANIFEST.hmac (set made by an older version)"; fi
    return $bad
}

one() {  # one <tag>
    tag="${1:-recent}"; ts="$(date +%H%M%S)"; ok=1
    dir="$(day_dir "$tag")"; mkdir -p "$dir"; chmod 700 "$OUT" "$OUT/$tag" "$dir" 2>/dev/null || true
    pgf=""; rdf=""; cff=""; grf=""
    f="$dir/pg-$ts.dump"
    if pg_dump -h "$PGH" -p "$PGP" -U "$PGU" -d "$PGD" -Fc -f "$f.part" && pg_restore -l "$f.part" >/dev/null; then
        mv "$f.part" "$f"
        if enc "$f"; then pgf="$(ls "$f"* | head -n1)"; log "[$tag] postgres ok ($(wc -c < "$pgf") bytes)"; else ok=0; fi
    else rm -f "$f.part"; log "[$tag] POSTGRES BACKUP FAILED"; ok=0; fi
    r="$dir/redis-$ts.rdb"
    if redis-cli -h "$RDH" -p "$RDP" --rdb "$r.part" >/dev/null 2>&1 && [ "$(head -c5 "$r.part")" = "REDIS" ]; then
        mv "$r.part" "$r"; gzip -c "$r" > "$r.gz" && rm -f "$r"   # -c: plain `gzip -f` copies owner/mode/time onto the result and fails with "Operation not permitted" on NTFS/exFAT/NFS volumes
        if enc "$r.gz"; then rdf="$(ls "$r.gz"* | head -n1)"; log "[$tag] redis ok"; else ok=0; fi
    else rm -f "$r.part"; log "[$tag] REDIS BACKUP FAILED"; ok=0; fi
    # configuration + secrets + certificates: without ENCRYPTION_KEY the stored hub/DB credentials in the dump cannot be read, so it is part of the set.
    # The backup passphrase itself is NEVER inside (it is the key to this archive: keep it somewhere else).
    if [ -d "$CFG" ]; then
        c="$dir/config-$ts.tgz"; stage="$(mktemp -d)"
        ( cd "$CFG" && for x in secrets certs nginx.conf resources.conf monitoring akhq backup ca; do [ -e "$x" ] && cp -a "$x" "$stage/" 2>/dev/null; done
          [ -f .env ] && grep -v '^BACKUP_PASSPHRASE=' .env > "$stage/env" 2>/dev/null; true )
        rm -f "$stage/secrets/backup_passphrase" "$stage/secrets/backup_passphrase.tmp"
        if tar -C "$stage" -czf "$c.part" . 2>/dev/null && tar -tzf "$c.part" >/dev/null 2>&1; then
            mv "$c.part" "$c"; if enc "$c"; then cff="$(ls "$c"* | head -n1)"; log "[$tag] config ok"; else ok=0; fi
        else rm -f "$c.part"; log "[$tag] CONFIG BACKUP FAILED"; ok=0; fi
        rm -rf "$stage"
    fi
    if [ -d "$GRAF" ] && [ -n "$(ls -A "$GRAF" 2>/dev/null)" ]; then      # dashboards / users edited inside Grafana (provisioned ones come from files)
        g="$dir/grafana-$ts.tgz"
        # tar exit 1 = "some files changed/unreadable" is not fatal for dashboards; only a real failure (>1) or an empty archive is.
        trc=0; terr="$(tar -C "$GRAF" -czf "$g.part" . 2>&1 >/dev/null)" || trc=$?
        [ -n "$terr" ] && log "[$tag] grafana tar: $(echo "$terr" | head -n2 | tr '\n' ' ')"
        if [ "$trc" -le 1 ] && [ -s "$g.part" ] && tar -tzf "$g.part" >/dev/null 2>&1; then mv "$g.part" "$g"; if enc "$g"; then grf="$(ls "$g"* | head -n1)"; log "[$tag] grafana ok"; else ok=0; fi
        else rm -f "$g.part"; log "[$tag] grafana backup skipped (unreadable)"; fi
    fi
    bsf=""
    if pitr_active; then
        PITR_BASE_FILES=""
        if pitr_base "$dir"; then bsf="$PITR_BASE_FILES"; log "[$tag] pitr base ok"; else log "[$tag] PITR BASE BACKUP FAILED"; ok=0; fi
    fi
    manifest "$dir" $pgf $rdf $cff $grf $bsf
    sign_manifest "$dir"
    readme
    # the first complete set of each day is also the "daily" backup (a copy: rotation of one tag never touches the other)
    if [ "$ok" = 1 ] && [ "$tag" = recent ]; then
        dd="$(day_dir daily)"
        if ! ls "$dd"/pg-* >/dev/null 2>&1; then
            mkdir -p "$dd" && cp $pgf $rdf $cff $grf $bsf "$dd"/ && manifest "$dd" $(for x in $pgf $rdf $cff $grf $bsf; do echo "$dd/$(basename "$x")"; done) && sign_manifest "$dd" && log "daily copy stored ($dd)"
        fi
    fi
    echo "$(date +%s) $ok $tag" > "$OUT/.last"      # read by the monitoring check / manage.sh status
    settings; rotate || true; mirror || ok=0
    return $((1-ok))
}

# ---- rotation -------------------------------------------------------------------------------------------------------------
older_than() { # older_than <days>  -> date YYYY-MM-DD that many days ago
    date -d "@$(( $(date +%s) - $1 * 86400 ))" +%Y-%m-%d
}
rm_old_days() { # rm_old_days <tag> <days>: delete day folders older than <days>, but never the newest one
    tag="$1"; cutoff="$(older_than "$2")"; [ -d "$OUT/$tag" ] || return 0
    newest="$(ls -1 "$OUT/$tag" 2>/dev/null | sort | tail -n1)"
    for d in $(ls -1 "$OUT/$tag" 2>/dev/null | sort); do
        [ "$d" = "$newest" ] && continue
        [ "$d" \< "$cutoff" ] && { rm -rf "$OUT/$tag/$d"; log "rotation: removed $tag/$d (older than $2 days)"; }
    done
}
keep_newest_sets() { # keep_newest_sets <tag> <n>: a "set" = one pg dump; remove older sets (and empty day folders)
    tag="$1"; n="$2"; [ -d "$OUT/$tag" ] || return 0
    find "$OUT/$tag" -type f -name 'pg-*' ! -name '*.part' 2>/dev/null | sort -r | tail -n +$((n+1)) | while read -r f; do
        d="$(dirname "$f")"; ts="$(basename "$f" | sed 's/^pg-\([0-9]*\)\..*/\1/')"
        rm -f "$d"/pg-"$ts".* "$d"/redis-"$ts".* "$d"/config-"$ts".* "$d"/grafana-"$ts".* "$d"/pitr-base-"$ts".*; log "rotation: removed $tag set $(basename "$d")/$ts (keeping the newest $n)"
    done
    for d in "$OUT/$tag"/*/; do [ -d "$d" ] && ! ls "$d" | grep -q -E '^(pg|redis)-' && rm -rf "$d"; done 2>/dev/null || true
}
rotate_legacy() { # files of earlier versions lying directly in auto/: age rule only
    cutoff_s=$(( $(date +%s) - RETENTION_DAYS * 86400 ))
    for f in "$OUT"/pg-* "$OUT"/redis-*; do
        [ -f "$f" ] || continue; m="$(stat -c %Y "$f")"; [ "$m" -lt "$cutoff_s" ] && rm -f "$f" && log "rotation: removed legacy $(basename "$f")"
    done
}
total_mb() { du -sk "$OUT" 2>/dev/null | awk '{printf "%d", $1/1024}'; }
enforce_size() {
    limit_mb=$((MAX_GB * 1024)); used="$(total_mb)"; [ "$used" -gt "$limit_mb" ] || return 0
    log "size limit: ${used} MB used, limit ${limit_mb} MB - removing the oldest backups"
    # oldest first: legacy files, recent sets, manual, daily, pre-update; the newest set of each tag survives
    for f in $(ls -1tr "$OUT"/pg-* "$OUT"/redis-* 2>/dev/null); do
        [ "$(total_mb)" -le "$limit_mb" ] && return 0; rm -f "$f"; log "size limit: removed legacy $(basename "$f")"
    done
    for tag in recent manual daily pre-update; do
        while [ "$(total_mb)" -gt "$limit_mb" ]; do
            old="$(find "$OUT/$tag" -type f -name 'pg-*' ! -name '*.part' 2>/dev/null | sort | head -n1)"
            cnt="$(find "$OUT/$tag" -type f -name 'pg-*' ! -name '*.part' 2>/dev/null | wc -l)"
            [ -n "$old" ] && [ "$cnt" -gt 1 ] || break
            d="$(dirname "$old")"; ts="$(basename "$old" | sed 's/^pg-\([0-9]*\)\..*/\1/')"
            rm -f "$d"/pg-"$ts".* "$d"/redis-"$ts".* "$d"/config-"$ts".* "$d"/grafana-"$ts".* "$d"/pitr-base-"$ts".*; log "size limit: removed $tag set $(basename "$d")/$ts"
        done
    done
    [ "$(total_mb)" -le "$limit_mb" ] || log "WARNING: still above the limit ($(total_mb) MB) - only the newest set of each tag is left; raise BACKUP_MAX_TOTAL_GB or free the disk"
}
rotate() {
    keep_newest_sets recent "$RECENT_KEEP"
    keep_newest_sets pre-update "$PRE_KEEP"
    rm_old_days daily "$RETENTION_DAYS"; rm_old_days manual "$RETENTION_DAYS"
    rotate_legacy; enforce_size
    if pitr_active; then pitr_prune "$OUT" || true; fi      # WAL older than the oldest base backup that is still kept is of no use
}

# ---- off-box copy ---------------------------------------------------------------------------------------------------------
# BACKUP_MIRROR_DIR (docker/.env) is bind-mounted at /mirror - point it at a second disk, NFS share or USB drive so a dead server disk
# does not take the backups with it. Only complete files are copied (never *.part); the same folder layout and rotation apply.
mirror() {
    [ -d /mirror ] && [ "${BACKUP_MIRROR:-0}" = 1 ] || return 0
    mkdir -p /mirror/auto 2>/dev/null || { log "MIRROR NOT WRITABLE (/mirror)"; return 1; }
    for f in $(find "$OUT/recent" "$OUT/daily" "$OUT/manual" "$OUT/pre-update" -type f \( -name 'pg-*' -o -name 'redis-*' -o -name 'config-*' -o -name 'grafana-*' -o -name 'pitr-base-*' -o -name MANIFEST -o -name MANIFEST.hmac \) ! -name '*.part' 2>/dev/null | sort -r | head -n 80); do
        rel="${f#$OUT/}"; [ -f "/mirror/auto/$rel" ] && [ "$(basename "$f")" != MANIFEST ] && [ "$(basename "$f")" != MANIFEST.hmac ] && continue
        mkdir -p "/mirror/auto/$(dirname "$rel")"
        if cp "$f" "/mirror/auto/$rel.part" && mv "/mirror/auto/$rel.part" "/mirror/auto/$rel"; then :; else rm -f "/mirror/auto/$rel.part"; log "MIRROR COPY FAILED ($rel)"; return 1; fi
    done
    # sealed (encrypted) WAL segments: the only WAL that may leave the server
    if [ -d "$OUT/wal/enc" ]; then
        mkdir -p /mirror/auto/wal/enc
        for f in "$OUT"/wal/enc/*.enc; do [ -f "$f" ] || continue; b="$(basename "$f")"; [ -f "/mirror/auto/wal/enc/$b" ] && continue
            if cp "$f" "/mirror/auto/wal/enc/$b.part" && mv "/mirror/auto/wal/enc/$b.part" "/mirror/auto/wal/enc/$b"; then :; else rm -f "/mirror/auto/wal/enc/$b.part"; log "MIRROR COPY FAILED (wal/$b)"; return 1; fi
        done
        for f in /mirror/auto/wal/enc/*.enc; do [ -f "$f" ] && [ ! -f "$OUT/wal/enc/$(basename "$f")" ] && rm -f "$f"; done
    fi
    # the mirror follows the same retention (by day folder)
    cutoff="$(older_than "$RETENTION_DAYS")"
    for tag in recent daily manual pre-update; do for d in $(ls -1 "/mirror/auto/$tag" 2>/dev/null); do [ "$d" \< "$cutoff" ] && rm -rf "/mirror/auto/$tag/$d"; done; done
    log "mirror ok"
}

# move files that older versions left directly in auto/ out of the way of the new layout: they stay, rotate by age
case "${1:-}" in      # used by ./manage.sh pitr-* (point-in-time recovery, see pitr.sh)
    pitr-status) pitr_status; exit $? ;;
    pitr-on)  mkdir -p "$(pitr_wal)/live" "$(pitr_wal)/enc"; [ -f "$(pitr_wal)/.chain" ] || date +%s > "$(pitr_wal)/.chain"
              pitr_ensure_slot; touch "$(pitr_wal)/.pitr"; echo "pitr: switched on (the receiver starts within ~20 s)"; exit 0 ;;
    pitr-off) rm -f "$(pitr_wal)/.pitr"; pkill pg_receivewal 2>/dev/null || true; sleep 2
              _psql "select pg_drop_replication_slot('$PITR_SLOT') where exists (select 1 from pg_replication_slots where slot_name='$PITR_SLOT' and not active)" >/dev/null 2>&1 || true
              echo "pitr: switched off (existing WAL and base backups are kept; the slot was dropped so the database stops holding WAL for it)"; exit 0 ;;
    pitr-new-chain) pkill pg_receivewal 2>/dev/null || true; pitr_new_chain; pitr_ensure_slot; echo "pitr: new chain started"; exit 0 ;;
esac
if [ "${1:-}" = verify ]; then verify_dir "${2:?usage: backup.sh verify <backup folder>}"; exit $?; fi
if [ "${1:-}" = once ]; then settings; one "${2:-manual}"; exit $?; fi
settings
log "daemon: every ${INTERVAL_H}h; keep ${RECENT_KEEP} recent sets, daily/manual ${RETENTION_DAYS} days, size limit ${MAX_GB} GB (System Configuration)"
sleep 120   # let the data layer settle after a stack start
if command -v pitr_receiver_loop >/dev/null 2>&1; then          # both loops idle until ./manage.sh pitr-enable creates the flag file
    pitr_receiver_loop & pitr_seal_loop &
fi
while true; do one recent || true; settings; sleep $((INTERVAL_H*3600)); done
