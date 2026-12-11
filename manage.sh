#!/usr/bin/env bash
# manage.sh -- day-to-day operations for the deployed Market Simulator.
# Lives in the deployment directory (installed there by import-on-offline.sh);
# works on <that directory>/docker/docker-compose.yml.
#
#   ./manage.sh status                 containers, versions, health
#   ./manage.sh up | down | restart [svc...]
#                                      start / stop / restart. `down` NEVER removes volumes.
#   ./manage.sh logs [svc] [-f]        recent logs (default: all, last 100 lines)
#   ./manage.sh backup                 database dump now -> backups/manual-<time>.dump
#   ./manage.sh backup-now             run the scheduled backup (Postgres + Redis, verified, rotated) immediately
#   ./manage.sh backup-bundle          run a backup now and pack the newest Postgres+Redis backups into ONE file to copy off the server
#   ./manage.sh backups                list automatic backups and when the last one succeeded
#   ./manage.sh slots [status|recommend|sync|set N|auto|autoscale [--apply]]   backend count: sized for this host by install/update (SLOTS=auto|N|keep in docker/.env), optional autoscaler
#   ./manage.sh backup-verify [folder] check a backup set (hashes, signature, decrypts) - default: the newest set
#   ./manage.sh backup-export [file]   pack the WHOLE backups folder into one tar you own (for scp to another machine)
#   ./manage.sh restore-all <folder>   FULL recovery from one backup set: config+secrets, PostgreSQL, Redis, Grafana (new server too)
#   ./manage.sh restore <dump>         restore a dump, plain or .enc (stops the backends, asks you to type RESTORE)
#   ./manage.sh rollback [version]     go back to the previous (or a named) release
#   ./manage.sh versions               releases known on this server (+ which is live)
#   ./manage.sh prune [--keep N]       remove OLD application images (never volumes)
#   ./manage.sh reset-admin            break-glass: set a new 'admin' password (you type it; admin only)
#   ./manage.sh login-check <user> [--password]   why can't this user log in? (read-only; --password tests one)
#   ./manage.sh psql                   interactive psql on the app database
#   ./manage.sh migrate [--status]     run / inspect database migrations by hand
#   ./manage.sh hsts [on|off]          show / switch Strict-Transport-Security (only after the CA cert is trusted everywhere)
#   ./manage.sh install-cert <crt> <key> [chain]   use the company's certificate (validated, backed up, auto-rollback)
#   ./manage.sh certs <ip-or-name>...  regenerate the TLS certificate and restart nginx
#   ./manage.sh health                 pipeline health summary from the backend
#   ./manage.sh placement              which backend slot each user is on + per-slot load
#   ./manage.sh drain <slot>           stop NEW logins landing on a backend (for a rolling restart)
#   ./manage.sh undrain <slot>         allow new logins on it again
#   ./manage.sh restore-test [dump]    prove a backup restores (into a scratch DB; touches nothing live)
#   ./manage.sh secrets-check          fail if any shipped default / missing secret is still in use
#   ./manage.sh redpanda-canary <tag>  would this Redpanda version run on THIS server? (throw-away container, touches nothing)
#   ./manage.sh redpanda-switch <tag>  move to that Redpanda version (canary first, new data volume, automatic rollback)
#   ./manage.sh redpanda-rollback      back to the previous Redpanda version and its data
#   --- crash records, logs, disaster recovery (docker/drctl.sh; `bash docker/drctl.sh help`) ---
#   ./manage.sh crash-sweep | crashes [N] | crash-show [n]   crash/OOM/restart records kept under logs/crash/ (survive re-creation)
#   ./manage.sh logs-archive | diag    14-day daily log archive | one diagnostics file to send for support
#   ./manage.sh dr-status | dr-drill   one-screen recovery status | prove the newest backup restores
#   ./manage.sh offsite-push | offsite-status      copy backups to OFFSITE_DEST and verify checksums there
#   ./manage.sh pitr-enable|pitr-disable|pitr-status|pitr-restore "<time>"|pitr-rollback   continuous WAL: recovery point = seconds
#   ./manage.sh replica-enable|replica-status|replica-promote|replica-disable   hot standby: live copy, failover in minutes
#   ./manage.sh schedule-install | schedule-show   cron entries for all of the above (root)
#   ./manage.sh help

set -Eeuo pipefail
DEPLOY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DK="$DEPLOY_DIR/docker"
PGUSER_="${MS_PGUSER:-postgres}"; PGDB_="${MS_PGDB:-trading_db}"
APP_REPO="${MS_APP_REPO:-marketsim-backend}"

die()  { printf '!! %s\n' "$*" >&2; exit 1; }
say()  { printf '==> %s\n' "$*"; }
note() { printf '    %s\n' "$*"; }
[ -f "$DK/docker-compose.yml" ] || die "no $DK/docker-compose.yml -- is manage.sh in the deployment directory?"
dc() { ( cd "$DK" && docker compose -f docker-compose.yml "$@" ); }   # -f: never picks up a stray override file
kv_get() { [ -f "$1" ] && grep -E "^$2=" "$1" | tail -n1 | cut -d= -f2- || true; }
kv_set() {
    [[ "$3" =~ ^[A-Za-z0-9._-]+$ ]] || die "odd value for $2: $3"
    if grep -qE "^$2=" "$1" 2>/dev/null; then sed -i "s|^$2=.*|$2=$3|" "$1"
    else { [ -s "$1" ] && [ -n "$(tail -c1 "$1")" ] && echo; echo "$2=$3"; } >> "$1"; fi
}

# ---- Redpanda upgrade helpers ----------------------------------------------------------------------------------------------
RP_REPO="docker.redpanda.com/redpandadata/redpanda"
RP_PORT="127.0.0.1:29092"
redpanda_canary() {   # redpanda_canary <tag>: 0 = this build starts, becomes healthy and passes a message through on this server
    local tag="$1" img name st i ok=0 out f flags
    img="$RP_REPO:$tag"; name="redpanda-canary-$$"
    docker image inspect "$img" >/dev/null 2>&1 || die "$img is not on this server. On the internet-connected machine run:  REDPANDA_TAG=$tag ./export-for-offline.sh --full-images   and import that bundle first."
    say "CPU features this server gives to containers (a newer build may need more than v22.3 did)"
    flags="$(grep -m1 '^flags' /proc/cpuinfo 2>/dev/null || true)"
    for f in sse4_2 avx avx2 bmi2; do if grep -qw "$f" <<<"$flags"; then note "$f: yes"; else note "$f: NO"; fi; done
    say "starting a throw-away broker from $img (no network, no ports, temporary storage; the real Redpanda is not touched)"
    docker rm -f "$name" >/dev/null 2>&1 || true
    if ! docker run -d --name "$name" --network none --cap-add SYS_NICE --cap-add SYS_ADMIN --cap-add IPC_LOCK \
            --security-opt no-new-privileges:true --ulimit nofile=65536:65536 --ulimit memlock=-1:-1 --memory 1g --cpus 1 "$img" \
            redpanda start --overprovisioned --smp 1 --memory 512M --reserve-memory 0M --node-id 0 --mode dev-container \
            --kafka-addr "PLAINTEXT://0.0.0.0:29092" --advertise-kafka-addr "PLAINTEXT://$RP_PORT" >/dev/null; then
        docker rm -f "$name" >/dev/null 2>&1 || true; return 1
    fi
    for i in $(seq 1 45); do
        st="$(docker inspect --format '{{.State.Status}}' "$name" 2>/dev/null || echo gone)"
        [ "$st" = running ] || break
        if docker exec "$name" rpk cluster health 2>/dev/null | grep -Eq 'Healthy:[[:space:]]+true'; then ok=1; break; fi
        sleep 2
    done
    if [ "$ok" = 1 ]; then
        ok=0
        if docker exec "$name" rpk topic create canary -p 1 -X "brokers=$RP_PORT" >/dev/null 2>&1 \
           && printf 'canary-ok\n' | docker exec -i "$name" rpk topic produce canary -X "brokers=$RP_PORT" >/dev/null 2>&1; then
            out="$(timeout 30 docker exec "$name" rpk topic consume canary -n 1 -o start -X "brokers=$RP_PORT" 2>&1 || true)"
            grep -q 'canary-ok' <<<"$out" && ok=1
        fi
    fi
    if [ "$ok" = 1 ]; then
        say "canary PASSED: $tag started, became healthy and carried a message on this server"
        docker rm -f "$name" >/dev/null 2>&1 || true; return 0
    fi
    note "state: $(docker inspect --format '{{.State.Status}} (exit code {{.State.ExitCode}})' "$name" 2>/dev/null || echo 'container gone')"
    note "last log lines:"; docker logs --tail 25 "$name" 2>&1 | sed 's/^/      /' || true
    if [ "$(docker inspect --format '{{.State.ExitCode}}' "$name" 2>/dev/null || echo 0)" = 132 ]; then
        note "exit code 132 = illegal instruction: this CPU (or the hypervisor's CPU mask) lacks an instruction set that build needs. Keep the current version."
    fi
    docker rm -f "$name" >/dev/null 2>&1 || true
    say "canary FAILED for $tag: nothing was changed"; return 1
}
rp_apply() {   # rp_apply <tag|""> <volume|"">: point docker/.env at that version/volume (empty = the compose defaults), recreate, wait
    local envf="$DK/.env"
    if [ -n "$1" ]; then kv_set "$envf" REDPANDA_TAG "$1"; else sed -i '/^REDPANDA_TAG=/d' "$envf"; fi
    if [ -n "$2" ]; then kv_set "$envf" REDPANDA_VOLUME "$2"; else sed -i '/^REDPANDA_VOLUME=/d' "$envf"; fi
    dc up -d --no-build --pull never --force-recreate redpanda
    wait_healthy 150 redpanda
}

current_version()  { kv_get "$DK/.env" APP_VERSION; }
backend_svcs()     { dc config --services | grep -E '^backend' | sort; }
first_backend()    { backend_svcs | head -n1; }

wait_healthy() {  # wait_healthy <seconds>
    local deadline=$((SECONDS + $1)) bad id st svc
    while :; do
        bad=""
        while read -r id; do
            [ -z "$id" ] && continue
            svc="$(docker inspect --format '{{ index .Config.Labels "com.docker.compose.service" }}' "$id")"
            st="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$id")"
            case "$st" in
                healthy|running) ;;
                exited)   # a ONE-SHOT job (e.g. spool-init) ends 'exited'; that is success only with exit code 0
                    [ "$(docker inspect --format '{{.State.ExitCode}}' "$id")" = 0 ] || bad="$bad $svc(exited-failed)" ;;
                *) bad="$bad $svc($st)";;
            esac
        done < <(dc ps -a -q)
        [ -z "$bad" ] && return 0
        [ "$SECONDS" -ge "$deadline" ] && { echo "    not healthy:$bad" >&2; return 1; }
        sleep 3
    done
}

# plain_dump <file>: prints the path of a restorable dump. Scheduled backups are AES-256 encrypted (*.enc) with
# docker/secrets/backup_passphrase (BACKUP_PASSPHRASE in docker/.env); decrypt them to a private temp file first.
PLAIN_TMP=""
trap '[ -n "$PLAIN_TMP" ] && rm -f "$PLAIN_TMP"' EXIT
plain_dump() {      # sets PLAIN_OUT (a function call, not $(...), so the cleanup trap sees the temp file)
    local f="$1"; PLAIN_OUT="$f"
    case "$f" in
        *.enc)
            local pf="$DK/secrets/backup_passphrase"
            [ -s "$pf" ] || { [ -n "${BACKUP_PASSPHRASE:-}" ] && pf="" ; } || die "$f is encrypted but $DK/secrets/backup_passphrase is missing/empty (set BACKUP_PASSPHRASE=... to override)"
            PLAIN_TMP="$(umask 077; mktemp "${TMPDIR:-/tmp}/restore.XXXXXX")"
            if [ -n "$pf" ]; then openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass "file:$pf" -in "$f" -out "$PLAIN_TMP" 2>/dev/null
            else openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass env:BACKUP_PASSPHRASE -in "$f" -out "$PLAIN_TMP" 2>/dev/null; fi || die "could not decrypt $f (wrong passphrase?)"
            PLAIN_OUT="$PLAIN_TMP" ;;
    esac
}

cmd="${1:-help}"; [ $# -gt 0 ] && shift
case "$cmd" in
    status)
        say "Version: $(current_version || true)   (previous: $(cat "$DEPLOY_DIR/.previous-version" 2>/dev/null || echo none))"
        dc ps -a
        echo
        ls -1t "$DEPLOY_DIR"/backups/pre-*.dump 2>/dev/null | head -n3 | sed 's/^/    backup: /' || true
        ;;
    up)       dc up -d --no-build --pull never "$@" ;;
    down)
        for a in "$@"; do case "$a" in -v|--volumes) die "refusing: '$a' would DELETE the database/redis/kafka volumes. If you truly mean that, run docker compose yourself.";; esac; done
        dc down "$@" ;;
    restart)  dc restart "$@" ;;
    logs)
        svc=(); follow=(); for a in "$@"; do case "$a" in -f) follow=(-f);; *) svc+=("$a");; esac; done
        dc logs --tail 100 "${follow[@]+"${follow[@]}"}" "${svc[@]+"${svc[@]}"}" ;;
    backup)
        mkdir -p "$DEPLOY_DIR/backups"; chmod 700 "$DEPLOY_DIR/backups"
        f="$DEPLOY_DIR/backups/manual-$(date +%Y%m%d-%H%M%S).dump"
        dc exec -T postgres pg_dump -U "$PGUSER_" -Fc "$PGDB_" > "$f.part"
        [ -s "$f.part" ] && dc exec -T postgres pg_restore -l < "$f.part" >/dev/null || { rm -f "$f.part"; die "backup failed"; }
        mv "$f.part" "$f"; chmod 600 "$f"; say "wrote $f ($(du -h "$f" | cut -f1))" ;;
    backup-now) dc exec -T backup /usr/local/bin/backup.sh once "${1:-manual}" ;;   # tag: manual (default) | pre-update | recent
    backup-bundle)
        dc exec -T backup /usr/local/bin/backup.sh once manual || die "backup failed"
        newest() { find "$DEPLOY_DIR/backups/auto" -type f -name "$1" ! -name '*.part' -printf '%T@ %p\n' 2>/dev/null | sort -nr | head -n1 | cut -d' ' -f2-; }
        pg="$(newest 'pg-*')"; rd="$(newest 'redis-*')"
        [ -n "$pg" ] || die "no Postgres backup found"
        out="$DEPLOY_DIR/backups/bundle-$(date +%Y%m%d-%H%M%S).tar"
        ( umask 077; tar -C "$DEPLOY_DIR/backups/auto" -cf "$out" "${pg#$DEPLOY_DIR/backups/auto/}" ${rd:+"${rd#$DEPLOY_DIR/backups/auto/}"} )
        say "wrote $out ($(du -h "$out" | cut -f1)) - copy it OFF this server (it is encrypted if BACKUP_PASSPHRASE is set)"
        note "to restore on a new server: install the app, copy this file's contents next to the stack, then  ./manage.sh restore <pg-...dump[.enc]>"
        note "keep BACKUP_PASSPHRASE (docker/.env) safe elsewhere - without it encrypted backups cannot be opened" ;;
    backups)
        for tag in recent daily manual pre-update; do
            [ -d "$DEPLOY_DIR/backups/auto/$tag" ] || continue
            echo "== $tag  ($(du -sh "$DEPLOY_DIR/backups/auto/$tag" 2>/dev/null | cut -f1))"
            ls -1 "$DEPLOY_DIR/backups/auto/$tag" 2>/dev/null | sort -r | head -n 10 | while read -r d; do echo "   $d   $(ls -1 "$DEPLOY_DIR/backups/auto/$tag/$d" | grep -c '^pg-') set(s)   $(du -sh "$DEPLOY_DIR/backups/auto/$tag/$d" | cut -f1)"; done
        done
        echo "total: $(du -sh "$DEPLOY_DIR/backups/auto" 2>/dev/null | cut -f1)   (limits: System Configuration > BACKUP_*)"
        if [ -f "$DEPLOY_DIR/backups/auto/.last" ]; then
            read -r t ok _tag < "$DEPLOY_DIR/backups/auto/.last"; echo "last run: $(date -d @"$t" -Is) ($([ "$ok" = 1 ] && echo OK || echo FAILED))"
        else echo "no automatic backup has run yet (first one ~2 min after the stack starts)"; fi ;;
    slots)
        command -v python3 >/dev/null || die "python3 is needed for slots"
        python3 "$DK/slotsctl.py" "${@:-status}" ;;
    backup-verify)
        d="${1:-$(find "$DEPLOY_DIR/backups/auto" -type f -name MANIFEST -printf '%T@ %h\n' 2>/dev/null | sort -nr | head -n1 | cut -d' ' -f2-)}"
        [ -n "$d" ] && [ -d "$d" ] || die "no backup set found - run ./manage.sh backup-now"
        say "verifying $d"
        pf="$DK/secrets/backup_passphrase"; [ -s "$pf" ] || { [ -n "${BACKUP_PASSPHRASE:-}" ] && { pf="$(umask 077; mktemp)"; printf %s "$BACKUP_PASSPHRASE" > "$pf"; PLAIN_TMP="$pf"; }; } || die "passphrase missing: $DK/secrets/backup_passphrase"
        if docker inspect marketsim-backup >/dev/null 2>&1 && [ "$d" != "${d#"$DEPLOY_DIR"/backups/}" ] && [ "$pf" = "$DK/secrets/backup_passphrase" ]; then
            dc exec -T backup /usr/local/bin/backup.sh verify "/backups/${d#"$DEPLOY_DIR"/backups/}" && say "backup set is intact" || die "backup set FAILED verification"
        else
            BACKUP_PASSPHRASE_FILE="$pf" sh "$DK/backup/backup.sh" verify "$d" && say "backup set is intact" || die "backup set FAILED verification"
        fi ;;
    backup-export)
        out="${1:-$HOME/marketsim-backups-$(date +%Y%m%d-%H%M%S).tar}"
        src="$DEPLOY_DIR/backups/auto"; [ -d "$src" ] || die "no backups yet"
        # the backups folder is private to the backup container's user (mode 700): read it through the container, own the result
        if [ -r "$src" ]; then ( umask 077; tar -C "$DEPLOY_DIR/backups" -cf "$out" auto )
        else dc exec -T backup tar -C /backups -cf - auto > "$out"; chmod 600 "$out"; fi
        say "wrote $out ($(du -h "$out" | cut -f1))"
        note "copy it:   scp $out user@other-host:/safe/place/     (all files inside are AES-256 encrypted; keep the passphrase elsewhere)"
        note "mount-free alternative:  rsync -a backups/auto/ user@other-host:/safe/place/auto/   (run as root, the folder is private)" ;;
    restore-all)
        d="${1:-}"; [ -d "$d" ] && [ -f "$d/MANIFEST" ] || die "usage: manage.sh restore-all <backup set folder, e.g. backups/auto/daily/2026-10-19>"
        pf="$DK/secrets/backup_passphrase"
        if [ ! -s "$pf" ]; then [ -n "${BACKUP_PASSPHRASE:-}" ] || die "no passphrase: export BACKUP_PASSPHRASE='...' first (new server) or restore docker/secrets/backup_passphrase"; pf="$(umask 077; mktemp)"; PLAIN_TMP="$pf"; printf %s "$BACKUP_PASSPHRASE" > "$pf"; fi
        say "1/5 verifying the set"; BACKUP_PASSPHRASE_FILE="$pf" sh "$DK/backup/backup.sh" verify "$d" || die "set is not intact - pick another one (./manage.sh backups)"
        echo "This REPLACES: the configuration/secrets in docker/, the PostgreSQL database '$PGDB_', Redis data and Grafana data with the contents of $d."
        echo "The current docker/.env is kept as docker/.env.before-restore."
        read -r -p "Type RESTORE-ALL to continue: " a; [ "$a" = RESTORE-ALL ] || die "aborted"
        dcrypt() { openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass "file:$pf" -in "$1"; }
        newest() { ls -1 "$d"/$1 2>/dev/null | sort | tail -n1; }
        cf="$(newest 'config-*.enc')"; pg="$(newest 'pg-*.enc')"; rd="$(newest 'redis-*.enc')"; gr="$(newest 'grafana-*.enc')"
        [ -n "$pg" ] || die "no PostgreSQL dump in $d"
        say "2/5 configuration + secrets"
        if [ -n "$cf" ]; then
            [ -f "$DK/.env" ] && cp -p "$DK/.env" "$DK/.env.before-restore"
            keep="$(grep '^BACKUP_PASSPHRASE=' "$DK/.env" 2>/dev/null || true)"
            ( umask 077; dcrypt "$cf" | tar -xz -C "$DK" --no-same-owner )
            [ -f "$DK/env" ] && mv "$DK/env" "$DK/.env"
            [ -n "$keep" ] && ! grep -q '^BACKUP_PASSPHRASE=' "$DK/.env" && echo "$keep" >> "$DK/.env"
            [ -n "${BACKUP_PASSPHRASE:-}" ] && ! grep -q '^BACKUP_PASSPHRASE=' "$DK/.env" && echo "BACKUP_PASSPHRASE=$BACKUP_PASSPHRASE" >> "$DK/.env"
            chmod 600 "$DK/.env"; chmod 700 "$DK/secrets" 2>/dev/null || true
            ( cd "$DK" && ./secretsctl.sh render >/dev/null 2>&1 ) || note "run  docker/secretsctl.sh render  yourself if the secrets folder looks incomplete"
        else note "no config archive in this set (older version): keeping the current configuration"; fi
        say "3/5 starting the databases"
        dc up -d --no-build --pull never postgres redis redis-ctl >/dev/null
        for i in $(seq 60); do dc exec -T postgres pg_isready -U "$PGUSER_" >/dev/null 2>&1 && break; sleep 2; done
        # shellcheck disable=SC2046
        dc stop $(backend_svcs | tr '\n' ' ') >/dev/null 2>&1 || true
        say "   PostgreSQL"
        tmp="$(umask 077; mktemp)"; PLAIN_TMP="$tmp"; dcrypt "$pg" > "$tmp"
        dc exec -T postgres pg_restore -U "$PGUSER_" -d "$PGDB_" --clean --if-exists --no-owner < "$tmp" || echo "    (pg_restore warnings are normal with --clean)"
        if [ -n "$rd" ]; then
            say "4/5 Redis"
            vol="$(docker volume ls -q | grep -E '(^|_)redis-data$' | head -n1)"
            if [ -n "$vol" ]; then
                dc stop redis >/dev/null
                rdb="$(umask 077; mktemp -d)"; dcrypt "$rd" | gunzip > "$rdb/dump.rdb"
                # Redis runs with AOF on and then IGNORES a dump.rdb: load the RDB with AOF off, then switch AOF on (rewrites it from memory)
                docker run --rm --user 999:1000 -v "$vol":/data -v "$rdb":/in:ro redis:7-alpine sh -c '
                    rm -rf /data/appendonlydir /data/appendonly.aof /data/dump.rdb; cp /in/dump.rdb /data/dump.rdb
                    redis-server --port 6399 --dir /data --appendonly no --save "" --daemonize yes >/dev/null
                    i=0; until redis-cli -p 6399 ping 2>/dev/null | grep -q PONG || [ $i -gt 100 ]; do i=$((i+1)); sleep 0.3; done
                    redis-cli -p 6399 config set appendonly yes >/dev/null; sleep 1
                    i=0; while [ "$(redis-cli -p 6399 info persistence | tr -d "\r" | awk -F: "/aof_rewrite_in_progress/{print \$2}")" != 0 ] && [ $i -lt 200 ]; do i=$((i+1)); sleep 0.3; done
                    redis-cli -p 6399 shutdown nosave; rm -f /data/dump.rdb' || note "Redis restore failed - sessions will simply be empty (users log in again)"
                rm -rf "$rdb"
            else note "redis volume not found - Redis starts empty (users log in again; no data is lost that PostgreSQL holds)"; fi
            dc up -d --no-build --pull never redis >/dev/null
        else say "4/5 no Redis file in this set - skipped"; fi
        if [ -n "$gr" ]; then
            gv="$(docker volume ls -q | grep -E '(^|_)grafana-data$' | head -n1)"
            if [ -n "$gv" ]; then dcrypt "$gr" | docker run --rm -i -v "$gv":/data alpine:3.20 sh -c 'rm -rf /data/* /data/.[!.]* 2>/dev/null; tar -xz -C /data'; note "Grafana data restored"; fi
        fi
        say "5/5 starting everything"
        dc up -d --no-build --pull never
        wait_healthy 300 && say "full restore finished - the stack is healthy" || die "restored, but not all services are healthy yet: ./manage.sh status" ;;
    restore)
        f="${1:-}"; [ -f "$f" ] || die "usage: manage.sh restore <dump file>   (pg-*.dump or pg-*.dump.enc)"
        plain_dump "$f"; f="$PLAIN_OUT"
        echo "This REPLACES the contents of database '$PGDB_' with $f."
        echo "The backends are stopped during the restore and started again afterwards."
        read -r -p "Type RESTORE to continue: " a; [ "$a" = RESTORE ] || die "aborted"
        # shellcheck disable=SC2046  # intentional word-splitting: one argument per service
        dc stop $(backend_svcs | tr '\n' ' ')
        dc exec -T postgres pg_restore -U "$PGUSER_" -d "$PGDB_" --clean --if-exists --no-owner < "$f" || echo "    (pg_restore warnings are normal with --clean)"
        # shellcheck disable=SC2046
        dc up -d --no-build --pull never $(backend_svcs | tr '\n' ' ')
        wait_healthy 240 && say "restored and healthy" ;;
    rollback)
        target="${1:-$(cat "$DEPLOY_DIR/.previous-version" 2>/dev/null || true)}"
        [ -n "$target" ] || die "no previous version recorded -- name one: manage.sh rollback <version> (see: manage.sh versions)"
        cur="$(current_version)"
        docker image inspect "$APP_REPO:$target" >/dev/null 2>&1 || die "image $APP_REPO:$target is not on this server (pruned?)"
        # every application image of THAT release (backend, hubd, respd, backup, ...) must be here, or `up` would fail half way
        tcf="$DEPLOY_DIR/releases/$target/files/docker/docker-compose.yml"; [ -f "$tcf" ] || tcf="$DK/docker-compose.yml"
        missing=""
        while read -r img; do
            [ -z "$img" ] && continue
            docker image inspect "$img" >/dev/null 2>&1 || missing="$missing $img"
        done < <(APP_VERSION="$target" docker compose --project-directory "$DK" -f "$tcf" config --images 2>/dev/null)
        [ -z "$missing" ] || die "cannot roll back to $target: images missing on this server:$missing  (pruned, or the release predates them)"
        say "Rolling back $cur -> $target"
        if [ -d "$DEPLOY_DIR/releases/$target/files" ]; then
            ( cd "$DEPLOY_DIR/releases/$target/files" && find . -type f -print0 | while IFS= read -r -d '' f; do
                  m=644; case "$f" in *.sh) m=755;; esac; install -D -m "$m" "$f" "$DEPLOY_DIR/$f"; done )
            note "release files of $target restored"
            changed=1
        fi
        kv_set "$DK/.env" APP_VERSION "$target"
        dc up -d --no-build --pull never --remove-orphans
        [ "${changed:-0}" = 1 ] && dc up -d --no-build --pull never --force-recreate --no-deps nginx akhq || true
        wait_healthy 240 || die "rolled back but services are not healthy -- check: ./manage.sh logs"
        echo "$target" > "$DEPLOY_DIR/.deployed-version"; [ -n "$cur" ] && echo "$cur" > "$DEPLOY_DIR/.previous-version"
        echo "$(date -Is)|$target|rollback|from=$cur" >> "$DEPLOY_DIR/releases/history.log"
        say "now running $target"
        note "the DATABASE was not rolled back. Migrations are written to stay compatible with the previous release."
        note "If $target cannot run against the migrated database, restore the pre-update dump:  ./manage.sh restore backups/pre-${cur}_*.dump" ;;
    versions)
        live="$(current_version)"
        say "Application images on this server (live: ${live:-?})"
        docker image ls "$APP_REPO" --format '{{.Tag}}\t{{.CreatedSince}}\t{{.Size}}' | grep -v '^latest' | while IFS=$'\t' read -r t c s; do
            printf '    %-34s %-16s %-8s %s\n' "$t" "$c" "$s" "$([ "$t" = "$live" ] && echo '<- live')"; done
        [ -f "$DEPLOY_DIR/releases/history.log" ] && { echo; tail -n 10 "$DEPLOY_DIR/releases/history.log" | sed 's/^/    /'; } || true ;;
    prune)
        keep=3; quiet=0
        while [ $# -gt 0 ]; do case "$1" in --keep) keep="${2:?}"; shift;; --quiet) quiet=1;; *) die "unknown option $1";; esac; shift; done
        live="$(current_version)"; prev="$(cat "$DEPLOY_DIR/.previous-version" 2>/dev/null || true)"
        # application repositories = the ones built from this project (marketsim-backend, -hubd, -respd, -backup, -dockerhealth)
        for repo in $(docker image ls --format '{{.Repository}}' | grep -E '^marketsim-' | sort -u); do
            n=0
            while read -r tag; do
                [ -z "$tag" ] && continue
                case "$tag" in latest|"<none>") continue;; esac
                n=$((n + 1))
                if [ "$tag" = "$live" ] || [ "$tag" = "$prev" ] || [ "$n" -le "$keep" ]; then continue; fi
                if docker rmi "$repo:$tag" >/dev/null 2>&1; then [ "$quiet" = 1 ] || note "removed $repo:$tag"; fi
            done < <(docker image ls "$repo" --format '{{.Tag}}')      # newest first
        done
        docker image prune -f >/dev/null 2>&1 || true                 # dangling layers only
        [ "$quiet" = 1 ] || say "pruned (kept live, previous and the newest $keep of each application image). Volumes are never touched." ;;
    redpanda-canary)
        [[ "${1:-}" =~ ^v?[0-9][A-Za-z0-9._-]*$ ]] || die "usage: manage.sh redpanda-canary <tag>   (a Redpanda release tag such as v24.3.x - see github.com/redpanda-data/redpanda/releases)"
        redpanda_canary "$1" || exit 1 ;;
    redpanda-switch)
        [[ "${1:-}" =~ ^v?[0-9][A-Za-z0-9._-]*$ ]] || die "usage: manage.sh redpanda-switch <tag> [--skip-canary]"
        tag="$1"; envf="$DK/.env"
        [ "${2:-}" = "--skip-canary" ] || redpanda_canary "$tag" || die "not switching: the canary failed"
        old_tag="$(kv_get "$envf" REDPANDA_TAG)"; old_vol="$(kv_get "$envf" REDPANDA_VOLUME)"
        new_vol="marketsim_redpanda-data-$(printf '%s' "$tag" | tr -c 'A-Za-z0-9\n' '-' | sed 's/-*$//')"
        [ "$old_vol" = "$new_vol" ] && die "already on $tag"
        echo "Redpanda cannot open data written by an older feature release with a much newer one, so the new version gets a NEW, empty"
        echo "data volume ($new_vol). The Kafka archive restarts empty (topics are re-created automatically; trading is not affected)."
        echo "The old volume is kept untouched: ./manage.sh redpanda-rollback returns to it."
        read -r -p "Type SWITCH to continue: " a; [ "$a" = SWITCH ] || die "aborted"
        kv_set "$envf" REDPANDA_PREV_TAG "${old_tag:-default}"; kv_set "$envf" REDPANDA_PREV_VOLUME "${old_vol:-default}"
        say "switching Redpanda to $tag"
        if rp_apply "$tag" "$new_vol"; then
            dc restart feedstats >/dev/null 2>&1 || true
            say "Redpanda $tag is healthy. Check the dashboard 'Open Redpanda' and the Kafka feed tile; roll back any time with: ./manage.sh redpanda-rollback"
        else
            say "the new Redpanda did not become healthy: rolling back automatically"
            rp_apply "${old_tag/default/}" "${old_vol/default/}" || die "rollback also failed: see 'docker compose logs redpanda'"
            die "stayed on the previous Redpanda"
        fi ;;
    redpanda-rollback)
        envf="$DK/.env"; pt="$(kv_get "$envf" REDPANDA_PREV_TAG)"; pv="$(kv_get "$envf" REDPANDA_PREV_VOLUME)"
        [ -n "$pt" ] && [ -n "$pv" ] || die "nothing to roll back to (no earlier Redpanda switch recorded)"
        say "returning to Redpanda ${pt/default/the shipped default} and its original data volume"
        rp_apply "${pt/default/}" "${pv/default/}" || die "the previous Redpanda did not become healthy: see 'docker compose logs redpanda'"
        sed -i '/^REDPANDA_PREV_TAG=/d;/^REDPANDA_PREV_VOLUME=/d' "$envf"
        dc restart feedstats >/dev/null 2>&1 || true
        say "rolled back" ;;
    hsts)
        # ./manage.sh hsts on|off -- Strict-Transport-Security for the web UI. Turn ON only after docker/certs/ca.crt is trusted on
        # every client: browsers refuse click-through on an HSTS host with an untrusted certificate.
        f="$DK/nginx.conf"
        case "${2:-}" in
            on)  sed -i 's|^\( *\)# *\(add_header Strict-Transport-Security\)|\1\2|' "$f" ;;
            off) sed -i 's|^\( *\)\(add_header Strict-Transport-Security\)|\1# \2|' "$f" ;;
            *)   grep -q '^ *add_header Strict-Transport-Security' "$f" && echo "HSTS is ON" || echo "HSTS is OFF"; exit 0 ;;
        esac
        grep -q '^ *add_header Strict-Transport-Security' "$f" && echo "HSTS is now ON" || echo "HSTS is now OFF"
        dc restart nginx ;;
    reset-admin)
        echo "Break-glass: sets a NEW password for the 'admin' account only (no other account is touched)."
        echo "You will type the new password here, hidden, twice. All admin sessions and remembered devices are ended."
        [ -t 0 ] && [ -t 1 ] || die "needs an interactive terminal (you type the new password); do not pipe or script this"
        read -r -p "Type RESET to continue: " a; [ "$a" = RESET ] || die "aborted"
        dc exec "$(first_backend)" python3 /opt/scripts/reset_admin_password.py ;;
    login-check)
        [ $# -ge 1 ] || die "usage: manage.sh login-check <username> [--password]"
        dc exec "$(first_backend)" python3 /opt/scripts/login_check.py "$@" ;;
    psql)     dc exec postgres psql -U "$PGUSER_" -d "$PGDB_" "$@" ;;
    migrate)
        APP_VERSION="${APP_VERSION:-$(current_version)}" dc run --rm --no-deps -T \
            -v "$DEPLOY_DIR/backend/schema.sql:/opt/scripts/schema.sql:ro" \
            "$(first_backend)" python3 /opt/scripts/migrate.py "$@" ;;
    install-cert)
        # ./manage.sh install-cert <fullchain.pem> <private.key> [extra-intermediates.pem]
        # Use the company's own certificate instead of the generated one. Checks first, changes nothing if a check fails,
        # keeps the old files in docker/certs/backup-<time>/, tests the nginx config and rolls back automatically if nginx refuses it.
        [ $# -ge 2 ] || die "usage: manage.sh install-cert <fullchain-or-server-cert.pem> <private.key> [intermediates.pem]"
        crt="$1"; key="$2"; extra="${3:-}"
        [ -r "$crt" ] && [ -r "$key" ] || die "cannot read the certificate or the key file"
        openssl x509 -in "$crt" -noout 2>/dev/null || die "$crt is not a PEM certificate (convert .pfx first: openssl pkcs12 -in x.pfx -nodes -out all.pem)"
        openssl x509 -in "$crt" -noout -checkend 0 >/dev/null || die "the certificate has already expired"
        [ "$(openssl x509 -in "$crt" -noout -pubkey | openssl sha256)" = "$(openssl pkey -in "$key" -pubout 2>/dev/null | openssl sha256)" ] \
            || die "the private key does not belong to this certificate (or the key is passphrase-protected: openssl rsa -in k.key -out k-open.key)"
        say "certificate: $(openssl x509 -in "$crt" -noout -subject -enddate | tr '\n' ' ')"
        openssl x509 -in "$crt" -noout -ext subjectAltName 2>/dev/null | tail -n +2 | sed 's/^ */    SAN: /'
        stamp="$(date +%Y%m%d-%H%M%S)"; bk="$DK/certs/backup-$stamp"; mkdir -p "$bk"
        cp -p "$DK"/certs/server.crt "$DK"/certs/server.key "$bk"/ 2>/dev/null || true
        if [ -n "$extra" ]; then cat "$crt" "$extra" > "$DK/certs/server.crt.new"; else cp "$crt" "$DK/certs/server.crt.new"; fi
        cp "$key" "$DK/certs/server.key.new"
        mv "$DK/certs/server.crt.new" "$DK/certs/server.crt"; mv "$DK/certs/server.key.new" "$DK/certs/server.key"
        chmod 644 "$DK/certs/server.crt"; chmod 600 "$DK/certs/server.key"
        if dc exec -T nginx nginx -t >/dev/null 2>&1; then
            dc restart nginx; say "installed. Browsers that already trust your company CA now see the new certificate; old files: $bk"
            note "The generated ca.crt is no longer needed by users (keep it: Redpanda/Grafana helpers may still use it internally)."
        else
            cp -p "$bk"/server.crt "$bk"/server.key "$DK/certs/" 2>/dev/null || true
            die "nginx rejected the new certificate/key; the previous files were put back (nothing changed)"
        fi ;;
    certs)
        [ $# -ge 1 ] || die "usage: manage.sh certs <ip-or-name> [more-sans...]"
        ( cd "$DK" && ./generate_certs.sh "$@" ); chmod 644 "$DK"/certs/*.crt; chmod 600 "$DK"/certs/*.key
        dc restart nginx ;;
    placement)
        # per-slot heartbeat written by each backend every 5 s (see backend/app/placement.py)
        dc exec -T redis sh -c 'for s in 1 2 3 4; do printf "slot %s: " "$s"; v=$(redis-cli --raw get "placement:hb:$s"); [ -n "$v" ] && echo "$v" | cut -c1-110 || echo "(no heartbeat - down or not started)"; done; echo "draining: [$(redis-cli --raw smembers placement:drain | tr "\n" " ")]"' ;;
    drain)
        [[ "${1:-}" =~ ^[1-9]$ ]] || die "usage: manage.sh drain <slot 1-9>"
        dc exec -T redis redis-cli sadd placement:drain "$1" >/dev/null
        say "slot $1 is draining: no NEW users are placed on it; existing users keep working."
        note "Wait until 'manage.sh placement' shows no sessions on it, then: manage.sh restart backend_$1" ;;
    undrain)
        [[ "${1:-}" =~ ^[1-9]$ ]] || die "usage: manage.sh undrain <slot 1-9>"
        dc exec -T redis redis-cli srem placement:drain "$1" >/dev/null; say "slot $1 accepts new users again" ;;
    restore-test)
        f="${1:-$(find "$DEPLOY_DIR/backups" -type f \( -name 'manual-*.dump' -o -name 'pg-*.dump*' \) ! -name '*.part' -printf '%T@ %p\n' 2>/dev/null | sort -nr | head -n1 | cut -d' ' -f2-)}"
        [ -n "$f" ] && [ -f "$f" ] || die "no dump found - run: manage.sh backup   (or: manage.sh restore-test <file>)"
        plain_dump "$f"; f="$PLAIN_OUT"
        say "restoring $f into scratch database restore_check (the live '$PGDB_' is not touched)"
        dc exec -T postgres sh -c "dropdb -U $PGUSER_ --if-exists restore_check && createdb -U $PGUSER_ restore_check"
        dc exec -T postgres pg_restore -U "$PGUSER_" -d restore_check --no-owner < "$f" || echo "    (pg_restore warnings are normal)"
        n="$(dc exec -T postgres psql -U "$PGUSER_" -d restore_check -Atc 'select count(*) from users' | tr -d '[:space:]')"
        dc exec -T postgres dropdb -U "$PGUSER_" restore_check
        [[ "$n" =~ ^[0-9]+$ ]] && [ "$n" -ge 1 ] || die "restore test FAILED (users table empty or missing)"
        say "restore test OK: $n user rows recovered from $(basename "$f")" ;;
    secrets-check)
        envf="$DK/.env"; bad=0
        chk() { [ -n "$(kv_get "$envf" "$1")" ] || { echo "!! $1 is missing in docker/.env"; bad=1; }; }
        for k in POSTGRES_PASSWORD REDIS_PASSWORD ENCRYPTION_KEY; do chk "$k"; done
        [ "$(kv_get "$envf" POSTGRES_PASSWORD)" = "trading123" ] && { echo "!! POSTGRES_PASSWORD is still the shipped default"; bad=1; }
        if dc ps --format '{{.Service}} {{.Publishers}}' 2>/dev/null | grep -E '^(postgres|redis|redpanda) .*[0-9]+->' ; then echo "!! a data store is publishing a host port"; bad=1; fi
        [ -x "$DK/secretsctl.sh" ] && { ( cd "$DK" && ./secretsctl.sh check ) || bad=1; }
        [ "$bad" -eq 0 ] && say "secrets-check OK" || die "secrets-check FAILED" ;;
    health)
        command -v curl >/dev/null || die "curl not found"
        curl -ks --max-time 10 https://127.0.0.1/health; echo ;;
    crash-sweep|crashes|crash-show|logs-archive|diag|dr-status|dr-drill|offsite-push|offsite-status|pitr-enable|pitr-disable|pitr-status|pitr-restore|pitr-rollback|replica-enable|replica-status|replica-promote|replica-disable|schedule-install|schedule-show)
        exec bash "$DK/drctl.sh" "$cmd" "$@" ;;
    help|-h|--help) sed -n '2,45p' "$0" | sed 's/^# \{0,1\}//' ;;
    *) die "unknown command '$cmd' -- try: ./manage.sh help" ;;
esac
