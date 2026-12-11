#!/usr/bin/env bash
# drctl.sh -- disaster-recovery and crash-forensics control. Normally you run these through manage.sh (same names):
#
#   CRASH FORENSICS (survives container re-creation and Docker's own log rotation)
#     crash-sweep            look at every container now; for each NEW crash / OOM kill / restart write a record under logs/crash/
#     crashes [N]            list the newest N crash records (default 15)
#     crash-show <n|dir>     print one record (1 = newest): exit code, OOM flag, restarts, the last log lines
#     logs-archive           copy the last 25 h of every container's log into logs/archive/<date>/ (14 days kept)
#     diag                   ONE file for support: status, versions, last logs, disk/memory, kernel OOM lines, crash list, DR status
#   DISASTER RECOVERY
#     dr-status              one screen: backups, off-site copy, restore drill, point-in-time recovery, what your recovery point is
#     dr-drill               prove the newest backup is restorable (hashes + decrypt + real restore into a scratch DB) and record the result
#     offsite-push           copy backups/auto to OFFSITE_DEST (docker/.env) and compare checksums on the far side
#     offsite-status         when did the last push happen, did it verify
#     pitr-enable            switch on continuous WAL streaming + base backups (recovery point: seconds instead of hours)
#     pitr-disable           switch it off (keeps what exists)
#     pitr-status            health of the WAL stream
#     pitr-restore <"YYYY-MM-DD HH:MM:SS[+TZ]"|latest>   rebuild PostgreSQL as it was at that moment, into a NEW volume (old one kept)
#     pitr-rollback          go back to the database volume that was in use before the last pitr-restore
#     replica-enable         start a hot standby: a read-only copy that follows every commit within seconds (compose profile "replica")
#     replica-status         is it streaming, how far behind (exit 0 only when streaming)
#     replica-promote [--yes]  primary lost? make the standby the database the application uses (old volume kept)
#     replica-disable        stop the standby and release its slot (its volume is kept)
#     schedule-install       install the cron entries that run all of the above on a timetable (needs root)
#     schedule-show
#
# Settings (docker/.env, all optional):  OFFSITE_DEST=user@host:/path  or  /mnt/nas/path     OFFSITE_SSH_OPTS="-i /root/.ssh/id_ed25519"
#                                        PITR_MAX_WAL_GB=20   LOG_ARCHIVE_DAYS=14   CRASH_KEEP_DAYS=60
set -Eeuo pipefail
DK="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEPLOY_DIR="${MS_DEPLOY_DIR:-$(dirname "$DK")}"
LOGS="${MS_LOG_DIR:-$DEPLOY_DIR/logs}"
DOCKER="${DOCKER:-docker}"
AUTO="$DEPLOY_DIR/backups/auto"
BKC="${MS_BACKUP_CONTAINER:-marketsim-backup}"; PGC="${MS_PG_CONTAINER:-marketsim-postgres}"
PGUSER_="${MS_PGUSER:-postgres}"; PGDB_="${MS_PGDB:-trading_db}"
PROJECT="${MS_PROJECT:-marketsim}"

die()  { printf '!! %s\n' "$*" >&2; exit 1; }
say()  { printf '==> %s\n' "$*"; }
note() { printf '    %s\n' "$*"; }
kv_get() { [ -f "$1" ] && grep -E "^$2=" "$1" | tail -n1 | cut -d= -f2- | sed -e 's/^"//' -e 's/"$//' || true; }
kv_set() { [[ "$3" =~ ^[A-Za-z0-9._:/@-]+$ ]] || die "odd value for $2: $3"; if grep -qE "^$2=" "$1" 2>/dev/null; then sed -i "s|^$2=.*|$2=$3|" "$1"; else { [ -s "$1" ] && [ -n "$(tail -c1 "$1")" ] && echo; echo "$2=$3"; } >> "$1"; fi; }
dc()   { ( cd "$DK" && "$DOCKER" compose -f docker-compose.yml "$@" ); }
env_get() { kv_get "$DK/.env" "$1"; }
containers() { "$DOCKER" ps -a --filter "label=com.docker.compose.project=$PROJECT" --format '{{.Names}}' 2>/dev/null | sort; }
utc() { date -u +%Y%m%dT%H%M%SZ; }
ago() { local s=$(( $(date +%s) - $1 )); if [ "$s" -lt 120 ]; then echo "${s}s"; elif [ "$s" -lt 7200 ]; then echo "$((s/60)) min"; elif [ "$s" -lt 172800 ]; then echo "$((s/3600)) h"; else echo "$((s/86400)) days"; fi; }
mark() { case "$1" in ok) printf '  ✓ ';; warn) printf '  ! ';; *) printf '  ✕ ';; esac; }   # never colour alone

# the passphrase for decrypting backups (file on the server, or BACKUP_PASSPHRASE for a new machine)
PASSFILE=""; cleanup() { [ -n "$PASSFILE" ] && [ "$PASSFILE" != "$DK/secrets/backup_passphrase" ] && rm -f "$PASSFILE"; true; }; trap cleanup EXIT
need_pass() {
    PASSFILE="$DK/secrets/backup_passphrase"
    if [ ! -s "$PASSFILE" ]; then [ -n "${BACKUP_PASSPHRASE:-}" ] || die "no passphrase: docker/secrets/backup_passphrase is missing (on a new server: export BACKUP_PASSPHRASE='...' first)"; PASSFILE="$(umask 077; mktemp)"; printf %s "$BACKUP_PASSPHRASE" > "$PASSFILE"; fi
}
need_auto_readable() { [ -r "$AUTO" ] && [ -x "$AUTO" ] || die "$AUTO is private to the backup container's user: run this with sudo"; }

# ============================================================== crash forensics
crash_state="$LOGS/crash/.state"
cmd_crash_sweep() {
    mkdir -p "$LOGS/crash"; touch "$crash_state"; chmod 700 "$LOGS" "$LOGS/crash" 2>/dev/null || true
    local n=0 name line restarts status exitc oom started finished prevr prevf why d
    for name in $(containers); do
        line="$("$DOCKER" inspect --format '{{.RestartCount}}|{{.State.Status}}|{{.State.ExitCode}}|{{.State.OOMKilled}}|{{.State.StartedAt}}|{{.State.FinishedAt}}' "$name" 2>/dev/null)" || continue
        IFS='|' read -r restarts status exitc oom started finished <<< "$line"
        prevr="$(awk -v n="$name" '$1==n{print $2}' "$crash_state" | tail -n1)"; prevf="$(awk -v n="$name" '$1==n{print $3}' "$crash_state" | tail -n1)"
        [ -n "$prevr" ] || prevr="$restarts"            # first time we see it: do not report history
        why=""
        [ "$oom" = true ] && [ "$finished" != "$prevf" ] && why="OOM-killed (out of memory)"
        [ -z "$why" ] && [ "$restarts" -gt "$prevr" ] && why="restarted $((restarts - prevr)) time(s) (exit code $exitc)"
        [ -z "$why" ] && { [ "$status" = exited ] || [ "$status" = dead ]; } && [ "$exitc" != 0 ] && [ "$finished" != "$prevf" ] && why="exited with code $exitc"
        if [ -n "$why" ]; then
            d="$LOGS/crash/$(utc)_$name"; mkdir -p "$d"; chmod 700 "$d"
            {
                echo "container:   $name"; echo "recorded:    $(date -Is)"; echo "why:         $why"
                echo "status:      $status   exit code: $exitc   OOM-killed: $oom   restarts: $restarts"
                echo "started at:  $started"; echo "finished at: $finished"
                echo "image:       $("$DOCKER" inspect --format '{{.Config.Image}}' "$name" 2>/dev/null)"
                echo "restart policy / memory limit: $("$DOCKER" inspect --format '{{json .HostConfig.RestartPolicy}} {{.HostConfig.Memory}}' "$name" 2>/dev/null)"
            } > "$d/meta.txt"
            "$DOCKER" logs --tail 4000 --timestamps "$name" > "$d/logs.txt" 2>&1 || true
            {
                echo "--- date/uptime"; date -Is; uptime
                echo "--- memory"; free -m 2>/dev/null || true
                echo "--- disk"; df -h 2>/dev/null | head -n 20
                echo "--- kernel lines about OOM / killed processes / segfaults (needs root to read)"; { dmesg 2>/dev/null || journalctl -k --no-pager -n 400 2>/dev/null; } | grep -i -E 'out of memory|oom|killed process|segfault' | tail -n 20 || true
            } > "$d/host.txt" 2>&1 || true
            note "crash recorded: $name -- $why  ($d)"; n=$((n+1))
        fi
        { grep -v -F "$name " "$crash_state" 2>/dev/null || true; echo "$name $restarts $finished"; } > "$crash_state.new"; mv "$crash_state.new" "$crash_state"
    done
    find "$LOGS/crash" -mindepth 1 -maxdepth 1 -type d -mtime +"${CRASH_KEEP_DAYS:-$(env_get CRASH_KEEP_DAYS)}" -exec rm -rf {} + 2>/dev/null || true
    [ "$n" -eq 0 ] && [ -t 1 ] && note "no new crashes"; true
}
crash_dirs() { ls -1dt "$LOGS"/crash/*/ 2>/dev/null | sed 's#/$##' || true; }
cmd_crashes() {
    local lim="${1:-15}" i=0 d
    [ -d "$LOGS/crash" ] || { echo "no crash records yet (they are written by './manage.sh crash-sweep', which the schedule runs every minute: ./manage.sh schedule-install)"; return 0; }
    for d in $(crash_dirs | head -n "$lim"); do i=$((i+1)); printf '%2d  %s  %-26s %s\n' "$i" "$(basename "$d" | cut -c1-16)" "$(sed -n 's/^container: *//p' "$d/meta.txt")" "$(sed -n 's/^why: *//p' "$d/meta.txt")"; done
    [ "$i" -gt 0 ] || echo "no crash records (good)"
}
cmd_crash_show() {
    local a="${1:-1}" d
    if [ -d "$a" ]; then d="$a"; else d="$(crash_dirs | sed -n "${a}p")"; fi
    [ -n "$d" ] && [ -d "$d" ] || die "no such crash record (list them: ./manage.sh crashes)"
    cat "$d/meta.txt"; echo; echo "----- last 60 log lines before the end (full file: $d/logs.txt)"; tail -n 60 "$d/logs.txt"
}
cmd_logs_archive() {
    local day dir name keep="${LOG_ARCHIVE_DAYS:-$(env_get LOG_ARCHIVE_DAYS)}"; keep="${keep:-14}"
    day="$(date +%Y-%m-%d)"; dir="$LOGS/archive/$day"; mkdir -p "$dir"; chmod 700 "$LOGS" "$LOGS/archive" "$dir" 2>/dev/null || true
    for name in $(containers); do
        "$DOCKER" logs --since 25h --timestamps "$name" 2>&1 | gzip > "$dir/$name.log.gz.part" && mv "$dir/$name.log.gz.part" "$dir/$name.log.gz" || rm -f "$dir/$name.log.gz.part"
    done
    find "$LOGS/archive" -mindepth 1 -maxdepth 1 -type d -mtime +"$keep" -exec rm -rf {} + 2>/dev/null || true
    say "logs archived in $dir ($(du -sh "$dir" | cut -f1)); $keep days are kept"
}
cmd_diag() {
    local out="$LOGS/diag-$(utc).tgz" w name; w="$(umask 077; mktemp -d)"; mkdir -p "$LOGS"
    {
        echo "# diagnostics bundle $(date -Is)"; echo "# host: $(hostname)  kernel: $(uname -r)"
        echo "## docker version"; "$DOCKER" version --format 'client {{.Client.Version}} server {{.Server.Version}}' 2>&1 || true
        echo "## containers"; "$DOCKER" ps -a --format 'table {{.Names}}\t{{.Status}}\t{{.Image}}' 2>&1 || true
        echo "## app version"; env_get APP_VERSION
        echo "## uptime / memory / disk"; uptime; free -m 2>/dev/null || true; df -h 2>/dev/null | head -n 25
        echo "## kernel OOM / segfault lines"; { dmesg 2>/dev/null || true; } | grep -i -E 'out of memory|oom|killed process|segfault' | tail -n 30 || true
        echo "## docker/.env (names only, values hidden)"; sed -E 's/=.*/=<hidden>/' "$DK/.env" 2>/dev/null | grep -v '^#' | grep . || true
        echo "## crash records"; cmd_crashes 30 || true
        echo "## DR status"; cmd_dr_status 2>&1 || true
    } > "$w/summary.txt" 2>&1
    mkdir -p "$w/logs" "$w/state"
    for name in $(containers); do
        "$DOCKER" logs --tail 600 --timestamps "$name" > "$w/logs/$name.log" 2>&1 || true
        "$DOCKER" inspect --format '{{.State.Status}} exit={{.State.ExitCode}} oom={{.State.OOMKilled}} restarts={{.RestartCount}} started={{.State.StartedAt}} finished={{.State.FinishedAt}} health={{if .State.Health}}{{.State.Health.Status}}{{end}}' "$name" > "$w/state/$name.txt" 2>&1 || true
    done
    [ -d "$LOGS/crash" ] && for d in $(crash_dirs | head -n 5); do mkdir -p "$w/crash/$(basename "$d")"; cp "$d/meta.txt" "$d/host.txt" "$w/crash/$(basename "$d")/" 2>/dev/null; tail -n 800 "$d/logs.txt" > "$w/crash/$(basename "$d")/logs-tail.txt" 2>/dev/null || true; done
    ( umask 077; tar -C "$w" -czf "$out" . ); rm -rf "$w"
    say "wrote $out ($(du -h "$out" | cut -f1)) -- send this one file when asking for help (no passwords or keys are inside; environment values are hidden)"
}

# ============================================================== disaster recovery: status, drill, off-site
bk() { if [ -r "$AUTO" ] && [ -x "$AUTO" ]; then "$@"; else "$DOCKER" exec "$BKC" "$@"; fi; }
auto_dir() { if [ -r "$AUTO" ] && [ -x "$AUTO" ]; then echo "$AUTO"; else echo /backups/auto; fi; }
newest_set() { bk find "$(auto_dir)" -type f -name MANIFEST -printf '%T@ %h\n' 2>/dev/null | sort -nr | head -n1 | cut -d' ' -f2-; }
cmd_dr_status() {
    local a t ok tag set age interval warn=0 d
    a="$(auto_dir)"; interval="$(env_get BACKUP_INTERVAL_HOURS)"; interval="${interval:-6}"
    echo "DISASTER-RECOVERY STATUS  ($(date -Is))"
    # 1 scheduled backups
    if read -r t ok tag < <(bk cat "$a/.last" 2>/dev/null); then
        age=$(( $(date +%s) - t ))
        if [ "$ok" = 1 ] && [ "$age" -lt $(( (interval * 2 + 1) * 3600 )) ]; then mark ok; echo "last scheduled backup: $(ago "$t") ago (tag $tag)"
        else mark bad; echo "last scheduled backup: $(ago "$t") ago, result $([ "$ok" = 1 ] && echo ok || echo FAILED) -- check ./manage.sh logs backup"; warn=1; fi
    else mark bad; echo "no scheduled backup has completed yet (the first runs ~2 min after the stack starts)"; warn=1; fi
    set="$(newest_set)"; [ -n "$set" ] && { mark ok; echo "newest backup set: ${set#"$a"/}   ($(bk ls "$set" 2>/dev/null | grep -c -E '^(pg|redis|config|grafana)-') files; Postgres, Redis, configuration+secrets, Grafana)"; }
    # 2 off-box copies
    if [ "$(env_get BACKUP_MIRROR)" = 1 ]; then mark ok; echo "second-disk mirror: on ($(env_get BACKUP_MIRROR_DIR))"; else mark warn; echo "second-disk mirror: off (BACKUP_MIRROR=1 in docker/.env copies every set to another disk / NFS)"; fi
    if [ -f "$LOGS/.offsite" ]; then read -r t ok d < "$LOGS/.offsite"; age=$(( $(date +%s) - t ))
        if [ "$ok" = 1 ] && [ "$age" -lt 129600 ]; then mark ok; echo "off-site copy: $(ago "$t") ago, checksums matched ($d)"; else mark bad; echo "off-site copy: last push $(ago "$t") ago, result $([ "$ok" = 1 ] && echo ok || echo FAILED) ($d)"; warn=1; fi
    elif [ -n "$(env_get OFFSITE_DEST)" ]; then mark warn; echo "off-site copy: configured ($(env_get OFFSITE_DEST)) but never pushed: ./manage.sh offsite-push"; warn=1
    else mark bad; echo "off-site copy: NOT CONFIGURED -- a backup that lives only on this server dies with this server (OFFSITE_DEST in docker/.env, then ./manage.sh offsite-push)"; warn=1; fi
    # 3 restore drill
    if [ -f "$LOGS/.drill" ]; then read -r t ok d < "$LOGS/.drill"; age=$(( $(date +%s) - t ))
        if [ "$ok" = 1 ] && [ "$age" -lt $((35*86400)) ]; then mark ok; echo "restore drill: passed $(ago "$t") ago ($d)"; else mark bad; echo "restore drill: last run $(ago "$t") ago, result $([ "$ok" = 1 ] && echo passed || echo FAILED) ($d)"; warn=1; fi
    else mark warn; echo "restore drill: never run -- an untested backup is a hope, not a backup: ./manage.sh dr-drill"; warn=1; fi
    # 4 point-in-time recovery
    local ps rc=0; ps="$("$DOCKER" exec "$BKC" /usr/local/bin/backup.sh pitr-status 2>/dev/null)" || rc=$?
    if [ -z "$ps" ]; then mark warn; echo "point-in-time recovery: status unavailable (is the stack running?)"
    elif grep -q 'PITR: off' <<< "$ps"; then mark warn; echo "$ps"
    elif [ "$rc" = 0 ]; then mark ok; echo "$ps"
    else mark bad; echo "$ps"; warn=1; fi
    # 4b hot standby (only reported when it was set up)
    if "$DOCKER" inspect "${MS_REPLICA_CONTAINER:-marketsim-postgres-replica}" >/dev/null 2>&1; then
        local rl rs rlag rsec; rl="$(replica_line)"; IFS='|' read -r rs rlag rsec <<<"${rl:-||}"
        if [ "$rs" = streaming ]; then mark ok; echo "hot standby: streaming, ${rlag} behind (replay lag ${rsec}s)"
        else mark bad; echo "hot standby: NOT streaming (${rs:-no slot}) -- ./manage.sh replica-status"; warn=1; fi
    else mark warn; echo "hot standby: off (./manage.sh replica-enable keeps a live copy; failover = replica-promote, minutes instead of a restore)"; fi
    # 5 recovery point
    if [ "$rc" = 0 ] && grep -q 'PITR: on' <<< "$ps" 2>/dev/null; then echo "  => recovery point: seconds (continuous WAL), recovery time: base backup unpack + WAL replay (minutes)"
    else echo "  => recovery point: up to ${interval} h of changes (last backup); recovery time: minutes. ./manage.sh pitr-enable brings the point down to seconds"; fi
    echo "  Keep a copy of BACKUP_PASSPHRASE (docker/.env) in a password manager / safe that is NOT this server: without it no backup can be opened."
    echo "  Free space where backups live: $(df -h "$DEPLOY_DIR" 2>/dev/null | awk 'NR==2{print $4" free ("$5" used)"}')"
    return $warn
}
cmd_dr_drill() {
    mkdir -p "$LOGS"; local t0 set d ok=1 pg rd cf out="$LOGS/dr-drill.log" tmp; t0="$(date +%s)"
    say "restore drill: proving that the newest backup can really be restored" | tee -a "$out"
    set="$(newest_set)"; [ -n "$set" ] || { echo "$t0 0 no-backup-found" > "$LOGS/.drill"; die "no backup set found: ./manage.sh backup-now"; }
    d="${set#"$(auto_dir)"/}"; echo "set: $d" | tee -a "$out"
    need_pass
    tmp="$(umask 077; mktemp -d)"
    step() { local label="$1"; shift; if "$@" > "$tmp/step.log" 2>&1; then echo "  ✓ $label" | tee -a "$out"; else echo "  ✕ $label FAILED" | tee -a "$out"; tail -n 5 "$tmp/step.log" | sed 's/^/      /' | tee -a "$out"; ok=0; fi; }
    step "hashes, signature and decryption of every file (backup-verify)" "$DEPLOY_DIR/manage.sh" backup-verify "$DEPLOY_DIR/backups/auto/$d"
    pg="$(bk ls -1 "$set" | grep -E '^pg-.*\.enc$' | sort | tail -n1)"; rd="$(bk ls -1 "$set" | grep -E '^redis-.*\.enc$' | sort | tail -n1)"; cf="$(bk ls -1 "$set" | grep -E '^config-.*\.enc$' | sort | tail -n1)"
    [ -z "$pg" ] || step "PostgreSQL dump restores into a scratch database and the users table has rows (restore-test)" "$DEPLOY_DIR/manage.sh" restore-test "$DEPLOY_DIR/backups/auto/$d/$pg"
    if [ -n "$rd" ] && [ -r "$set/$rd" ]; then step "Redis snapshot header is REDIS" bash -c "openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass file:'$PASSFILE' -in '$set/$rd' | gunzip | head -c5 | grep -q REDIS"; fi
    if [ -n "$cf" ] && [ -r "$set/$cf" ]; then step "configuration archive holds the secrets (ENCRYPTION_KEY) and no backup passphrase" bash -c "openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass file:'$PASSFILE' -in '$set/$cf' | tar -tz > '$tmp/cfg.lst' && grep -q 'secrets/' '$tmp/cfg.lst' && ! grep -q 'secrets/backup_passphrase' '$tmp/cfg.lst'"; fi
    # point-in-time chain: every WAL segment from the newest base backup up to the newest sealed one must exist (no gap = restorable to any moment)
    if "$DOCKER" exec "$BKC" /usr/local/bin/backup.sh pitr-status >/dev/null 2>&1; then step "WAL chain is complete from the newest base backup (no missing segment)" wal_chain_check; fi
    rm -rf "$tmp"
    echo "$(date +%s) $ok $d" > "$LOGS/.drill"
    echo "drill finished in $(( $(date +%s) - t0 )) s: $([ "$ok" = 1 ] && echo PASSED || echo FAILED)" | tee -a "$out"
    [ "$ok" = 1 ]
}
# list the segments in wal/enc (decoded names), find the newest base's start, and make sure start..newest is gapless
wal_chain_check() {
    local a w info start segs names n prev tl cur
    a="$(auto_dir)"; w="$a/wal/enc"
    info="$(bk find "$a" -name 'pitr-base-*.info' -printf '%T@ %p\n' | sort -nr | head -n1 | cut -d' ' -f2-)"; [ -n "$info" ] || { echo "no base backup yet"; return 1; }
    start="$(bk sed -n 's/^START_SEGMENT=//p' "$info")"; tl="${start:0:8}"
    names="$(bk ls -1 "$w" | sed -n 's/^\([0-9A-F]\{24\}\)\.gz\.enc$/\1/p' | grep "^$tl" | sort)"
    [ -n "$names" ] || { echo "no sealed WAL segments"; return 1; }
    cur=$(( 16#${start:8:8} * 256 + 16#${start:16:8} ))
    while read -r n; do
        [ "$n" \< "$start" ] && continue
        local v=$(( 16#${n:8:8} * 256 + 16#${n:16:8} ))
        [ "$v" -eq "$cur" ] || { echo "gap: expected segment number $cur, found $v ($n)"; return 1; }
        cur=$((cur+1)); prev="$n"
    done <<< "$names"
    echo "segments ${start} .. ${prev:-none} are contiguous"
}
cmd_offsite_push() {
    local dest opts src t; dest="${OFFSITE_DEST:-$(env_get OFFSITE_DEST)}"; opts="${OFFSITE_SSH_OPTS:-$(env_get OFFSITE_SSH_OPTS)}"
    [ -n "$dest" ] || die "set OFFSITE_DEST in docker/.env first, e.g. OFFSITE_DEST=backup@10.0.0.9:/srv/marketsim   (or a mounted path such as /mnt/nas/marketsim)"
    need_auto_readable; mkdir -p "$LOGS"
    set_=$(newest_set); [ -n "$set_" ] || die "no backup set yet"
    say "pushing $AUTO -> $dest"
    local ok=1 host="" path="$dest"
    if [[ "$dest" == *:* && "$dest" != /* ]]; then host="${dest%%:*}"; path="${dest#*:}"; fi
    local excl=(--exclude 'wal/live' --exclude '*.part' --exclude '.last')
    if [ -z "$host" ]; then
        mkdir -p "$path/auto" || die "cannot create $path/auto"
        if command -v rsync >/dev/null; then rsync -a --partial "${excl[@]}" "$AUTO"/ "$path/auto"/ || ok=0
        else ( cd "$AUTO" && tar --exclude='./wal/live' --exclude='*.part' --exclude='./.last' -cf - . ) | tar --skip-old-files -xf - -C "$path/auto" || ok=0; fi
    else
        if command -v rsync >/dev/null; then rsync -a --partial "${excl[@]}" -e "ssh ${opts:-}" "$AUTO"/ "$host:$path/auto"/ || ok=0
        else ( cd "$AUTO" && tar --exclude='./wal/live' --exclude='*.part' --exclude='./.last' -cf - . ) | ssh ${opts:-} "$host" "mkdir -p '$path/auto' && tar --skip-old-files -xf - -C '$path/auto'" || ok=0; fi
    fi
    # compare what is on the far side with what is here: the newest MANIFEST's checksum, then a count of files
    if [ "$ok" = 1 ]; then
        local rel="${set_#"$AUTO"/}" here there
        here="$(sha256sum "$AUTO/$rel/MANIFEST" | cut -d' ' -f1)"
        if [ -z "$host" ]; then there="$(sha256sum "$path/auto/$rel/MANIFEST" 2>/dev/null | cut -d' ' -f1)"
        else there="$(ssh ${opts:-} "$host" "sha256sum '$path/auto/$rel/MANIFEST'" 2>/dev/null | cut -d' ' -f1)"; fi
        [ -n "$here" ] && [ "$here" = "$there" ] && say "far side matches (MANIFEST sha256 ${here:0:16}...)" || { ok=0; echo "!! far side does NOT match the newest set"; }
    fi
    t="$(date +%s)"; echo "$t $ok $dest" > "$LOGS/.offsite"
    [ "$ok" = 1 ] && say "off-site push OK" || die "off-site push FAILED"
}
cmd_offsite_status() { [ -f "$LOGS/.offsite" ] && { read -r t ok d < "$LOGS/.offsite"; echo "last push: $(date -d @"$t" -Is) ($(ago "$t") ago), $([ "$ok" = 1 ] && echo 'verified OK' || echo FAILED), destination $d"; } || echo "no off-site push recorded yet (destination: ${OFFSITE_DEST:-$(env_get OFFSITE_DEST)})"; }

# ============================================================== point-in-time recovery
cmd_pitr_enable() {
    "$DOCKER" exec "$BKC" sh -c 'command -v pg_receivewal >/dev/null && command -v pg_basebackup >/dev/null' || die "the backup container has no pg_receivewal / pg_basebackup: update to this release and rebuild/load its images first (./manage.sh up)"
    "$DOCKER" exec "$PGC" pg_isready -U "$PGUSER_" >/dev/null || die "PostgreSQL is not running"
    say "1/5 allowing the backup container to stream WAL (one pg_hba line; takes effect on reload, no restart)"
    "$DOCKER" exec "$PGC" sh -c 'grep -q "^host replication postgres all" "$PGDATA/pg_hba.conf" || echo "host replication postgres all scram-sha-256" >> "$PGDATA/pg_hba.conf"'
    "$DOCKER" exec "$PGC" psql -U "$PGUSER_" -d "$PGDB_" -Atqc "select pg_reload_conf()" >/dev/null
    say "2/5 capping the WAL PostgreSQL may hold for the receiver (a stuck receiver can never fill the database disk)"
    local cap="${PITR_MAX_WAL_GB:-$(env_get PITR_MAX_WAL_GB)}"; cap="${cap:-20}"
    "$DOCKER" exec "$PGC" psql -U "$PGUSER_" -d "$PGDB_" -Atqc "alter system set max_slot_wal_keep_size = '${cap}GB'" -c "select pg_reload_conf()" >/dev/null
    say "3/5 switching the receiver on"
    "$DOCKER" exec "$BKC" /usr/local/bin/backup.sh pitr-on
    say "4/5 taking the first base backup (a full physical copy; takes as long as the database is big)"
    sleep 25
    "$DOCKER" exec "$BKC" /usr/local/bin/backup.sh once manual || die "base backup failed: ./manage.sh logs backup"
    say "5/5 status"; "$DOCKER" exec "$BKC" /usr/local/bin/backup.sh pitr-status || true
    note "from now on every backup set also holds a base backup, and WAL streams continuously. Rehearse a restore on a spare machine before relying on it."
}
cmd_pitr_disable() { "$DOCKER" exec "$BKC" /usr/local/bin/backup.sh pitr-off; }
cmd_pitr_status() { "$DOCKER" exec "$BKC" /usr/local/bin/backup.sh pitr-status; }
cmd_pitr_restore() {
    local target="${1:-}"; [ -n "$target" ] || die "usage: pitr-restore \"2026-10-30 08:15:00+03:30\"   (or: latest)"
    need_auto_readable; need_pass
    # the library does the picking / staging / unpacking; it is the same code the end-to-end drill (tests/test_pitr_drill.sh) exercises
    export OUT="$AUTO" BACKUP_PASSPHRASE_FILE="$PASSFILE" PASS="$PASSFILE"
    # shellcheck disable=SC1091
    . "$DK/backup/pitr.sh"
    local info; info="$(pitr_pick_base "$AUTO" "$target")" || die "no base backup started before $target on the current WAL chain (./manage.sh dr-status)"
    say "base backup: $(basename "$info")  ($(sed -n 's/^START_TIME=//p' "$info"))"
    local stage; stage="$(umask 077; mktemp -d "${TMPDIR:-/tmp}/pitr-wal.XXXXXX")"
    say "decrypting the WAL archive"; pitr_stage_wal "$AUTO" "$stage" || die "could not stage the WAL"
    echo "This builds a NEW PostgreSQL volume from that base backup + WAL up to: $target"
    echo "The current database volume is NOT touched. The application is stopped while PostgreSQL is switched. Users, configs and every other row"
    echo "created AFTER $target will not be in the restored database (they stay in the old volume: pitr-rollback)."
    read -r -p "Type PITR-RESTORE to continue: " a; [ "$a" = PITR-RESTORE ] || { rm -rf "$stage"; die "aborted"; }
    local ts newvol oldvol image uid; ts="$(date +%Y%m%d%H%M%S)"; newvol="marketsim_postgres-pitr-$ts"
    oldvol="$(env_get POSTGRES_VOLUME)"; oldvol="${oldvol:-marketsim_postgres-data}"
    image="$("$DOCKER" inspect --format '{{.Config.Image}}' "$PGC")"; uid="$("$DOCKER" run --rm --entrypoint id "$image" -u postgres)"
    "$DOCKER" volume create "$newvol" >/dev/null
    say "unpacking the base backup into $newvol"
    openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass "file:$PASSFILE" -in "${info%.info}.tar.gz.enc" \
        | "$DOCKER" run --rm -i --user 0 --entrypoint sh -v "$newvol":/var/lib/postgresql/data "$image" -c 'tar -xz -C /var/lib/postgresql/data' || die "unpack failed (volume $newvol left for inspection)"
    tar -C "$stage" -cf - . | "$DOCKER" run --rm -i --user 0 --entrypoint sh -v "$newvol":/var/lib/postgresql/data "$image" -c 'mkdir -p /var/lib/postgresql/data/_walstage && tar -x -C /var/lib/postgresql/data/_walstage'
    local conf="restore_command = 'cp /var/lib/postgresql/data/_walstage/%f \"%p\"'
recovery_target_timeline = 'latest'
recovery_target_action = 'promote'"
    [ "$target" = latest ] || conf="$conf
recovery_target_time = '$target'"
    "$DOCKER" run --rm -i --user 0 --entrypoint sh -v "$newvol":/var/lib/postgresql/data -e CONF="$conf" "$image" -c "printf '%s\n' \"\$CONF\" >> /var/lib/postgresql/data/postgresql.auto.conf; rm -f /var/lib/postgresql/data/postmaster.pid /var/lib/postgresql/data/standby.signal; touch /var/lib/postgresql/data/recovery.signal; chown -R $uid /var/lib/postgresql/data; chmod 700 /var/lib/postgresql/data"
    rm -rf "$stage"
    say "switching PostgreSQL to the new volume (previous: $oldvol)"
    echo "$oldvol" > "$DK/.pitr-previous-volume"
    # shellcheck disable=SC2046
    dc stop $(dc config --services | grep -E '^backend|^backup$|^hubd|^respd' | tr '\n' ' ') >/dev/null 2>&1 || true
    dc stop postgres >/dev/null 2>&1 || true
    kv_set "$DK/.env" POSTGRES_VOLUME "$newvol"
    dc up -d --no-build --pull never postgres >/dev/null
    say "waiting for recovery to finish (replaying WAL up to the target)"
    local i ok=0
    for i in $(seq 900); do
        if [ "$("$DOCKER" exec "$PGC" psql -U "$PGUSER_" -d postgres -Atqc 'select pg_is_in_recovery()' 2>/dev/null)" = f ]; then ok=1; break; fi
        [ "$("$DOCKER" inspect --format '{{.State.Running}}' "$PGC" 2>/dev/null)" = true ] || break
        sleep 2
    done
    if [ "$ok" != 1 ]; then echo "!! recovery did not finish; going back to $oldvol"; "$DOCKER" logs --tail 30 "$PGC" 2>&1 | sed 's/^/    /'; cmd_pitr_rollback_inner; die "restore failed -- the old database is back in service; the new volume $newvol is kept for inspection"; fi
    "$DOCKER" exec "$PGC" sh -c 'rm -rf "$PGDATA/_walstage"' || true
    local n; n="$("$DOCKER" exec "$PGC" psql -U "$PGUSER_" -d "$PGDB_" -Atqc 'select count(*) from users' | tr -d '[:space:]')"
    say "recovered: $n user rows in the restored database"
    say "starting the rest of the stack on the new timeline"
    dc up -d --no-build --pull never >/dev/null
    "$DOCKER" exec "$BKC" /usr/local/bin/backup.sh pitr-new-chain || true     # the database is now on a new timeline: a new WAL chain and a fresh base backup
    sleep 25; "$DOCKER" exec "$BKC" /usr/local/bin/backup.sh once manual || note "the first base backup of the new chain failed: run ./manage.sh backup-now"
    say "done. Old database volume kept: $oldvol (remove it once you are sure:  docker volume rm $oldvol).  Go back: ./manage.sh pitr-rollback"
    note "Redis was not rewound (it holds live order counters/history); only PostgreSQL was restored to $target."
}
cmd_pitr_rollback_inner() {
    local prev; prev="$(cat "$DK/.pitr-previous-volume" 2>/dev/null)" || die "no previous volume recorded"
    dc stop postgres >/dev/null 2>&1 || true
    kv_set "$DK/.env" POSTGRES_VOLUME "$prev"
    dc up -d --no-build --pull never >/dev/null
}
cmd_pitr_rollback() {
    local prev; prev="$(cat "$DK/.pitr-previous-volume" 2>/dev/null)" || die "no pitr-restore has been done here (nothing recorded in docker/.pitr-previous-volume)"
    "$DOCKER" volume inspect "$prev" >/dev/null 2>&1 || die "the previous volume $prev no longer exists"
    echo "This switches PostgreSQL back to volume $prev (the database as it was BEFORE the point-in-time restore)."
    read -r -p "Type ROLLBACK to continue: " a; [ "$a" = ROLLBACK ] || die "aborted"
    cmd_pitr_rollback_inner
    "$DOCKER" exec "$BKC" /usr/local/bin/backup.sh pitr-new-chain || true
    say "rolled back to $prev"
}

# ============================================================== hot standby (streaming replica)
RPC="${MS_REPLICA_CONTAINER:-marketsim-postgres-replica}"; RSLOT="marketsim_standby"
# COMPOSE_PROFILES is a comma list; kv_set refuses commas, so these two edit it on their own (names are [a-z0-9_-] only)
profile_on()  { local cur; cur="$(env_get COMPOSE_PROFILES)"; case ",$cur," in *",$1,"*) return 0 ;; esac
                cur="${cur:+$cur,}$1"; if grep -qE '^COMPOSE_PROFILES=' "$DK/.env" 2>/dev/null; then sed -i "s|^COMPOSE_PROFILES=.*|COMPOSE_PROFILES=$cur|" "$DK/.env"; else echo "COMPOSE_PROFILES=$cur" >> "$DK/.env"; fi; }
profile_off() { local cur; cur="$(env_get COMPOSE_PROFILES)"; cur="$(printf '%s' ",$cur," | sed "s/,$1,/,/g; s/^,//; s/,$//")"
                grep -qE '^COMPOSE_PROFILES=' "$DK/.env" 2>/dev/null && sed -i "s|^COMPOSE_PROFILES=.*|COMPOSE_PROFILES=$cur|" "$DK/.env" || true; }
pq()  { "$DOCKER" exec "$PGC" psql -U "$PGUSER_" -d "$PGDB_" -AtqX -F'|' -c "$1"; }
rq()  { "$DOCKER" exec "$RPC" psql -U "$PGUSER_" -d "$PGDB_" -AtqX -F'|' -c "$1"; }
replica_line() {  # one line from the primary's point of view; empty when nothing streams
    pq "select coalesce(r.state,'-'), pg_size_pretty(pg_wal_lsn_diff(pg_current_wal_lsn(), coalesce(r.replay_lsn, s.restart_lsn))), coalesce(extract(epoch from r.replay_lag)::int::text,'0')
        from pg_replication_slots s left join pg_stat_replication r on r.pid = s.active_pid where s.slot_name = '$RSLOT'" 2>/dev/null || true
}
cmd_replica_enable() {
    "$DOCKER" exec "$PGC" pg_isready -U "$PGUSER_" >/dev/null || die "PostgreSQL is not running"
    say "1/4 allowing replication connections from the data network (one pg_hba line; reload, no restart)"
    "$DOCKER" exec "$PGC" sh -c 'grep -q "^host replication postgres all" "$PGDATA/pg_hba.conf" || echo "host replication postgres all scram-sha-256" >> "$PGDATA/pg_hba.conf"'
    local cap="${REPLICA_MAX_WAL_GB:-$(env_get REPLICA_MAX_WAL_GB)}"; cap="${cap:-${PITR_MAX_WAL_GB:-$(env_get PITR_MAX_WAL_GB)}}"; cap="${cap:-20}"
    [[ "$cap" =~ ^[0-9]+$ ]] || die "REPLICA_MAX_WAL_GB must be a whole number of GB"
    say "2/4 replication slot $RSLOT (WAL kept for the standby is capped at ${cap} GB: a dead standby can never fill the database disk)"
    pq "select pg_create_physical_replication_slot('$RSLOT') where not exists (select 1 from pg_replication_slots where slot_name='$RSLOT')" >/dev/null
    pq "alter system set max_slot_wal_keep_size = '${cap}GB'" >/dev/null; pq "select pg_reload_conf()" >/dev/null
    say "3/4 starting the standby (first start copies the whole database; it stays enabled across updates and reboots)"
    profile_on replica
    dc --profile replica up -d --no-build --pull never postgres-replica >/dev/null || die "could not start the standby: ./manage.sh logs postgres-replica"
    say "4/4 waiting for it to stream (up to ${REPLICA_WAIT:-1800}s)"
    local t0 l; t0="$(date +%s)"
    while :; do
        l="$(replica_line)"; [ "${l%%|*}" = streaming ] && break
        [ $(( $(date +%s) - t0 )) -lt "${REPLICA_WAIT:-1800}" ] || die "the standby is not streaming yet: ./manage.sh replica-status  /  ./manage.sh logs postgres-replica"
        sleep 5
    done
    cmd_replica_status
    note "it is read-only and follows every commit. If the primary is lost: ./manage.sh replica-promote"
}
cmd_replica_status() {
    local l st lag sec rec ts
    if ! "$DOCKER" inspect "$RPC" >/dev/null 2>&1; then echo "standby: not set up (./manage.sh replica-enable)"; return 1; fi
    l="$(replica_line)"; IFS='|' read -r st lag sec <<<"${l:-||}"
    rec="$(rq 'select pg_is_in_recovery()' 2>/dev/null || true)"
    ts="$(rq "select coalesce(to_char(pg_last_xact_replay_timestamp(), 'YYYY-MM-DD HH24:MI:SS TZ'), 'no commit replayed yet')" 2>/dev/null || true)"
    echo "standby container : $("$DOCKER" inspect -f '{{.State.Status}}{{if .State.Health}} ({{.State.Health.Status}}){{end}}' "$RPC" 2>/dev/null)"
    echo "role              : $([ "$rec" = t ] && echo 'standby (read-only)' || { [ "$rec" = f ] && echo 'PROMOTED - writable, no longer follows the primary' || echo 'not answering'; })"
    echo "stream            : ${st:-no slot on the primary}"
    echo "behind primary    : ${lag:-?} (replay lag ${sec:-?}s)"
    echo "last replayed     : ${ts:-?}"
    [ "$st" = streaming ] && [ "$rec" = t ]
}
cmd_replica_disable() {
    say "stopping the standby and releasing its slot (the primary stops keeping WAL for it); its volume is kept"
    dc --profile replica rm -sf postgres-replica >/dev/null 2>&1 || true
    profile_off replica
    pq "select pg_drop_replication_slot('$RSLOT') from pg_replication_slots where slot_name='$RSLOT' and not active" >/dev/null 2>&1 || true
    local v; v="$(env_get POSTGRES_REPLICA_VOLUME)"; note "to also free its disk: docker volume rm ${v:-marketsim_postgres-replica-data}  (replica-enable copies afresh)"
}
cmd_replica_promote() {
    local yes=0; [ "${1:-}" = "--yes" ] && yes=1
    "$DOCKER" inspect "$RPC" >/dev/null 2>&1 || die "there is no standby container ($RPC)"
    [ "$(rq 'select pg_is_in_recovery()' 2>/dev/null)" = t ] || die "the standby is not answering as a standby (./manage.sh replica-status)"
    local l st lag sec; l="$(replica_line)"; IFS='|' read -r st lag sec <<<"${l:-||}"
    echo "This makes the STANDBY the database the application uses:"
    echo "  - the current primary is stopped (if it still runs) so nothing writes to it any more"
    echo "  - the standby is promoted and its volume becomes POSTGRES_VOLUME; the old primary's volume is KEPT (not deleted)"
    if [ -n "$st" ]; then echo "  - the standby is ${lag:-?} behind right now (stream: $st)"; else echo "  - the primary does not answer: commits it made after the standby's last replay are lost"; fi
    echo "Afterwards there is no standby; run ./manage.sh replica-enable again to build a fresh one."
    if [ "$yes" != 1 ]; then read -r -p "Type PROMOTE to continue: " a; [ "$a" = PROMOTE ] || die "aborted"; fi
    local ts oldvol newvol; ts="$(date +%Y%m%d%H%M%S)"
    oldvol="$(env_get POSTGRES_VOLUME)"; oldvol="${oldvol:-marketsim_postgres-data}"
    newvol="$(env_get POSTGRES_REPLICA_VOLUME)"; newvol="${newvol:-marketsim_postgres-replica-data}"
    say "1/5 stopping the primary"; dc stop postgres >/dev/null 2>&1 || true
    say "2/5 promoting the standby"
    [ "$(rq 'select pg_promote(true, 120)')" = t ] || die "promotion failed (./manage.sh logs postgres-replica); the old primary is only stopped: ./manage.sh up brings it back"
    say "3/5 handing its volume to the postgres service ($newvol; old primary kept as $oldvol)"
    dc --profile replica rm -sf postgres-replica >/dev/null 2>&1 || true
    echo "$oldvol" > "$DK/.replica-previous-volume"
    kv_set "$DK/.env" POSTGRES_VOLUME "$newvol"
    kv_set "$DK/.env" POSTGRES_REPLICA_VOLUME "marketsim_postgres-replica-$ts"
    profile_off replica
    say "4/5 starting the application on it"
    dc up -d --no-build --pull never >/dev/null || die "start failed: ./manage.sh status"
    local i=0; until "$DOCKER" exec "$PGC" pg_isready -U "$PGUSER_" >/dev/null 2>&1; do i=$((i+1)); [ $i -lt 60 ] || die "PostgreSQL did not come up on $newvol"; sleep 2; done
    say "5/5 restarting the WAL archive chain (the promoted server is on a new timeline)"
    "$DOCKER" exec "$BKC" /usr/local/bin/backup.sh pitr-new-chain >/dev/null 2>&1 || true
    say "promoted. Old primary volume: $oldvol (remove it with docker volume rm once you are sure). New standby: ./manage.sh replica-enable"
}

# ============================================================== schedule
cron_file="${MS_CRON_FILE:-/etc/cron.d/marketsim-dr}"
cron_text() {
    cat <<EOF
# Market Simulator: crash records, log archive, restore drill, off-site copy.  Installed by ./manage.sh schedule-install
SHELL=/bin/bash
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
* * * * *   root  bash $DK/drctl.sh crash-sweep   >> $LOGS/drctl.log 2>&1
10 0 * * *  root  bash $DK/drctl.sh logs-archive  >> $LOGS/drctl.log 2>&1
30 2 * * 0  root  bash $DK/drctl.sh dr-drill      >> $LOGS/drctl.log 2>&1
$( [ -n "$(env_get OFFSITE_DEST)" ] && echo "40 */6 * * *  root  bash $DK/drctl.sh offsite-push >> $LOGS/drctl.log 2>&1" || echo "# off-site push is not scheduled: set OFFSITE_DEST in docker/.env and run schedule-install again" )
EOF
}
cmd_schedule_show() { cron_text; }
cmd_schedule_install() {
    [ "$(id -u)" = 0 ] || { echo "Not root. As root, put this into $cron_file:"; cron_text; return 1; }
    mkdir -p "$LOGS"; cron_text > "$cron_file"; chmod 644 "$cron_file"; say "installed $cron_file"; cron_text | grep -v '^#' | grep . | sed 's/^/    /'
    command -v crond >/dev/null || command -v cron >/dev/null || note "no cron daemon found on this machine: install/start cron, or run the commands from your own scheduler"
}

cmd="${1:-help}"; [ $# -gt 0 ] && shift
case "$cmd" in
    crash-sweep) cmd_crash_sweep ;;      crashes) cmd_crashes "$@" ;;       crash-show) cmd_crash_show "$@" ;;
    logs-archive) cmd_logs_archive ;;    diag) cmd_diag ;;
    dr-status) cmd_dr_status ;;          dr-drill) cmd_dr_drill ;;
    offsite-push) cmd_offsite_push ;;    offsite-status) cmd_offsite_status ;;
    pitr-enable) cmd_pitr_enable ;;      pitr-disable) cmd_pitr_disable ;;  pitr-status) cmd_pitr_status ;;
    pitr-restore) cmd_pitr_restore "$@" ;;  pitr-rollback) cmd_pitr_rollback ;;
    replica-enable) cmd_replica_enable ;;  replica-status) cmd_replica_status ;;
    replica-promote) cmd_replica_promote "$@" ;;  replica-disable) cmd_replica_disable ;;
    schedule-install) cmd_schedule_install ;;  schedule-show) cmd_schedule_show ;;
    help|-h|--help) sed -n '2,/^[^#]/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//' ;;
    *) die "unknown command '$cmd' (try: bash drctl.sh help)" ;;
esac
