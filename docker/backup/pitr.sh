#!/bin/sh
# Point-in-time recovery (PITR) for PostgreSQL: continuous WAL streaming + base backups.   OPT-IN: ./manage.sh pitr-enable
#
# What it adds on top of the 6-hourly pg_dump sets: every change committed to PostgreSQL is streamed (pg_receivewal --synchronous) to
# <backups>/auto/wal/live as it happens, so a restore can stop at ANY moment ("10 minutes ago", "just before the bad import") and the
# recovery point of the database is seconds, not hours.
#
#   <backups>/auto/wal/.pitr        flag file: the receiver runs only while it exists (pitr-enable creates it, pitr-disable removes it)
#   <backups>/auto/wal/live/        the raw WAL segments as received (private to the backup user, like the database files themselves)
#   <backups>/auto/wal/enc/         every COMPLETE segment, gzip + AES-256 encrypted: this copy is what is mirrored / pushed off-site
#   <set>/pitr-base-HHMMSS.tar.gz.enc + .info   a physical base backup taken with every backup run while PITR is on
#
# A physical replication slot makes PostgreSQL keep WAL the receiver has not yet confirmed, and max_slot_wal_keep_size caps that, so a dead
# receiver can never fill the database disk (the slot is then dropped by PostgreSQL and `pitr-status` says so: take a new base backup).
#
# This file is sourced by backup.sh (inside the backup container) and by drctl.sh (on the host, for restores): plain POSIX sh.
# Every location and credential is an environment variable so the whole thing can be exercised on an ordinary machine (tests/test_pitr_drill.sh).

PITR_SLOT="${PITR_SLOT:-marketsim_wal}"
pitr_wal()  { echo "${BACKUP_WAL_DIR:-${OUT:-/backups/auto}/wal}"; }
pitr_on()   { [ -f "$(pitr_wal)/.pitr" ]; }
# A "chain" is one continuous WAL history. After a point-in-time restore the database continues on a NEW timeline, so the old WAL folder is set
# aside and a new chain starts; base backups remember which chain they belong to, and only the current chain is used for restores and pruning.
pitr_chain() { cat "$(pitr_wal)/.chain" 2>/dev/null || echo 0; }
pitr_new_chain() {
    w="$(pitr_wal)"; old="$(pitr_chain)"
    [ -d "$w/live" ] || [ -d "$w/enc" ] && mv "$w" "$w.chain-$old.$(date +%s)"
    mkdir -p "$w/live" "$w/enc"; date +%s > "$w/.chain"; touch "$w/.pitr"
}
plog()      { echo "$(date -Iseconds) pitr: $*"; }
pitr_pass() { echo "${PASS:-${BACKUP_PASSPHRASE_FILE:-/run/secrets/backup_passphrase}}"; }
_psql()     { psql -h "${PGH:-postgres}" -p "${PGP:-5432}" -U "${PGU:-postgres}" -d "${PGD:-trading_db}" -v ON_ERROR_STOP=1 -Atqc "$1"; }

# the slot is created from SQL (works on every version, no replication privilege dance) and is idempotent
pitr_ensure_slot() {
    _psql "select pg_create_physical_replication_slot('$PITR_SLOT', true) where not exists (select 1 from pg_replication_slots where slot_name='$PITR_SLOT')" >/dev/null
}

# the long-running receiver: restarts itself, and re-creates the slot if PostgreSQL dropped it (WAL cap exceeded)
pitr_receiver_loop() {
    while :; do
        if pitr_on; then
            w="$(pitr_wal)"; mkdir -p "$w/live" "$w/enc"
            if pitr_ensure_slot 2>/dev/null; then
                plog "receiver starting (slot $PITR_SLOT)"
                pg_receivewal -h "${PGH:-postgres}" -p "${PGP:-5432}" -U "${PGU:-postgres}" -D "$w/live" -S "$PITR_SLOT" --synchronous -w --no-loop 2>&1 | sed 's/^/pitr: /' || true
                plog "receiver stopped; retrying in 20 s"
            else plog "database not reachable yet"; fi
        fi
        sleep 20
    done
}

# seal: every COMPLETE 24-hex segment gets an encrypted, compressed twin in enc/ (the copy that may leave the server)
pitr_seal() {
    w="$(pitr_wal)"; [ -d "$w/live" ] || return 0
    [ -s "$(pitr_pass)" ] || { plog "no passphrase: segments are NOT sealed (and so not copied off the server)"; return 1; }
    mkdir -p "$w/enc"; n=0
    for f in "$w"/live/*; do
        [ -f "$f" ] || continue; b="$(basename "$f")"
        case "$b" in *.partial) continue;; esac
        case "$b" in [0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F]|*.history) ;; *) continue;; esac
        [ -f "$w/enc/$b.gz.enc" ] && continue
        if gzip -c "$f" | openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -salt -pass "file:$(pitr_pass)" -out "$w/enc/$b.gz.enc.part" && mv "$w/enc/$b.gz.enc.part" "$w/enc/$b.gz.enc"; then n=$((n+1)); else rm -f "$w/enc/$b.gz.enc.part"; plog "SEAL FAILED for $b"; return 1; fi
    done
    [ "$n" -eq 0 ] || plog "sealed $n segment(s)"
}
pitr_seal_loop() { while :; do pitr_on && pitr_seal || true; sleep 45; done; }

# pitr_base <dir>: physical base backup into <dir>/pitr-base-HHMMSS.tar.gz.enc plus a plain .info (start segment / time / timeline, no secrets)
pitr_base() {
    dir="$1"; ts="$(date +%H%M%S)"; out="$dir/pitr-base-$ts.tar.gz"; tmp="$out.part"
    [ -s "$(pitr_pass)" ] || { plog "no passphrase: base backup refused"; return 1; }
    pitr_ensure_slot 2>/dev/null || true
    if pg_basebackup -h "${PGH:-postgres}" -p "${PGP:-5432}" -U "${PGU:-postgres}" -D - -Ft -X fetch -c fast -w 2>/dev/null | gzip > "$tmp" && [ -s "$tmp" ] && tar -tzf "$tmp" >/dev/null 2>&1; then
        label="$(tar -xzOf "$tmp" backup_label 2>/dev/null || true)"
        seg="$(printf '%s\n' "$label" | sed -n 's/^START WAL LOCATION: .*(file \([0-9A-F]\{24\}\)).*/\1/p')"
        stime="$(printf '%s\n' "$label" | sed -n 's/^START TIME: //p')"
        [ -n "$seg" ] || { rm -f "$tmp"; plog "BASE BACKUP FAILED: no backup_label in the archive"; return 1; }
        mv "$tmp" "$out"
        if openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -salt -pass "file:$(pitr_pass)" -in "$out" -out "$out.enc" && rm -f "$out"; then
            printf 'START_SEGMENT=%s\nSTART_TIME=%s\nTIMELINE=%s\nTAKEN=%s\nCHAIN=%s\n' "$seg" "$stime" "$(printf %s "$seg" | cut -c1-8)" "$(date -Iseconds)" "$(pitr_chain)" > "$dir/pitr-base-$ts.info"
            plog "base backup ok (starts at WAL $seg, $(wc -c < "$out.enc") bytes)"; PITR_BASE_FILES="$out.enc $dir/pitr-base-$ts.info"; return 0
        fi
    fi
    rm -f "$tmp" "$out"; plog "BASE BACKUP FAILED"; return 1
}

# pitr_prune <auto dir> : drop WAL older than the oldest base backup still kept (per timeline); live/ and enc/ alike
pitr_prune() {
    root="${1:-${OUT:-/backups/auto}}"; w="$(pitr_wal)"; [ -d "$w/enc" ] || [ -d "$w/live" ] || return 0
    mins="$(find "$root"/recent "$root"/daily "$root"/manual "$root"/pre-update -name 'pitr-base-*.info' 2>/dev/null | while read -r i; do [ "$(sed -n 's/^CHAIN=//p' "$i")" = "$(pitr_chain)" ] || [ -z "$(sed -n 's/^CHAIN=//p' "$i")" ] && [ "$(pitr_chain)" = 0 ] || continue; sed -n 's/^START_SEGMENT=//p' "$i"; done | sort | awk '{t=substr($1,1,8); if(!(t in m)||$1<m[t]) m[t]=$1} END{for(t in m) print m[t]}')" || mins=""
    [ -n "$mins" ] || return 0                       # no base backup yet: keep everything
    for m in $mins; do
        t="$(printf %s "$m" | cut -c1-8)"
        for f in "$w"/live/"$t"[0-9A-F]* "$w"/enc/"$t"[0-9A-F]*; do
            [ -f "$f" ] || continue; b="$(basename "$f")"; s="${b%%.*}"
            case "$s" in [0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F]) ;; *) continue;; esac
            if [ "$s" \< "$m" ]; then rm -f "$f"; fi
        done
    done
    return 0
}

# pitr_status: one line a human (or manage.sh) can read; exit 0 = healthy
pitr_status() {
    w="$(pitr_wal)"
    if ! pitr_on; then echo "PITR: off (recovery point = the last backup set; enable with ./manage.sh pitr-enable)"; return 0; fi
    slot="$(_psql "select coalesce(wal_status,'?')||'|'||active::text from pg_replication_slots where slot_name='$PITR_SLOT'" 2>/dev/null || true)"
    newest="$(ls -1t "$w"/live/* 2>/dev/null | head -n1)"
    age=-1; [ -n "$newest" ] && age=$(( $(date +%s) - $(stat -c %Y "$newest") ))
    nseg="$(ls -1 "$w"/live 2>/dev/null | grep -c -E '^[0-9A-F]{24}')"; nenc="$(ls -1 "$w"/enc 2>/dev/null | grep -c '\.enc$')"
    nbase="$(find "${OUT:-/backups/auto}" -name 'pitr-base-*.info' 2>/dev/null | wc -l)"
    size="$(du -sk "$w" 2>/dev/null | awk '{printf "%d MB", $1/1024}')"
    st=ok; case "$slot" in "") st="NO SLOT (receiver cannot stream)";; lost*|unreserved*) st="SLOT AT RISK/LOST: take a new base backup";; *"|false") st="receiver not connected";; esac
    echo "PITR: on | slot: ${slot:-none} | newest WAL file ${age}s old | segments live/sealed: $nseg/$nenc | base backups: $nbase | $size | $st"
    [ "$st" = ok ] && [ "$nbase" -ge 1 ]
}

# ---------------------------------------------------------------- restore side (used by drctl.sh pitr-restore, on the host)
# pitr_pick_base <auto dir> <target "YYYY-MM-DD HH:MM:SS" or latest>  -> prints the .info path of the newest base started before the target
pitr_pick_base() {
    root="$1"; target="$2"; best=""; bestt=""
    for i in $(find "$root"/recent "$root"/daily "$root"/manual "$root"/pre-update -name 'pitr-base-*.info' 2>/dev/null); do
        ch="$(sed -n 's/^CHAIN=//p' "$i")"; [ "${ch:-0}" = "${PITR_CHAIN:-$(pitr_chain)}" ] || continue
        st="$(sed -n 's/^START_TIME=//p' "$i")"; [ -n "$st" ] || continue
        e="$(date -d "$st" +%s 2>/dev/null)" || continue
        if [ "$target" != latest ]; then te="$(date -d "$target" +%s 2>/dev/null)" || return 2; [ "$e" -lt "$te" ] || continue; fi
        [ -z "$bestt" ] || [ "$e" -gt "$bestt" ] && { best="$i"; bestt="$e"; }
    done
    [ -n "$best" ] && echo "$best"
}
# pitr_stage_wal <auto dir> <dest dir>: decrypted, uncompressed WAL (every sealed segment, then any newer plain ones from live/, .partial renamed)
pitr_stage_wal() {
    root="$1"; dest="$2"; w="$root/wal"; mkdir -p "$dest"
    for f in "$w"/enc/*.gz.enc; do
        [ -f "$f" ] || continue; b="$(basename "$f" .gz.enc)"
        openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass "file:$(pitr_pass)" -in "$f" | gunzip > "$dest/$b" || { plog "cannot decrypt $f"; return 1; }
    done
    for f in "$w"/live/*; do                                   # the newest data is only in live/ (the open segment is a full-size .partial file)
        [ -f "$f" ] || continue; b="$(basename "$f")"; b="${b%.partial}"
        [ -f "$dest/$b" ] || cp "$f" "$dest/$b"
    done
}
# pitr_prepare <base .info> <pgdata dir> <wal stage dir (as the database will see it)> <target time|latest>
# unpacks the base backup into <pgdata> and writes the recovery settings. The directory must be empty and writable.
pitr_prepare() {
    info="$1"; pgdata="$2"; walstage="$3"; target="$4"
    base="${info%.info}.tar.gz.enc"; [ -f "$base" ] || { plog "missing $base"; return 1; }
    openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass "file:$(pitr_pass)" -in "$base" | tar -xz -C "$pgdata" || return 1
    rm -f "$pgdata/postmaster.pid" "$pgdata/standby.signal"
    {
        echo "# written by pitr_prepare"
        echo "restore_command = 'cp $walstage/%f \"%p\"'"
        echo "recovery_target_timeline = 'latest'"
        echo "recovery_target_action = 'promote'"
        [ "$target" = latest ] || echo "recovery_target_time = '$target'"
        [ "$target" != latest ] || echo "recovery_target = ''"
    } >> "$pgdata/postgresql.auto.conf"
    # recovery_target = '' is not valid on every version: drop the placeholder line again
    sed -i "/^recovery_target = ''$/d" "$pgdata/postgresql.auto.conf"
    touch "$pgdata/recovery.signal"
}
