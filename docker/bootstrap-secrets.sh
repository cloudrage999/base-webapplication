#!/usr/bin/env bash
# bootstrap-secrets.sh -- make sure docker/.env has every secret the hardened compose file needs.
#
#   ./bootstrap-secrets.sh            create what is missing; never overwrites an existing value
#   ./bootstrap-secrets.sh --check    exit 1 if anything is missing / still a shipped default
#
# Safe to run on an EXISTING deployment (the offline importer runs it before switching versions):
#   * REDIS_PASSWORD     generated if missing (Redis does not persist its password -> no migration).
#   * POSTGRES_PASSWORD  generated for a new database. If a database volume already exists but the
#                        variable is missing, nothing is guessed: the script stops and asks for the
#                        password that volume was created with (from your docker/.env backup).
#   * ENCRYPTION_KEY     generated only if missing. NEVER change it afterwards: the stored server
#                        credentials are encrypted with it.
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
        warn "A database volume already exists but docker/.env has no POSTGRES_PASSWORD."
        warn "Put the password that database was created with into docker/.env (restore it from your backup of docker/.env"
        warn "or backups/state-*.tar.gz), then run this again. A new random password would lock the application out of its data."
        exit 1
    else
        set_kv POSTGRES_PASSWORD "$(rand_hex)"; say "generated POSTGRES_PASSWORD"
    fi
fi

if need ENCRYPTION_KEY; then
    set_kv ENCRYPTION_KEY "$(fernet_key)"
    say "generated ENCRYPTION_KEY  (BACK THIS UP; losing it makes the stored server credentials unreadable)"
fi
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
    case "$(get POSTGRES_PASSWORD)" in change-me|changeme|password|postgres) warn "POSTGRES_PASSWORD is a well-known default"; problems=1 ;; esac
    [ "$problems" -eq 0 ] && say "docker/.env OK" || exit 1
else
    say "docker/.env is complete."
    ./secretsctl.sh render
fi
