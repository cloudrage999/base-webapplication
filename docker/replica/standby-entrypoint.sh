#!/bin/sh
# Hot-standby PostgreSQL (compose profile "replica"; switched on with ./manage.sh replica-enable).
#
# First start (empty volume): waits for the primary, copies it with pg_basebackup over the replication protocol, and writes
# standby.signal + primary_conninfo (-R) so the copy follows the primary's WAL stream from then on, through the physical slot
# REPLICA_SLOT (created by replica-enable, capped by max_slot_wal_keep_size so a dead standby can never fill the primary's disk).
# Every later start: just starts the standby on the existing copy.
# The standby is READ-ONLY (hot_standby=on). ./manage.sh replica-promote turns it into the primary.
set -eu
PGDATA="${PGDATA:-/var/lib/postgresql/data}"
PRIMARY_HOST="${PRIMARY_HOST:-postgres}"; PRIMARY_PORT="${PRIMARY_PORT:-5432}"
SLOT="${REPLICA_SLOT:-marketsim_standby}"
PWFILE="${POSTGRES_PASSWORD_FILE:-/run/secrets/postgres_password}"
log() { echo "$(date -Iseconds) standby: $*"; }

mkdir -p "$PGDATA"; chown postgres:postgres "$PGDATA"; chmod 700 "$PGDATA"

if [ ! -s "$PGDATA/PG_VERSION" ]; then
    [ -r "$PWFILE" ] || { log "no password file at $PWFILE"; exit 1; }
    PGPASSFILE=/tmp/.pgpass
    printf "%s:%s:*:postgres:%s\n" "$PRIMARY_HOST" "$PRIMARY_PORT" "$(cat "$PWFILE")" > "$PGPASSFILE"
    chown postgres "$PGPASSFILE"; chmod 600 "$PGPASSFILE"; export PGPASSFILE
    log "waiting for the primary ($PRIMARY_HOST)"
    i=0; until su-exec postgres pg_isready -h "$PRIMARY_HOST" -p "$PRIMARY_PORT" -U postgres -q; do i=$((i+1)); [ $i -lt 120 ] || { log "primary not reachable"; exit 1; }; sleep 2; done
    log "copying the primary (pg_basebackup, slot $SLOT); this takes as long as the database is big"
    # copied into a folder INSIDE the volume (same filesystem: the final move is a rename, not a second copy)
    IN="$PGDATA/.incoming"; rm -rf "$IN"
    if ! su-exec postgres pg_basebackup -h "$PRIMARY_HOST" -p "$PRIMARY_PORT" -U postgres -D "$IN" -X stream -S "$SLOT" -R -c fast -P -w; then
        rm -rf "$IN"; log "base backup FAILED (is the slot there? run ./manage.sh replica-enable)"; exit 1
    fi
    # the password stays out of postgresql.auto.conf: libpq reads it from the passfile on every reconnect
    cp "$PGPASSFILE" "$IN/.pgpass"; chown postgres "$IN/.pgpass"; chmod 600 "$IN/.pgpass"
    # pg_basebackup records the passfile it used (a temp file) - point it at the copy's own; drop any inline password
    AC="$IN/postgresql.auto.conf"
    sed -i -e "/^primary_conninfo/s#password=''[^']*''##; /^primary_conninfo/s#password=[^ ']*##" "$AC"
    if grep -q "^primary_conninfo.*passfile=" "$AC"; then sed -i "/^primary_conninfo/s#passfile=''[^']*''#passfile=''$PGDATA/.pgpass''#" "$AC"
    else sed -i "s#^primary_conninfo = '#primary_conninfo = 'passfile=''$PGDATA/.pgpass'' #" "$AC"; fi
    rm -f "$PGPASSFILE"
    # move into place only once complete, so a half-copied volume is never started as a standby
    find "$IN" -mindepth 1 -maxdepth 1 ! -name PG_VERSION -exec mv {} "$PGDATA"/ \;
    mv "$IN/PG_VERSION" "$PGDATA/PG_VERSION"; rmdir "$IN"
    log "copy complete"
fi

[ -f "$PGDATA/standby.signal" ] || log "WARNING: no standby.signal - this copy was promoted; it runs as a writable server"
exec su-exec postgres postgres -D "$PGDATA" -c hot_standby=on -c hot_standby_feedback=on "$@"
