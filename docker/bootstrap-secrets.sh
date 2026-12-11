#!/usr/bin/env bash
# bootstrap-secrets.sh -- make sure docker/.env has every secret the hardened compose file needs.
#
#   ./bootstrap-secrets.sh            create what is missing; never overwrites an existing value
#   ./bootstrap-secrets.sh --check    exit 1 if anything is missing / still a shipped default
#
# Safe to run on an EXISTING deployment (the offline importer runs it before switching versions):
#   * REDIS_PASSWORD     generated if missing (Redis does not persist its password -> no migration).
#   * POSTGRES_PASSWORD  an existing database volume still has the old password, so if the variable
#                        is missing it is set to the legacy value 'trading123' to keep the system
#                        running, with a loud warning. Then run ./rotate-db-password.sh.
#   * ENCRYPTION_KEY     generated only if missing. NEVER change it afterwards: stored hub/DB
#                        credentials are encrypted with it.
#   * AKHQ_CLAIMS_TOKEN  generated if missing (backend <-> AKHQ shared token).
#   * GRAFANA_ADMIN_PASSWORD  generated if missing (only used by the 'monitoring' profile).
set -Eeuo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
ENV_FILE=".env"
CHECK=0; [ "${1:-}" = "--check" ] && CHECK=1

say()  { printf '==> %s\n' "$*"; }
warn() { printf '!!  %s\n' "$*" >&2; }
get()  { [ -f "$ENV_FILE" ] && grep -E "^$1=" "$ENV_FILE" | tail -n1 | cut -d= -f2- | tr -d '\r' || true; }
set_kv() {                                        # set_kv KEY VALUE   (replace or append)
    if grep -qE "^$1=" "$ENV_FILE" 2>/dev/null; then
        sed -i "s|^$1=.*|$1=$2|" "$ENV_FILE"
    else
        { [ -s "$ENV_FILE" ] && [ -n "$(tail -c1 "$ENV_FILE")" ] && echo; echo "$1=$2"; } >> "$ENV_FILE"
    fi
}
rand_hex()    { openssl rand -hex 32; }
fernet_key()  { openssl rand -base64 32 | tr '+/' '-_'; }      # 44 chars, valid Fernet key

problems=0
need() { # need KEY
    if [ -z "$(get "$1")" ]; then
        if [ "$CHECK" -eq 1 ]; then warn "$1 is missing in docker/.env"; problems=1; return 1; fi
        return 0
    fi
    return 1
}

[ "$CHECK" -eq 1 ] || { [ -f "$ENV_FILE" ] || { : > "$ENV_FILE"; say "created docker/.env"; }; chmod 600 "$ENV_FILE"; }

if need REDIS_PASSWORD; then set_kv REDIS_PASSWORD "$(rand_hex)"; say "generated REDIS_PASSWORD"; fi

if need POSTGRES_PASSWORD; then
    if docker volume ls -q 2>/dev/null | grep -qE '(^|_)postgres-data$'; then
        set_kv POSTGRES_PASSWORD trading123
        warn "POSTGRES_PASSWORD set to the LEGACY default 'trading123' because a database volume already exists."
        warn "Run ./rotate-db-password.sh soon to replace it with a random one."
    else
        set_kv POSTGRES_PASSWORD "$(rand_hex)"; say "generated POSTGRES_PASSWORD"
    fi
fi

if need ENCRYPTION_KEY; then
    set_kv ENCRYPTION_KEY "$(fernet_key)"
    say "generated ENCRYPTION_KEY  (BACK THIS UP; losing it makes stored hub/DB credentials unreadable)"
fi
if need AKHQ_CLAIMS_TOKEN; then set_kv AKHQ_CLAIMS_TOKEN "$(rand_hex)"; say "generated AKHQ_CLAIMS_TOKEN"; fi
if need HUBD_TOKEN; then set_kv HUBD_TOKEN "$(rand_hex)"; say "generated HUBD_TOKEN"; fi
# Backups hold every user's stored credentials: they are encrypted by default now. Keep this value with ENCRYPTION_KEY --
# without it the .enc dumps cannot be restored. (Blank it in .env on purpose only if you really want plain dumps.)
if [ "$CHECK" -eq 0 ] && need BACKUP_PASSPHRASE; then set_kv BACKUP_PASSPHRASE "$(rand_hex)"; say "generated BACKUP_PASSPHRASE  (BACK THIS UP with ENCRYPTION_KEY; encrypted backups cannot be restored without it)"; fi
if need GRAFANA_ADMIN_PASSWORD; then set_kv GRAFANA_ADMIN_PASSWORD "$(rand_hex | cut -c1-24)"; say "generated GRAFANA_ADMIN_PASSWORD"; fi

# Old defaults for Redis sizing caused silent eviction of sessions/counters (see docs/HARDENING.md).
if [ "$CHECK" -eq 0 ]; then
    [ "$(get REDIS_MAXMEMORY)" = "1gb" ]    && { set_kv REDIS_MAXMEMORY 4gb;     say "REDIS_MAXMEMORY 1gb -> 4gb"; }
    [ "$(get REDIS_MEM_LIMIT)" = "1200m" ]  && { set_kv REDIS_MEM_LIMIT 6400m;   say "REDIS_MEM_LIMIT 1200m -> 6400m"; }
    # hotfix 21: 4608m left only ~13% headroom above maxmemory 4gb for the AOF-rewrite fork; 6400m gives ~60-65%.
    [ "$(get REDIS_MEM_LIMIT)" = "4608m" ]  && [ "$(get REDIS_MAXMEMORY)" = "4gb" ] && { set_kv REDIS_MEM_LIMIT 6400m; say "REDIS_MEM_LIMIT 4608m -> 6400m (AOF-rewrite headroom)"; }
fi

if [ "$CHECK" -eq 1 ]; then
    [ "$(get POSTGRES_PASSWORD)" = "trading123" ] && { warn "POSTGRES_PASSWORD is still the shipped default"; problems=1; }
    [ "$problems" -eq 0 ] && say "docker/.env OK" || exit 1
else
    say "docker/.env is complete."
    ./secretsctl.sh render
fi
