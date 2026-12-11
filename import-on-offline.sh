#!/usr/bin/env bash
# import-on-offline.sh -- run on the OFFLINE server, from inside the extracted bundle:
#
#   tar xzf offline-bundle_<version>.tar.gz
#   cd offline-bundle_<version>
#   ./import-on-offline.sh [--dir DIR] [--host IP-or-NAME] [--seed] [--yes]
#
# The same command does a FIRST INSTALL and every later UPDATE. It never removes volumes, never runs
# `down -v`, never deletes your data and never overwrites the server's own secrets / certificates.
# Safe to re-run: if it stops, fix the cause and run the same command again.
#
# WHAT IT DOES, IN ORDER
#   1  verify the bundle (sha256), find the existing deployment (see WHERE below), check disk space
#   2  load the images; check that every image the release needs is present
#   3  lay down the release files (compose, nginx.conf, monitoring configs, scripts, docs). The previous
#      copies are kept in <DIR>/releases/<old-version>/files for rollback
#   4  server state, created ONLY where missing: docker/.env (every password, token and the encryption key
#      are generated here, on the server), docker/secrets/, backend/.env, the TLS certificate,
#      the resource sizing for THIS machine (first install only)
#   5  start the data layer (postgres, redis, redpanda); take a verified PRE-UPDATE BACKUP of the database
#   6  --seed: load the database dump from the bundle (fresh installs only)
#   7  apply pending database migrations with the NEW image (forward-only, transactional). A failure here
#      stops the deploy; the running services are untouched
#   8  point docker/.env at the new version, recreate what changed, wait until everything is healthy;
#      offer a rollback if it is not
#   9  fresh install: create the 'admin' login. Old 'trading123' database password: offer to rotate it.
#   10 prune old application images (volumes are never pruned)
#
# WHERE IT INSTALLS: an existing deployment is found from the containers' compose labels, so an update
# lands where the app already lives. For a new server the default is $HOME/marketsim (--dir /opt/marketsim
# is a good choice). Override with --dir or $MARKETSIM_HOME.
#
# Layout it maintains (docker/ is a normal, self-sufficient compose folder):
#   <DIR>/docker/     compose + nginx.conf + monitoring/ + certs/ + secrets/ + .env      <- up/down here
#   <DIR>/backend/    .env  schema.sql
#   <DIR>/manage.sh   day-to-day operations (./manage.sh help)
#   <DIR>/docs/       the guides as PDF (docs/en, docs/fa)
#   <DIR>/backups/    pre-update dumps (+ state archives); auto/ = the scheduled backups
#   <DIR>/releases/   previous release files, history.log
#
# Options:
#   --dir DIR              deployment directory
#   --host IP|NAME         address for a generated TLS certificate (default: the first host IP)
#   --seed                 load seed/trading_db.dump (+ its ENCRYPTION_KEY) into a FRESH install
#   --yes, -y              do not ask questions (still refuses unsafe situations)
#   --rotate-db-password   replace the legacy Postgres password 'trading123' without asking (restarts backends)
#   --apply-resources      (re)compute CPU/RAM sizing for this host from docker/resources.conf (default: first install only)
#   --no-backup            skip the pre-update dump (not recommended)
#   --allow-image-change   accept changed postgres/redis/redpanda image tags
#   --skip-space-check     do not check free disk space
#   --skip-preflight       do not run preflight-check.sh (OS / Docker / ports / disk / kernel settings) first
#   --enable-hubd          write HUBD_URL=http://hubd:9300 in docker/.env (hubd, the Go daemon owning the MMTP sockets, is
#                          ALREADY on by default with an empty HUBD_URL; HUBD_URL=off keeps the sockets in the backends)
#   --keep-images N        application image versions to keep when pruning (default 3)
#   --keep-backups N       pre-update backups to keep (default 10)

set -Eeuo pipefail

SELF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BUNDLE_DIR="$SELF_DIR"
DIR_ARG=""; ASSUME_YES=0; DO_SEED=0; NO_BACKUP=0; ALLOW_IMG=0; ROTATE_DB=0; APPLY_RES=0; SKIP_SPACE=0; SKIP_PREFLIGHT=0; ENABLE_HUBD=0
TLS_HOST="${MS_HOST:-}"
KEEP_IMAGES="${MS_KEEP_IMAGES:-3}"; KEEP_BACKUPS="${MS_KEEP_BACKUPS:-10}"
HEALTH_TIMEOUT="${MS_HEALTH_TIMEOUT:-240}"
HEALTH_GRACE="${MS_HEALTH_GRACE:-180}"            # more time for services that are still starting (not failed) when HEALTH_TIMEOUT runs out
OPTIONAL_SERVICES="${MS_OPTIONAL_SERVICES:-guacd}" # not needed for the application to work (guacd: remote desktops only): never a reason to roll back
PGUSER_="${MS_PGUSER:-postgres}"; PGDB_="${MS_PGDB:-trading_db}"
PHASE="preflight"; LOG=""; DEPLOY_DIR=""; BACKUP_FILE=""; UNHEALTHY=""
BACKUP_UID=10001                                   # docker/backup/Dockerfile: adduser -u 10001

_out() { [ -n "$LOG" ] && printf '%s %s\n' "$(date -Is)" "$*" >> "$LOG" 2>/dev/null || true; }
say()  { printf '==> %s\n' "$*"; _out "== $*"; }
note() { printf '    %s\n' "$*"; _out "   $*"; }
warn() { printf '    !! %s\n' "$*" >&2; _out "   !! $*"; }
die()  { printf '!! %s\n' "$*" >&2; _out "!! $*"; exit 1; }
usage() { sed -n '2,/^set -E/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit 0; }
confirm() {  # confirm "question" -> 0 yes / 1 no ; --yes answers yes
    [ "$ASSUME_YES" = 1 ] && return 0
    local a; read -r -p "    $1 [y/N] " a || return 1
    [ "$a" = y ] || [ "$a" = Y ]
}
# env-file helpers: tolerate CRLF files (a .env edited on Windows) -- a stray \r in a password is a silent login failure
kv_get() { [ -f "$1" ] && { grep -E "^$2=" "$1" || true; } | tail -n1 | cut -d= -f2- | tr -d '\r' | sed -e 's/^"//' -e 's/"$//' || true; }
kv_set() {   # kv_set file KEY value   (value limited to a safe alphabet so sed/shell quoting can never matter)
    [[ "$3" =~ ^[A-Za-z0-9._=+/:-]+$ ]] || die "refusing to write an odd value for $2"
    if [ -f "$1" ] && grep -qE "^$2=" "$1"; then sed -i "s|^$2=.*|$2=$3|" "$1"
    else { [ -s "$1" ] && [ -n "$(tail -c1 "$1")" ] && echo; echo "$2=$3"; } >> "$1"; fi
}
normalize_env() {  # strip BOM and CR from an env file, in place (no-op if already clean)
    [ -f "$1" ] || return 0
    if grep -q $'\r' "$1" || [ "$(head -c3 "$1" | od -An -tx1 | tr -d ' ')" = efbbbf ]; then
        sed -i -e '1s/^\xEF\xBB\xBF//' -e 's/\r$//' "$1"; note "normalized line endings in ${1#"$DEPLOY_DIR"/}"
    fi
}

POS=()
while [ $# -gt 0 ]; do
    case "$1" in
        --dir) DIR_ARG="${2:?--dir needs a path}"; shift ;;
        --host) TLS_HOST="${2:?--host needs a value}"; shift ;;
        --seed) DO_SEED=1 ;;
        --yes|-y) ASSUME_YES=1 ;;
        --rotate-db-password) ROTATE_DB=1 ;;
        --apply-resources) APPLY_RES=1 ;;
        --no-backup) NO_BACKUP=1 ;;
        --allow-image-change) ALLOW_IMG=1 ;;
        --skip-space-check) SKIP_SPACE=1 ;;
        --skip-preflight) SKIP_PREFLIGHT=1 ;;
        --enable-hubd) ENABLE_HUBD=1 ;;
        --keep-images) KEEP_IMAGES="${2:?}"; shift ;;
        --keep-backups) KEEP_BACKUPS="${2:?}"; shift ;;
        -h|--help) usage ;;
        -*) die "unknown option $1 (see --help)" ;;
        *) POS+=("$1") ;;
    esac
    shift
done
# legacy call style: ./import-on-offline.sh <bundle-dir> [deploy-dir]
[ "${#POS[@]}" -ge 1 ] && [ -d "${POS[0]}" ] && BUNDLE_DIR="$(cd "${POS[0]}" && pwd)"
[ "${#POS[@]}" -ge 2 ] && [ -z "$DIR_ARG" ] && DIR_ARG="${POS[1]}"

on_error() {
    local rc=$? ; trap - ERR
    echo >&2; echo "!! Stopped in phase '$PHASE' (exit $rc)." >&2
    case "$PHASE" in
        switch|verify|admin)
            echo "   The new version may be partly started. To go back:  ${DEPLOY_DIR:-<dir>}/manage.sh rollback" >&2
            echo "   (the database was migrated forward; see 'manage.sh help' for restoring the pre-update dump)." >&2 ;;
        *)  echo "   Running services were NOT switched to the new version; your data is untouched." >&2
            [ -n "$BACKUP_FILE" ] && [ -f "$BACKUP_FILE" ] && echo "   Pre-update backup: $BACKUP_FILE" >&2
            echo "   Fix the cause above and run the same command again -- it is safe to re-run." >&2 ;;
    esac
    _out "!! stopped in phase '$PHASE' (exit $rc)"
    exit "$rc"
}
trap on_error ERR

# ------------------------------------------------------------ 1. preflight --
[ -f "$BUNDLE_DIR/release.env" ] && [ -d "$BUNDLE_DIR/files" ] || \
    die "$BUNDLE_DIR is not a release bundle (no release.env / files/). Run this script from inside the extracted bundle."
VERSION="$(kv_get "$BUNDLE_DIR/release.env" VERSION)"
[[ "$VERSION" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || die "bad VERSION in release.env"
FORMAT="$(kv_get "$BUNDLE_DIR/release.env" BUNDLE_FORMAT)"; FORMAT="${FORMAT:-1}"
[ "$FORMAT" -le 2 ] 2>/dev/null || die "this bundle has format $FORMAT, newer than this importer understands -- use the import-on-offline.sh from the bundle itself"
COMPOSE_REL="$(kv_get "$BUNDLE_DIR/release.env" COMPOSE_FILE)"; COMPOSE_REL="${COMPOSE_REL:-docker/docker-compose.yml}"
[ "$COMPOSE_REL" = "docker/docker-compose.yml" ] || die "unsupported compose location '$COMPOSE_REL' (expected docker/docker-compose.yml)"
PREREQ_HINT="On a raw Ubuntu 24.04 install Docker offline first: extract the marketsim-prereqs_* archive (built with export-prereqs.sh) and run  sudo ./install-prereqs.sh --user <your-login>  (see docs/en/1_Installation_and_Deployment_Guide_EN.pdf)."
command -v docker >/dev/null || die "docker not found. $PREREQ_HINT"
docker compose version >/dev/null 2>&1 || die "'docker compose' (v2) not available. $PREREQ_HINT"
docker info >/dev/null 2>&1 || die "cannot talk to the docker daemon (is it running? are you in the docker group?)"
for t in sha256sum openssl awk; do command -v "$t" >/dev/null || die "$t not found"; done

say "Release $VERSION  (built $(kv_get "$BUNDLE_DIR/release.env" BUILT_AT) on $(kv_get "$BUNDLE_DIR/release.env" BUILT_ON))"
if [ -f "$BUNDLE_DIR/SHA256SUMS" ]; then
    note "verifying bundle checksums ..."
    ( cd "$BUNDLE_DIR" && sha256sum -c --quiet SHA256SUMS ) || die "checksum mismatch -- the bundle was damaged in transfer. Copy it again."
    note "ok"
else
    warn "no SHA256SUMS in the bundle -- integrity not verified"
fi

PROJECT="$(grep -E '^name:' "$BUNDLE_DIR/files/$COMPOSE_REL" | head -n1 | awk '{print $2}' || true)"; PROJECT="${PROJECT:-marketsim}"
PG_VOL="${PROJECT}_postgres-data"
APP_REPO="$(grep -E '^marketsim-backend:' "$BUNDLE_DIR/images.required" | head -n1 | cut -d: -f1 || true)"; APP_REPO="${APP_REPO:-marketsim-backend}"

detect_existing_dir() {
    local c wd
    for c in marketsim-nginx marketsim-postgres marketsim-backend-1 marketsim-redis; do
        wd="$(docker inspect --format '{{ index .Config.Labels "com.docker.compose.project.working_dir" }}' "$c" 2>/dev/null || true)"
        if [ -n "$wd" ] && [ "$wd" != "<no value>" ]; then
            if [ "$(basename "$wd")" = "docker" ]; then dirname "$wd"; else warn "found the stack's compose folder at $wd (not named 'docker') -- not auto-using it" >&2; fi
            return 0
        fi
    done
}
DETECTED="$(detect_existing_dir || true)"
if   [ -n "$DIR_ARG" ];                then DEPLOY_DIR="$DIR_ARG"
elif [ -n "${MARKETSIM_HOME:-}" ];     then DEPLOY_DIR="$MARKETSIM_HOME"
elif [ -n "$DETECTED" ];               then DEPLOY_DIR="$DETECTED"
else                                        DEPLOY_DIR="$HOME/marketsim"; fi
mkdir -p "$DEPLOY_DIR"; DEPLOY_DIR="$(cd "$DEPLOY_DIR" && pwd)"
if [ -n "$DETECTED" ] && [ "$DETECTED" != "$DEPLOY_DIR" ]; then
    warn "an existing deployment lives in $DETECTED but you chose $DEPLOY_DIR."
    warn "Both would share the SAME docker volumes (project '$PROJECT'). Almost always you want the existing one."
    confirm "Deploy to $DEPLOY_DIR anyway?" || die "aborted -- re-run without --dir to update $DETECTED"
fi
[ "$BUNDLE_DIR" != "$DEPLOY_DIR" ] || die "run the importer from the extracted bundle, not from the deployment directory itself"
mkdir -p "$DEPLOY_DIR/releases"; LOG="$DEPLOY_DIR/releases/import.log"
if command -v flock >/dev/null; then
    exec 9> "$DEPLOY_DIR/.import.lock"
    flock -n 9 || die "another import-on-offline.sh is already running for $DEPLOY_DIR"
fi

if [ "$SKIP_PREFLIGHT" = 0 ] && [ -x "$BUNDLE_DIR/preflight-check.sh" ]; then
    say "Preflight (preflight-check.sh)"
    if ! "$BUNDLE_DIR/preflight-check.sh" --quiet --dir "$DEPLOY_DIR" | sed 's/^/    /'; then
        die "the server is not ready (see FAIL lines above). Fix them and re-run, or pass --skip-preflight if you know better."
    fi
fi

HAVE_VOL=0; docker volume inspect "$PG_VOL" >/dev/null 2>&1 && HAVE_VOL=1
if [ -f "$DEPLOY_DIR/docker/docker-compose.yml" ] || [ "$HAVE_VOL" = 1 ]; then MODE=update; else MODE=fresh; fi
# INSTALLED: a deployment has completed at least once here (as opposed to a first install that died half way)
INSTALLED=0
[ -f "$DEPLOY_DIR/.deployed-version" ] && INSTALLED=1
docker inspect marketsim-backend-1 >/dev/null 2>&1 && INSTALLED=1

DK="$DEPLOY_DIR/docker"
dc() { ( cd "$DK" && docker compose -f docker-compose.yml "$@" ); }

OLD_VERSION="$(kv_get "$DK/.env" APP_VERSION)"; [ -z "$OLD_VERSION" ] && [ -f "$DEPLOY_DIR/.deployed-version" ] && OLD_VERSION="$(cat "$DEPLOY_DIR/.deployed-version")"
[ "$MODE" = update ] && [ "$OLD_VERSION" = "$VERSION" ] && { warn "version $VERSION is already the deployed version"; confirm "Re-deploy it anyway?" || die "nothing to do"; }

if [ "$DO_SEED" = 1 ]; then
    [ -f "$BUNDLE_DIR/seed/trading_db.dump" ] && [ -f "$BUNDLE_DIR/seed/ENCRYPTION_KEY" ] || die "--seed given but the bundle has no seed/ (export with --with-data)"
    [ "$INSTALLED" = 0 ] || die "--seed is only for a fresh install: this server already ran a deployment and holds data. (To restore a dump deliberately: manage.sh restore <file>)"
fi

# disk space: docker save tars are uncompressed layers, so loading needs about as much as the images/ folder
if [ "$SKIP_SPACE" = 0 ] && ls "$BUNDLE_DIR"/images/*.tar >/dev/null 2>&1; then
    need_kb=$(( $(du -sk "$BUNDLE_DIR/images" | cut -f1) + 2097152 ))
    root="$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || true)"; [ -d "$root" ] || root="/var/lib/docker"
    [ -d "$root" ] || root="$DEPLOY_DIR"
    free_kb="$(df -Pk "$root" 2>/dev/null | awk 'NR==2{print $4}')"
    if [ -n "$free_kb" ] && [ "$free_kb" -lt "$need_kb" ]; then
        die "not enough free space for the images: need ~$((need_kb / 1048576)) GB free under $root, have $((free_kb / 1048576)) GB. Free some space (docker image prune, old bundles) or pass --skip-space-check."
    fi
fi

echo
say "Plan"
note "mode:        $MODE   (project '$PROJECT')"
note "deploy dir:  $DEPLOY_DIR"
note "version:     ${OLD_VERSION:-<none>}  ->  $VERSION"
note "bundle has:  images=$(ls "$BUNDLE_DIR"/images/*.tar 2>/dev/null | wc -l) state=$([ -d "$BUNDLE_DIR/state" ] && echo yes || echo no) seed=$([ -d "$BUNDLE_DIR/seed" ] && echo yes || echo no)$([ "$DO_SEED" = 1 ] && echo ' (will be loaded)')"
note "data volumes are never removed or overwritten by this script."
confirm "Proceed?" || die "aborted"
_out "---- import of $VERSION ($MODE) started"

# ----------------------------------------------------------- 2. images ------
PHASE="load-images"
say "Loading images"
# Remember the image the running app uses so it stays addressable (rollback target),
# even on a legacy deployment that only ever had the 'latest' tag.
OLD_IMG_ID="$(docker inspect --format '{{.Image}}' marketsim-backend-1 2>/dev/null || true)"
if [ -n "$OLD_IMG_ID" ]; then
    [ -z "$OLD_VERSION" ] && OLD_VERSION="legacy-$(echo "${OLD_IMG_ID#sha256:}" | cut -c1-12)"
    docker tag "$OLD_IMG_ID" "$APP_REPO:$OLD_VERSION" 2>/dev/null || true
fi
shopt -s nullglob
for t in "$BUNDLE_DIR"/images/*.tar; do note "docker load $(basename "$t")"; docker load -i "$t" >/dev/null; done
shopt -u nullglob
MISSING=""
while read -r img; do
    [ -z "$img" ] && continue
    docker image inspect "$img" >/dev/null 2>&1 || MISSING="$MISSING $img"
done < "$BUNDLE_DIR/images.required"
if [ -n "$MISSING" ]; then
    warn "images this release needs are not on the server:"; for m in $MISSING; do warn "  $m"; done
    die "export a bundle with --full-images (or --first-install) and import that one first."
fi
note "all required images present"

# Third-party image tags changing underneath existing data deserves a conscious yes.
if [ "$MODE" = update ] && [ "$ALLOW_IMG" = 0 ]; then
    for c in marketsim-postgres marketsim-redis redpanda; do
        run_img="$(docker inspect --format '{{.Config.Image}}' "$c" 2>/dev/null || true)"; [ -z "$run_img" ] && continue
        repo="${run_img%:*}"; new_img="$(grep -E "^${repo//./\\.}:" "$BUNDLE_DIR/images.required" | head -n1 || true)"
        if [ -n "$new_img" ] && [ "$new_img" != "$run_img" ]; then
            warn "$c: image changes  $run_img  ->  $new_img"
            warn "an image change under existing data (especially a postgres major version) can make the volume unreadable."
            confirm "Accept this image change?" || die "aborted. Re-export with the old pin, or use --allow-image-change if you have checked the release notes."
        fi
    done
fi

# --------------------------------------------------- 3. release files -------
PHASE="stage"
say "Laying down release files in $DEPLOY_DIR"
mkdir -p "$DEPLOY_DIR"/{docker,backend,backups,releases,docs}
svc_for() { case "$1" in
    docker/nginx.conf|docker/nginx-akhq-claims-auth.sh) echo nginx ;;
    docker/akhq/*) echo akhq ;;
    docker/monitoring/prometheus/*) echo prometheus ;;
    docker/monitoring/grafana/*) echo grafana ;;
esac; }
if [ "$MODE" = update ] && [ -n "$OLD_VERSION" ]; then
    SAVE_DIR="$DEPLOY_DIR/releases/$OLD_VERSION/files"
    if [ ! -d "$SAVE_DIR" ]; then
        mkdir -p "$SAVE_DIR"
        while IFS= read -r -d '' src; do
            rel="${src#"$BUNDLE_DIR/files/"}"
            if [ -f "$DEPLOY_DIR/$rel" ]; then install -D -p -m 644 "$DEPLOY_DIR/$rel" "$SAVE_DIR/$rel"; fi
        done < <(find "$BUNDLE_DIR/files" -type f ! -path "$BUNDLE_DIR/files/docs/*" -print0)
        note "previous release files saved under releases/$OLD_VERSION/files"
    fi
fi
CHANGED_SERVICES=""
while IFS= read -r -d '' src; do
    rel="${src#"$BUNDLE_DIR/files/"}"
    dst="$DEPLOY_DIR/$rel"; mode=644; case "$rel" in *.sh) mode=755;; esac
    if [ -f "$dst" ] && ! cmp -s "$src" "$dst"; then
        s="$(svc_for "$rel")"
        if [ -n "$s" ]; then
            case " $CHANGED_SERVICES " in *" $s "*) ;; *) CHANGED_SERVICES="$CHANGED_SERVICES $s" ;; esac
        fi
    fi
    install -D -m "$mode" "$src" "$dst"
done < <(find "$BUNDLE_DIR/files" -type f -print0)
# defaults: only where the server has no copy (after that the server's copy is the truth)
if [ -d "$BUNDLE_DIR/defaults" ]; then
    while IFS= read -r -d '' src; do
        rel="${src#"$BUNDLE_DIR/defaults/"}"; dst="$DEPLOY_DIR/$rel"
        [ -e "$dst" ] || { install -D -m 644 "$src" "$dst"; note "default $rel (first install)"; }
    done < <(find "$BUNDLE_DIR/defaults" -type f -print0)
fi
# backend count: sized for THIS server (cores / RAM) by the policy SLOTS=auto|N|keep in docker/.env. Without this an update would
# put back the shipped count. A changed count also changes nginx.conf and prometheus.yml, which are bind-mounted -> recreate them.
if command -v python3 >/dev/null 2>&1; then
    _slots_out="$(cd "$DK" && python3 slotsctl.py sync 2>&1)" || { warn "slots sync failed: $_slots_out"; _slots_out=""; }
    [ -n "$_slots_out" ] && note "$_slots_out"
    case "$_slots_out" in *" -> "*) CHANGED_SERVICES="$CHANGED_SERVICES nginx prometheus" ;; esac
else
    warn "python3 not found: the backend count stays as shipped (4). Install python3 and run ./manage.sh slots sync"
fi
install -m 755 "$BUNDLE_DIR/manage.sh" "$DEPLOY_DIR/manage.sh"
[ -f "$BUNDLE_DIR/preflight-check.sh" ] && install -m 755 "$BUNDLE_DIR/preflight-check.sh" "$DEPLOY_DIR/preflight-check.sh"
mkdir -p "$DEPLOY_DIR/releases/$VERSION"; cp -p "$BUNDLE_DIR/release.env" "$DEPLOY_DIR/releases/$VERSION/release.env"
if [ -f "$DK/docker-compose.override.yml" ]; then
    mv -f "$DK/docker-compose.override.yml" "$DK/docker-compose.override.yml.disabled"
    warn "docker/docker-compose.override.yml (dev-only code mounts) was moved to .disabled: it would replace the code baked into the images with empty folders."
fi
note "ok"

# ------------------------------------------------------- 4. server state ----
PHASE="state"
say "Server state (installed only where missing -- existing files are never overwritten)"
if [ -d "$BUNDLE_DIR/state" ]; then
    while IFS= read -r -d '' src; do
        rel="${src#"$BUNDLE_DIR/state/"}"; dst="$DEPLOY_DIR/$rel"
        if [ -e "$dst" ]; then note "keep    $rel (server copy exists)"
        else install -D -m 600 "$src" "$dst"; note "install $rel (from bundle)"; fi
    done < <(find "$BUNDLE_DIR/state" -type f -print0)
fi
fix_cert_perms() {
    [ -d "$DK/certs" ] || return 0
    chmod 755 "$DK/certs"; chmod 644 "$DK"/certs/*.crt 2>/dev/null || true
    if [ "$(id -u)" = 0 ]; then chmod 600 "$DK"/certs/*.key 2>/dev/null || true
    else
        # nginx runs with cap_drop ALL: its root has no DAC_OVERRIDE, so it can only read a key that is
        # world-readable when the file is owned by a non-root host user. docker/ (host side) stays closed.
        chmod 644 "$DK/certs/server.key" 2>/dev/null || true; chmod 600 "$DK/certs/ca.key" 2>/dev/null || true
        chmod 750 "$DK"
    fi
}
normalize_env "$DK/.env"; normalize_env "$DEPLOY_DIR/backend/.env"

if [ ! -f "$DK/.env" ]; then
    [ "$HAVE_VOL" = 1 ] && [ "$INSTALLED" = 1 ] && die "docker/.env is missing but this server already has data. A NEW ENCRYPTION_KEY would make stored hub/DB credentials undecryptable. Restore the original docker/.env (see $DEPLOY_DIR/backups/state-*.tar.gz or your secretsctl.sh backup) and re-run."
    note "no docker/.env yet -- bootstrap-secrets.sh will generate every secret on this server"
fi
if [ ! -f "$DEPLOY_DIR/backend/.env" ]; then
    note "creating backend/.env (non-secret application tuning; defaults are fine)"
    cat > "$DEPLOY_DIR/backend/.env" <<'EOF'
# backend/.env -- optional, NON-SECRET tuning for the backend containers.
# Passwords, the encryption key and tokens are NOT read from here: they come from docker/.env via Docker secrets.
# Values that docker-compose.yml sets explicitly (DATABASE_URL, REDIS_URL, ENVIRONMENT, KAFKA_BOOTSTRAP_SERVERS,
# MMTP_RESPONSE_CONCURRENCY, ...) win over this file. Examples (defaults shown, uncomment to change):
#ORACLE_INSTANT_CLIENT_DIR=/opt/oracle/instantclient
EOF
fi
chmod 600 "$DEPLOY_DIR/backend/.env"

if [ ! -f "$DK/certs/server.crt" ] || [ ! -f "$DK/certs/server.key" ]; then
    h="${TLS_HOST:-$(hostname -I 2>/dev/null | awk '{print $1}')}"; h="${h:-localhost}"
    note "no TLS certificate yet -- generating a self-signed one for: $h (+ localhost)"
    confirm "Use '$h' as the certificate address? (re-run with --host to change)" || die "aborted -- pass --host <ip-or-name>"
    ( cd "$DK" && ./generate_certs.sh "$h" >/dev/null )
    note "certificate created: import docker/certs/ca.crt into browsers for a clean padlock"
fi
fix_cert_perms

# secrets: every missing password/token is generated HERE; nothing existing is overwritten; docker/secrets/ is rendered
say "Secrets (docker/.env -> docker/secrets/)"
( cd "$DK" && ./bootstrap-secrets.sh ) || die "could not prepare docker/.env (see above)"
chmod 600 "$DK/.env"

# optional compose profiles the bundle was built with (e.g. cadvisor), recorded in release.env
REL_PROFILES="$(kv_get "$BUNDLE_DIR/release.env" PROFILES)"
if [ -n "$REL_PROFILES" ] && [ -z "$(kv_get "$DK/.env" COMPOSE_PROFILES)" ]; then
    kv_set "$DK/.env" COMPOSE_PROFILES "$REL_PROFILES"; note "enabled compose profile(s): $REL_PROFILES (their images are in this bundle)"
fi
# hubd (Go daemon owning the MMTP sockets) is on by default (empty HUBD_URL); HUBD_URL=off in docker/.env turns it off
if [ "$ENABLE_HUBD" = 1 ]; then
    kv_set "$DK/.env" HUBD_URL "http://hubd:9300"; note "hubd enabled (HUBD_URL=http://hubd:9300); hubd -> respd push is on by default"
elif [ -z "$(kv_get "$DK/.env" HUBD_URL)" ]; then
    note "hubd owns the hub sockets (default; new sessions fall back to the backends while it is down). HUBD_URL=off in docker/.env turns it off"
fi

# first install: size the containers for THIS machine (the compose defaults are generic)
if [ "$INSTALLED" = 0 ] || [ "$APPLY_RES" = 1 ]; then
    if [ -f "$DK/resources.conf" ]; then
        say "Resource sizing for this host (docker/resources.conf)"
        ( cd "$DK" && NO_RECREATE=1 ./resourcectl.sh apply ) | sed 's/^/    /'
        note "review with: docker/resourcectl.sh show   -- edit docker/resources.conf and run 'resourcectl.sh apply' to change"
    fi
elif ! grep -q '^# BEGIN resourcectl' "$DK/.env"; then
    note "this server has no resource sizing block yet: review with docker/resourcectl.sh plan (apply: ./import-on-offline.sh --apply-resources, or docker/resourcectl.sh apply)"
fi

# the scheduled-backup container runs as uid $BACKUP_UID and must be able to write backups/auto
prepare_backup_dir() {
    mkdir -p "$DEPLOY_DIR/backups/auto"
    # Both directories may already belong to the backup container's user (uid $BACKUP_UID) from an earlier install; then we are not the
    # owner and chmod fails with "Operation not permitted". That is harmless (the modes were set when they were created), so it must never stop an update.
    chmod 711 "$DEPLOY_DIR/backups" 2>/dev/null || true        # traversable for the container user; pre-update dumps inside are 600
    local img; img="$(grep -E '^marketsim-backup:' "$BUNDLE_DIR/images.required" | head -n1 || true)"
    if [ -n "$img" ]; then
        chmod 700 "$DEPLOY_DIR/backups/auto" 2>/dev/null || true   # while we still own it; the container user takes it over next
        if ! docker run --rm --network none --user 0:0 --cap-drop ALL --cap-add CHOWN --entrypoint chown \
                -v "$DEPLOY_DIR/backups/auto:/backups/auto" "$img" "$BACKUP_UID:$BACKUP_UID" /backups/auto >/dev/null 2>&1; then
            warn "could not hand backups/auto to the backup container (uid $BACKUP_UID); the scheduled backups may fail: run  sudo chown $BACKUP_UID:$BACKUP_UID $DEPLOY_DIR/backups/auto"
        fi
    fi
}
prepare_backup_dir

# ------------------------------------------------------- 5. data layer ------
PHASE="data-layer"
wait_healthy() {  # wait_healthy <seconds> <svc...>  : all listed services (or all, if none) healthy/running
    local limit="$1"; shift; local deadline=$((SECONDS + limit)) bad id st svc seen want s
    want="$*"; [ $# -eq 0 ] && want="$(dc config --services | tr '\n' ' ')"
    while :; do
        bad=""; seen=" "
        while read -r id; do
            [ -z "$id" ] && continue
            svc="$(docker inspect --format '{{ index .Config.Labels "com.docker.compose.service" }}' "$id")"
            case " $want " in *" $svc "*) ;; *) continue;; esac
            st="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$id")"
            seen="$seen$svc "
            case "$st" in
                healthy|running) ;;
                exited)   # a ONE-SHOT job (e.g. spool-init) ends 'exited'; that is success only with exit code 0
                    [ "$(docker inspect --format '{{.State.ExitCode}}' "$id")" = 0 ] || bad="$bad $svc(exited-failed)" ;;
                *) bad="$bad $svc($st)";;
            esac
        done < <(dc ps -a -q)
        for s in $want; do case "$seen" in *" $s "*) ;; *) bad="$bad $s(absent)";; esac; done
        [ -z "$bad" ] && return 0
        if [ "$SECONDS" -ge "$deadline" ]; then UNHEALTHY="$bad"; return 1; fi
        # every 30 s, say what is still being waited for, so a slow start is not mistaken for a hang
        if [ $(( (deadline - SECONDS) % 30 )) -lt 3 ] && [ "$((deadline - SECONDS))" -lt "$limit" ]; then note "still waiting for:$bad"; fi
        sleep 3
    done
}
psql_q() { dc exec -T postgres psql -U "$PGUSER_" -d "$PGDB_" -tAc "$1" | tr -d '[:space:]'; }

say "Data layer (postgres, redis, redpanda)"
dc up -d --no-build --pull never postgres redis redpanda
wait_healthy 120 postgres redis redpanda || die "data layer not healthy:$UNHEALTHY  (docker compose -f $DK/docker-compose.yml logs --tail 50)"
note "healthy"

# ------------------------------------------------------- 6. backup ----------
PHASE="backup"
if [ "$MODE" = update ] && [ "$NO_BACKUP" = 0 ] && [ "$HAVE_VOL" = 1 ]; then
    say "Pre-update backup"
    ts="$(date +%Y%m%d-%H%M%S)"; BACKUP_FILE="$DEPLOY_DIR/backups/pre-${VERSION}_${ts}.dump"
    dc exec -T postgres pg_dump -U "$PGUSER_" -Fc "$PGDB_" > "$BACKUP_FILE.part"
    [ -s "$BACKUP_FILE.part" ] || die "pg_dump produced an empty file"
    dc exec -T postgres pg_restore -l < "$BACKUP_FILE.part" >/dev/null || die "the dump is not readable by pg_restore"
    mv "$BACKUP_FILE.part" "$BACKUP_FILE"; chmod 600 "$BACKUP_FILE"
    ( cd "$DEPLOY_DIR" && tar czf "backups/state-${ts}.tar.gz" docker/.env backend/.env docker/certs 2>/dev/null ) || true
    chmod 600 "$DEPLOY_DIR/backups/state-${ts}.tar.gz" 2>/dev/null || true
    note "$BACKUP_FILE ($(du -h "$BACKUP_FILE" | cut -f1)) -- verified readable"
    ls -1t "$DEPLOY_DIR"/backups/pre-*.dump 2>/dev/null | tail -n +"$((KEEP_BACKUPS + 1))" | xargs -r rm -f --
    ls -1t "$DEPLOY_DIR"/backups/state-*.tar.gz 2>/dev/null | tail -n +"$((KEEP_BACKUPS + 1))" | xargs -r rm -f --
elif [ "$NO_BACKUP" = 1 ]; then warn "backup skipped (--no-backup)"
else note "fresh install -- nothing to back up"; fi

# ------------------------------------------------------- 7. seed + migrate --
PHASE="migrate"
if [ "$DO_SEED" = 1 ]; then
    say "Seeding the database from the bundle"
    n="$(psql_q "SELECT count(*) FROM users" || true)"
    [[ "$n" =~ ^[0-9]+$ ]] || die "cannot read the users table of the fresh database -- is the schema in place?"
    [ "$n" = 0 ] || die "the database already has $n user(s): refusing to overwrite it with the seed. (To restore a dump deliberately: manage.sh restore <file>)"
    # The dump's stored hub/DB credentials are encrypted with the dev machine's key: the server must use that key.
    seed_key="$(tr -d '\r\n[:space:]' < "$BUNDLE_DIR/seed/ENCRYPTION_KEY")"
    [[ "$seed_key" =~ ^[A-Za-z0-9_-]{43}=$ ]] || die "seed/ENCRYPTION_KEY is not a valid Fernet key"
    if [ "$(kv_get "$DK/.env" ENCRYPTION_KEY)" != "$seed_key" ]; then
        cp -p "$DK/.env" "$DK/.env.pre-seed-$(date +%Y%m%d-%H%M%S)"
        kv_set "$DK/.env" ENCRYPTION_KEY "$seed_key"
        ( cd "$DK" && ./secretsctl.sh render >/dev/null )
        note "docker/.env now uses the ENCRYPTION_KEY that belongs to the seed data (the generated one was unused: no backend has run yet)"
    fi
    dc exec -T postgres pg_restore -U "$PGUSER_" -d "$PGDB_" --clean --if-exists --no-owner < "$BUNDLE_DIR/seed/trading_db.dump" \
        || warn "pg_restore reported warnings (normal for --clean on an initialised database); verifying ..."
    n="$(psql_q "SELECT count(*) FROM users" || true)"
    [[ "$n" =~ ^[0-9]+$ ]] && [ "$n" -ge 1 ] || die "seed verification failed: the users table is empty or unreadable after the restore"
    note "seed loaded ($n users)"
fi
say "Database migrations (new image $VERSION)"
BACKEND_SVC="$(APP_VERSION="$VERSION" dc config --services | grep -E '^backend' | sort | head -n1)"
[ -n "$BACKEND_SVC" ] || die "no backend service in the compose file"
# Smoke test of the new image.  The container's own error is kept: "could not start" (disk full, missing secret, ...) is a very
# different problem from "started, but its Python packages are missing", and must not be reported as the second one.
if ! SMOKE_OUT="$(APP_VERSION="$VERSION" dc run --rm --no-deps -T --entrypoint python "$BACKEND_SVC" -c "import asyncpg" 2>&1)"; then
    if printf '%s' "$SMOKE_OUT" | grep -q "No module named"; then
        printf '!! %s\n' "the backend image $VERSION has no Python packages (asyncpg is missing) -- the bundle was built from a broken image. Rebuild it on the online machine with the fixed export-for-offline.sh (it now refuses to bundle such an image)." >&2; _out "!! backend image has no Python packages (asyncpg is missing)"
    else
        printf '!! %s\n' "could not run a test container from the new backend image $VERSION. The image itself may be fine; docker said:" >&2
        printf '%s\n' "$SMOKE_OUT" | tail -n 15 | sed 's/^/     /' >&2
        printf '!! %s\n' "Check free disk space (df -h /var/lib/docker; docker system df), then 'docker run --rm --entrypoint python marketsim-backend:$VERSION -c \"import asyncpg; print(1)\"'. Old releases can be removed with: $DEPLOY_DIR/manage.sh prune" >&2
        _out "!! could not start a test container from the backend image (see above)"
    fi
    false
fi
APP_VERSION="$VERSION" dc run --rm --no-deps -T -v "$DEPLOY_DIR/backend/schema.sql:/opt/scripts/schema.sql:ro" \
    "$BACKEND_SVC" python3 /opt/scripts/migrate.py

# ------------------------------------------------------- 8. switch ----------
PHASE="switch"
say "Switching to $VERSION"
kv_set "$DK/.env" APP_VERSION "$VERSION"
dc up -d --no-build --pull never --remove-orphans
if [ -n "$CHANGED_SERVICES" ]; then
    note "config files changed -> recreating:$CHANGED_SERVICES"
    # shellcheck disable=SC2086  # intentional word-splitting: one argument per service
    dc up -d --no-build --pull never --force-recreate --no-deps $CHANGED_SERVICES
fi

PHASE="verify"
# the application's services decide success; the optional ones (guacd) are waited for afterwards and can only warn
CORE_SERVICES=""; OPT_PRESENT=""
for s_ in $(dc config --services); do
    case " $OPTIONAL_SERVICES " in *" $s_ "*) OPT_PRESENT="$OPT_PRESENT $s_";; *) CORE_SERVICES="$CORE_SERVICES $s_";; esac
done
still_starting() {  # every entry of $UNHEALTHY is still on its way up (health "starting", created, restarting), none has failed
    local x; [ -n "$UNHEALTHY" ] || return 1
    for x in $UNHEALTHY; do case "$x" in *"(starting)"|*"(created)"|*"(restarting)") ;; *) return 1;; esac; done
}
say "Waiting for all services to be healthy (up to ${HEALTH_TIMEOUT}s)"
UNHEALTHY=""
HEALTH_OK=1
# shellcheck disable=SC2086  # one argument per service name
if ! wait_healthy "$HEALTH_TIMEOUT" $CORE_SERVICES; then
    HEALTH_OK=0
    if still_starting; then
        note "still starting after ${HEALTH_TIMEOUT}s:$UNHEALTHY -- waiting up to ${HEALTH_GRACE}s more"
        UNHEALTHY=""
        # shellcheck disable=SC2086
        wait_healthy "$HEALTH_GRACE" $CORE_SERVICES && HEALTH_OK=1
    fi
fi
if [ "$HEALTH_OK" != 1 ]; then
    warn "not healthy after ${HEALTH_TIMEOUT}s:$UNHEALTHY"
    # shellcheck disable=SC2046  # intentional word-splitting: one argument per service name
    dc logs --tail 25 $(echo "$UNHEALTHY" | sed 's/([^)]*)//g') 2>&1 | sed 's/^/      /' || true
    if [ -n "$OLD_VERSION" ] && confirm "Roll back to $OLD_VERSION now?"; then
        "$DEPLOY_DIR/manage.sh" rollback "$OLD_VERSION" && exit 1
    fi
    die "deploy did not become healthy; roll back with: $DEPLOY_DIR/manage.sh rollback"
fi
note "all services healthy"
if [ -n "$OPT_PRESENT" ]; then
    UNHEALTHY=""
    # shellcheck disable=SC2086
    if wait_healthy "$HEALTH_GRACE" $OPT_PRESENT; then note "optional services up:$OPT_PRESENT"
    else warn "not up yet:$UNHEALTHY -- the application works without it (remote desktops wait for it). Check: $DEPLOY_DIR/manage.sh logs${OPT_PRESENT}"; fi
fi
if command -v curl >/dev/null; then
    code="$(curl -ks -o /dev/null -w '%{http_code}' --max-time 10 https://127.0.0.1/health 2>/dev/null || true)"
    note "https://127.0.0.1/health -> HTTP ${code:-no-answer}"
fi

# ------------------------------------------------------- 9. admin + secrets --
PHASE="admin"
ADMIN_NOTE=""
n_admin="$(psql_q "SELECT count(*) FROM users WHERE role='admin'" || true)"
if [[ "$n_admin" =~ ^[0-9]+$ ]] && [ "$n_admin" = 0 ]; then
    say "No admin login exists yet"
    if [ "$ASSUME_YES" = 0 ] && [ -t 0 ] && [ -t 1 ] && confirm "Create the 'admin' account now? (you will type its password here)"; then
        if dc exec "$BACKEND_SVC" python3 /opt/scripts/reset_admin_password.py; then
            ADMIN_NOTE="log in as admin with the password you just typed"
        else
            ADMIN_NOTE="the admin account was NOT created: run  $DEPLOY_DIR/manage.sh reset-admin"
        fi
    else
        ADMIN_NOTE="no admin exists: create one with  $DEPLOY_DIR/manage.sh reset-admin  (you type the password; there is no default)"
    fi
fi

PHASE="finish"
say "Secrets check"
if ! ( cd "$DK" && ./secretsctl.sh check ) 2>&1 | sed 's/^/    /'; then warn "secrets check reported problems (above)"; fi
if [ "$(kv_get "$DK/.env" POSTGRES_PASSWORD)" = trading123 ]; then
    warn "the database still uses the legacy password 'trading123' (an old volume keeps the password it was created with)."
    if [ "$ROTATE_DB" = 1 ] || { [ "$ASSUME_YES" = 0 ] && confirm "Rotate it now? (backends restart, users must log in again)"; }; then
        ( cd "$DK" && ./rotate-db-password.sh --yes ) | sed 's/^/    /'
        wait_healthy "$HEALTH_TIMEOUT" || warn "services not healthy after the password rotation:$UNHEALTHY"
    else
        warn "rotate it soon:  $DK/rotate-db-password.sh   (or re-run with --rotate-db-password)"
    fi
fi

# ------------------------------------------------------- 10. record + prune --
[ -n "$OLD_VERSION" ] && [ "$OLD_VERSION" != "$VERSION" ] && echo "$OLD_VERSION" > "$DEPLOY_DIR/.previous-version"
echo "$VERSION" > "$DEPLOY_DIR/.deployed-version"
echo "$(date -Is)|$VERSION|$MODE|from=${OLD_VERSION:-none}|backup=${BACKUP_FILE##*/}" >> "$DEPLOY_DIR/releases/history.log"
"$DEPLOY_DIR/manage.sh" prune --keep "$KEEP_IMAGES" --quiet || true

HOST_SHOWN="${TLS_HOST:-$(hostname -I 2>/dev/null | awk '{print $1}')}"
echo
say "Done: $VERSION is live ($MODE)."
note "open:         https://${HOST_SHOWN:-<server>}/        (Grafana: /grafana/, Kafka UI: via the dashboard's 'Open Redpanda' button)"
[ -n "$ADMIN_NOTE" ] && note "first login:  $ADMIN_NOTE"
note "operate it:   $DEPLOY_DIR/manage.sh help      (status, logs, backup, rollback, reset-admin, ...)"
note "guides:       $DEPLOY_DIR/docs/en (English), $DEPLOY_DIR/docs/fa (Persian)"
note "or by hand:   cd $DK && docker compose up -d | down | restart <svc>      (never add -v to down)"
[ -n "$BACKUP_FILE" ] && note "backup:       $BACKUP_FILE"
if [ "$INSTALLED" = 0 ]; then
    echo
    warn "BACK UP the secrets NOW, to somewhere that is not this server:"
    warn "    $DK/secretsctl.sh backup /safe/place/marketsim-secrets.enc"
    warn "ENCRYPTION_KEY cannot be regenerated: without it the hub/DB credentials stored in the database are unreadable."
fi
note "this bundle directory can now be deleted:  rm -rf '$BUNDLE_DIR' (and the .tar.gz)"
