#!/usr/bin/env bash
# secretsctl.sh -- one place to manage every secret of the stack.
#
#   ./secretsctl.sh list                 which secrets exist, length + fingerprint (never the value)
#   ./secretsctl.sh render               docker/.env  ->  docker/secrets/<name>  (Docker secrets, 0700 dir)
#   ./secretsctl.sh check                fail on missing / default / weak / world-readable secrets
#   ./secretsctl.sh rotate <name>        redis_password | akhq_claims_token | grafana_admin_password | hubd_token
#                                        (postgres: ./rotate-db-password.sh ; encryption_key: never --
#                                         see "re-encryption" below)
#   ./secretsctl.sh backup <file.enc>    AES-256 encrypted archive of .env, secrets/, certs/ (passphrase prompt,
#                                        or SECRETS_PASSPHRASE_FILE=<path>)
#   ./secretsctl.sh restore <file.enc>   inverse; refuses to overwrite an existing .env without --force
#
# MODEL
#   docker/.env           the single source of truth, mode 600, never committed, never baked into an image.
#   docker/secrets/*      derived copies handed to containers as Docker secrets (files under /run/secrets),
#                         so no password appears in `docker inspect`, process environments or compose output.
#   Containers read <NAME>_FILE (backend: backend/app/config.py read_secret; postgres: POSTGRES_PASSWORD_FILE;
#   grafana: GF_*__FILE; redis: command reads the file).  A few third-party images only take env vars
#   (redis_exporter, AKHQ); those two still get theirs from .env through compose.
#
# ENCRYPTION_KEY: encrypts hub/DB credentials stored in Postgres. Changing it makes them unreadable. To rotate,
#   decrypt+re-encrypt every stored credential first (not automated here on purpose); BACK IT UP with `backup`.
set -Eeuo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
ENV_FILE=.env; SDIR=secrets
NAMES=(postgres_password redis_password encryption_key akhq_claims_token grafana_admin_password backup_passphrase hubd_token)
declare -A VAR=([postgres_password]=POSTGRES_PASSWORD [redis_password]=REDIS_PASSWORD [encryption_key]=ENCRYPTION_KEY
                [akhq_claims_token]=AKHQ_CLAIMS_TOKEN [grafana_admin_password]=GRAFANA_ADMIN_PASSWORD [backup_passphrase]=BACKUP_PASSPHRASE [hubd_token]=HUBD_TOKEN)
die() { echo "!! $*" >&2; exit 1; }
say() { echo "==> $*"; }
get() { [ -f "$ENV_FILE" ] && grep -E "^$1=" "$ENV_FILE" | tail -n1 | cut -d= -f2- | tr -d '\r' || true; }
fp()  { printf %s "$1" | sha256sum | cut -c1-8; }

cmd_render() {
    local n   # cmd_rotate has its own 'n': without this the loop below overwrote it ('rotated hubd_token' was printed for every secret)
    [ -f "$ENV_FILE" ] || die "$ENV_FILE not found (run ./bootstrap-secrets.sh)"
    umask 077; mkdir -p "$SDIR"; chmod 700 "$SDIR"
    for n in "${NAMES[@]}"; do
        v="$(get "${VAR[$n]}")"
        if [ -z "$v" ] && [ "$n" = hubd_token ]; then v="$(openssl rand -hex 32)"; set_kv HUBD_TOKEN "$v"; echo "   generated HUBD_TOKEN"; fi   # backend <-> hubd
        if [ -z "$v" ] && [ "$n" = backup_passphrase ]; then v="$(openssl rand -base64 33 | tr -d '\n')"; set_kv BACKUP_PASSPHRASE "$v"; echo "   generated BACKUP_PASSPHRASE - copy it somewhere safe OFF this server (backups cannot be opened without it)"; fi
        [ -n "$v" ] || { echo "   skip $n (${VAR[$n]} not in .env)"; continue; }
        # the file must be readable by the (non-root) container user; the 0700 directory is the real gate
        printf %s "$v" > "$SDIR/$n.tmp" && chmod 644 "$SDIR/$n.tmp" && mv -f "$SDIR/$n.tmp" "$SDIR/$n"
    done
    say "rendered ${#NAMES[@]} secret files into docker/$SDIR/"
}

cmd_list() {
    printf '%-24s %-6s %-9s %s\n' NAME LEN FINGERPRINT IN-FILE
    for n in "${NAMES[@]}"; do
        v="$(get "${VAR[$n]}")"; inf=no
        [ -f "$SDIR/$n" ] && { [ "$(cat "$SDIR/$n")" = "$v" ] && inf=in-sync || inf=DIFFERS; }
        printf '%-24s %-6s %-9s %s\n' "$n" "${#v}" "$([ -n "$v" ] && fp "$v" || echo -)" "$inf"
    done
}

cmd_check() {
    local bad=0
    [ -f "$ENV_FILE" ] || die "$ENV_FILE missing"
    [ "$(stat -c %a "$ENV_FILE")" = 600 ] || { echo "!! $ENV_FILE must be mode 600"; bad=1; }
    [ ! -d "$SDIR" ] || [ "$(stat -c %a "$SDIR")" = 700 ] || { echo "!! docker/$SDIR must be mode 700"; bad=1; }
    for n in "${NAMES[@]}"; do
        v="$(get "${VAR[$n]}")"
        [ -n "$v" ] || { echo "!! ${VAR[$n]} missing"; bad=1; continue; }
        [ "$v" != trading123 ] || { echo "!! ${VAR[$n]} is the shipped default"; bad=1; }
        [ "$n" = encryption_key ] || [ "${#v}" -ge 20 ] || { echo "!! ${VAR[$n]} is shorter than 20 chars"; bad=1; }
        [ ! -f "$SDIR/$n" ] || [ "$(cat "$SDIR/$n")" = "$v" ] || { echo "!! docker/$SDIR/$n differs from .env (run render)"; bad=1; }
        [ -f "$SDIR/$n" ] || { echo "!! docker/$SDIR/$n not rendered (run render)"; bad=1; }
    done
    if git -C .. ls-files --error-unmatch docker/.env >/dev/null 2>&1; then echo "!! docker/.env is tracked by git"; bad=1; fi
    [ $bad -eq 0 ] && say "secrets OK" || exit 1
}

set_kv() { if grep -qE "^$1=" "$ENV_FILE"; then sed -i "s|^$1=.*|$1=$2|" "$ENV_FILE"; else echo "$1=$2" >> "$ENV_FILE"; fi; chmod 600 "$ENV_FILE"; }

cmd_rotate() {
    local n="${1:-}"; local new; new="$(openssl rand -hex 32)"
    case "$n" in
        redis_password)    set_kv REDIS_PASSWORD "$new"; cmd_render
            docker compose -f docker-compose.yml up -d --no-build --pull never --force-recreate redis
            docker compose -f docker-compose.yml up -d --no-build --pull never --force-recreate $(docker compose -f docker-compose.yml config --services | grep -E '^(backend|redis-exporter)') ;;
        akhq_claims_token) set_kv AKHQ_CLAIMS_TOKEN "$new"; cmd_render
            docker compose -f docker-compose.yml up -d --no-build --pull never --force-recreate akhq $(docker compose -f docker-compose.yml config --services | grep -E '^backend') ;;
        grafana_admin_password) set_kv GRAFANA_ADMIN_PASSWORD "${new:0:24}"; cmd_render
            docker compose -f docker-compose.yml exec -T grafana grafana cli admin reset-admin-password "${new:0:24}" >/dev/null 2>&1 || echo "   (grafana not running: new password applies on next start of a fresh grafana volume)" ;;
        hubd_token) set_kv HUBD_TOKEN "$new"; cmd_render
            docker compose -f docker-compose.yml up -d --no-build --pull never --force-recreate hubd $(docker compose -f docker-compose.yml config --services | grep -E '^backend') ;;
        postgres_password) die "use ./rotate-db-password.sh (it also ALTERs the role)" ;;
        encryption_key)    die "refusing: stored hub/DB credentials are encrypted with it (see header)" ;;
        *) die "usage: secretsctl.sh rotate redis_password|akhq_claims_token|grafana_admin_password|hubd_token" ;;
    esac
    say "rotated $n"
}

pass_args() {
    if [ -n "${SECRETS_PASSPHRASE_FILE:-}" ]; then echo "-pass file:$SECRETS_PASSPHRASE_FILE"; else echo "-pass stdin"; fi
}
cmd_backup() {
    local out="${1:-}"; [ -n "$out" ] || die "usage: backup <file.enc>"
    local files=(.env); [ -d certs ] && files+=(certs); [ -d "$SDIR" ] && files+=("$SDIR")
    [ -f "$ENV_FILE" ] || die ".env missing"
    umask 077
    # shellcheck disable=SC2046
    tar czf - "${files[@]}" | openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -salt $(pass_args) -out "$out"
    say "wrote $out ($(stat -c %s "$out") bytes). Keep the passphrase somewhere OTHER than this server."
}
cmd_restore() {
    local in="${1:-}" force="${2:-}"; [ -f "$in" ] || die "usage: restore <file.enc> [--force]"
    [ ! -f "$ENV_FILE" ] || [ "$force" = --force ] || die "$ENV_FILE exists; pass --force to overwrite"
    # shellcheck disable=SC2046
    openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 $(pass_args) -in "$in" | tar xzf -
    chmod 600 "$ENV_FILE"; [ -d "$SDIR" ] && chmod 700 "$SDIR"; say "restored"
}

case "${1:-}" in
    render) cmd_render ;; list) cmd_list ;; check) cmd_check ;; rotate) shift; cmd_rotate "${1:-}" ;;
    backup) shift; cmd_backup "${1:-}" ;; restore) shift; cmd_restore "${1:-}" "${2:-}" ;;
    *) sed -n '2,19p' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac
