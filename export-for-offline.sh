#!/usr/bin/env bash
# export-for-offline.sh -- run on the ONLINE machine, from the project root
# (the directory that contains docker/docker-compose.yml).
#
# Produces ONE file, offline-bundle_<version>.tar.gz (+ a .sha256 next to it), that the
# import-on-offline.sh shipped inside it installs -- or UPDATES -- on the offline server.
#
#   ./export-for-offline.sh                      UPDATE bundle   (small: the 5 application images + release files)
#   ./export-for-offline.sh --full-images        + every third-party image (first install, or a pinned version changed)
#   ./export-for-offline.sh --first-install      same as --full-images (spelled out for readability)
#   ./export-for-offline.sh --first-install --with-data
#                                                + a pg_dump of THIS machine's database and the ENCRYPTION_KEY it
#                                                  needs, to seed a brand-new server with your users/configs
#
# WHAT A BUNDLE CONTAINS
#   images/         docker save of the images (always the application images; third-party only with --full-images)
#   files/          "release files": compose, nginx.conf, monitoring configs, helper scripts, docs, schema.sql.
#                   The importer overwrites these on every update (the old copies are kept for rollback).
#   defaults/       files the importer installs only if the server has none (docker/resources.conf)
#   seed/           (--with-data only) trading_db.dump + ENCRYPTION_KEY
#   state/          (--with-state only) docker/certs and backend/.env
#   import-on-offline.sh, manage.sh, release.env, images.required, SHA256SUMS
#
# SECRETS: a normal bundle contains NONE. The server generates its own passwords, tokens and
# encryption key the first time (docker/bootstrap-secrets.sh) and keeps them forever. The only secrets
# that can travel are the ones you ask for explicitly:
#   --with-data   ships ENCRYPTION_KEY (stored hub/DB credentials in the dump are encrypted with it)
#   --with-state  ships docker/certs (TLS private key!) and backend/.env (secret-looking keys removed)
# Such a bundle is written with mode 600 -- treat it like a password file and delete it after the install.
# docker/.env itself (database/redis/grafana passwords, tokens) NEVER leaves this machine.
#
# Options:
#   --version V        tag for this release (default: <date>-<time>[-g<gitsha>][-dirty])
#   --full-images      include third-party images
#   --first-install    = --full-images
#   --with-data        include a fresh pg_dump + ENCRYPTION_KEY (the dev stack must be running)
#   --with-state       include docker/certs and backend/.env
#   --skip-build       do not run `docker compose build` (images tagged <version> must already exist)
#   --out DIR          where to write the bundle (default: the project root)
#   -h, --help
#
# Environment:
#   COMPOSE_FILE=docker/docker-compose.yml   compose file, relative to the project root
#   COMPOSE_PROFILES=cadvisor                also ship the opt-in cAdvisor image (set CADVISOR_IMAGE if gcr.io is blocked)
#   SKIP_NET_CHECK=1                         do not run docker/net-doctor.sh before building
#   DEBIAN_MIRRORS=https://m/debian,...      mirrors docker/fetch-debs.py tries first (OS packages; apt inside a build often cannot reach deb.debian.org)
#   USE_WHEELHOUSE=1                         force the wheelhouse build (python packages downloaded by the host, not by docker build)
#   PIP_INDEX_URL=https://mirror/simple      package index for docker/fetch-wheels.py (and pip)
#   PIP_EXTRA_ARGS="--trusted-host pypi.org --trusted-host files.pythonhosted.org"   build behind a TLS-intercepting proxy
#                                            (read from docker/.env too, like every compose variable)
#   FRONTEND_DIR=frontend-src                where the frontend project lives
#   SKIP_FRONTEND_BUILD=1                    trust the existing frontend-src/dist
#   EXTRA_RELEASE_FILES="path ..."           more project-relative files/dirs that are release-managed
#   ALLOW_UNSHIPPED=1                        only warn (do not fail) when compose reads a host path that is not shipped
#   KEEP_PARTIAL=1                           keep the half-built bundle directory when the export fails
#   MS_PGUSER / MS_PGDB                      postgres user / database for --with-data (postgres / trading_db)

set -Eeuo pipefail

BUNDLE_FORMAT=2
COMPOSE_FILE="${COMPOSE_FILE:-docker/docker-compose.yml}"
FRONTEND_DIR="${FRONTEND_DIR:-frontend-src}"
PGUSER_="${MS_PGUSER:-postgres}"
PGDB_="${MS_PGDB:-trading_db}"
FULL_IMAGES=0; WITH_STATE=0; WITH_DATA=0; SKIP_BUILD=0; VERSION=""; OUT_BASE=""

# Overwritten by the importer on every update (files or whole directories, relative to the project root).
RELEASE_PATHS=(
    docker/docker-compose.yml
    docker/docker-compose.debug.yml
    docker/nginx.conf
    docker/nginx-akhq-claims-auth.sh
    docker/generate_certs.sh
    docker/bootstrap-secrets.sh
    docker/secretsctl.sh
    docker/resourcectl.sh
    docker/rotate-db-password.sh
    docker/.env.example
    docker/ca/README.md
    docker/net-doctor.sh
    docker/fetch-wheels.py
    docker/lock-requirements.sh
    docker/drctl.sh
    docker/replica
    docker/envctl.sh
    docker/slotsctl.py
    docker/akhq
    docker/monitoring
    backend/schema.sql
)
# Documentation travels with the bundle so the offline server has it: the six guides as PDF, English and Persian
# (installed under <DIR>/docs/en and <DIR>/docs/fa; the .docx sources stay in the repository).
DOC_FILES=(docs/en/*_EN.pdf docs/fa/*_FA.pdf)
# Installed on the server only if it has no copy (after that the server's copy is the truth).
DEFAULT_PATHS=(docker/resources.conf)
# Created/owned by the server; compose reads them but they must never be shipped from here.
SERVER_OWNED=(docker/.env docker/secrets docker/certs backend/.env backups)

die()  { echo "!! $*" >&2; exit 1; }
note() { printf '    %s\n' "$*"; }
usage() { sed -n '2,/^set -E/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit 0; }
dc()   { docker compose -f "$COMPOSE_FILE" "$@"; }
# value of KEY in an env file; strips CR (Windows editors), BOM, surrounding quotes
env_val() { [ -f "$1" ] || return 0; { grep -E "^$2=" "$1" || true; } | tail -n1 | cut -d= -f2- | tr -d '\r' | sed -e 's/^"//' -e 's/"$//'; }

while [ $# -gt 0 ]; do
    case "$1" in
        --full-images|--first-install) FULL_IMAGES=1 ;;
        --with-state)  WITH_STATE=1 ;;
        --with-data)   WITH_DATA=1 ;;
        --skip-build)  SKIP_BUILD=1 ;;
        --version)     VERSION="${2:?--version needs a value}"; shift ;;
        --out)         OUT_BASE="${2:?--out needs a directory}"; shift ;;
        -h|--help)     usage ;;
        *) die "unknown option: $1 (see --help)" ;;
    esac
    shift
done

[ -f "$COMPOSE_FILE" ] || die "$COMPOSE_FILE not found. Run this from the project root (or set COMPOSE_FILE)."
command -v docker  >/dev/null || die "docker not found"
docker compose version >/dev/null 2>&1 || die "'docker compose' (v2) not available"
command -v python3 >/dev/null || die "python3 not found (needed to read 'docker compose config')"
command -v sha256sum >/dev/null || die "sha256sum not found"
PROJECT_ROOT="$(pwd)"
OUT_BASE="${OUT_BASE:-$PROJECT_ROOT}"; mkdir -p "$OUT_BASE"; OUT_BASE="$(cd "$OUT_BASE" && pwd)"
COMPOSE_DIR="$(dirname "$COMPOSE_FILE")"
read -r -a EXTRA <<< "${EXTRA_RELEASE_FILES:-}"

# ---------------------------------------------------------------- version --
if [ -z "$VERSION" ]; then
    VERSION="$(date +%Y%m%d-%H%M%S)"
    if command -v git >/dev/null && git rev-parse --short HEAD >/dev/null 2>&1; then
        VERSION="${VERSION}-g$(git rev-parse --short HEAD)"
        git diff --quiet HEAD -- 2>/dev/null || VERSION="${VERSION}-dirty"
    fi
fi
[[ "$VERSION" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || die "version '$VERSION' is not a valid image tag (letters, digits, . _ -)"
export APP_VERSION="$VERSION"      # compose interpolates image: marketsim-*:${APP_VERSION}

OUT_NAME="offline-bundle_${VERSION}"
OUT_DIR="$OUT_BASE/$OUT_NAME"
OUT_TGZ="$OUT_BASE/${OUT_NAME}.tar.gz"
[ -e "$OUT_DIR" ] && die "$OUT_DIR already exists"
[ -e "$OUT_TGZ" ] && die "$OUT_TGZ already exists (choose another --version)"

TMP_ENV_CREATED=""
cleanup() {
    local rc=$?
    [ -n "$TMP_ENV_CREATED" ] && rm -f "$TMP_ENV_CREATED"
    if [ $rc -ne 0 ]; then
        if [ "${KEEP_PARTIAL:-0}" = 1 ]; then echo "!! export failed -- partial bundle left in $OUT_DIR (KEEP_PARTIAL=1)" >&2
        else { rm -rf "$OUT_DIR" "$OUT_TGZ.part" 2>/dev/null || { sleep 1; rm -rf "$OUT_DIR" "$OUT_TGZ.part"; }; }; echo "!! export failed -- the partial bundle was removed (KEEP_PARTIAL=1 keeps it)" >&2; fi
    fi
    exit $rc
}
trap cleanup EXIT
mkdir -p "$OUT_DIR"/{images,files,.tmp}

echo "==> Release version: $VERSION   (full-images=$FULL_IMAGES with-state=$WITH_STATE with-data=$WITH_DATA)"

# `docker compose config/build` need the variables the compose file marks as required (${VAR:?...}) and
# every env_file to exist. The values are irrelevant for config/build, so use placeholders -- but only where
# neither the environment nor docker/.env defines them. Placeholders are never written anywhere or shipped.
for _v in $(grep -oE '\$\{[A-Za-z_][A-Za-z0-9_]*:\?' "$COMPOSE_FILE" | sed -E 's/^\$\{//; s/:\?$//' | sort -u); do
    if [ -z "${!_v:-}" ] && [ -z "$(env_val "$COMPOSE_DIR/.env" "$_v")" ]; then export "$_v=build-time-placeholder"; fi
done
for _envf in $(grep -oE '^\s*-\s+\.\./[A-Za-z0-9_./-]*\.env\s*$' "$COMPOSE_FILE" | sed -E 's/^\s*-\s+//; s/\s+$//' | sort -u); do
    _p="$COMPOSE_DIR/$_envf"
    if [ ! -f "$_p" ]; then : > "$_p"; TMP_ENV_CREATED="$_p"; note "(created an empty $_p for 'compose config'; removed at exit)"; fi
done

CFG_JSON="$OUT_DIR/.tmp/config.json"
dc config --format json > "$CFG_JSON"

# ------------------------------------------------------------- frontend ----
echo "==> [1/7] Frontend bundle ($FRONTEND_DIR/dist)"
if [ -f "$FRONTEND_DIR/package.json" ] && [ "${SKIP_FRONTEND_BUILD:-0}" != "1" ]; then
    NEED=""
    if [ ! -f "$FRONTEND_DIR/dist/index.html" ]; then NEED="dist/index.html is missing"
    else
        NEWER="$(find "$FRONTEND_DIR/src" "$FRONTEND_DIR/public" "$FRONTEND_DIR"/index.html "$FRONTEND_DIR"/package.json \
                      "$FRONTEND_DIR"/package-lock.json "$FRONTEND_DIR"/vite.config.* "$FRONTEND_DIR"/tsconfig*.json \
                      -newer "$FRONTEND_DIR/dist/index.html" -type f -print -quit 2>/dev/null || true)"
        [ -n "$NEWER" ] && NEED="the bundle is older than $NEWER"
    fi
    if [ -n "$NEED" ]; then
        echo "    rebuilding: $NEED"
        command -v npm >/dev/null || die "npm not found; build $FRONTEND_DIR/dist elsewhere or set SKIP_FRONTEND_BUILD=1"
        ( cd "$FRONTEND_DIR" && npm ci && npm run build )
    else
        echo "    up to date"
    fi
else
    echo "    skipped"
fi
[ -f "$FRONTEND_DIR/dist/index.html" ] || [ ! -d "$FRONTEND_DIR" ] || die "$FRONTEND_DIR/dist/index.html is missing -- the backend image copies it (build it, or unset SKIP_FRONTEND_BUILD)"

# --------------------------------------------------------------- images ----
echo "==> [2/7] Application images (code is baked into them)"
if [ "$SKIP_BUILD" = 1 ]; then note "--skip-build: using the images already tagged $VERSION"; else
    # Network first: a TLS-inspecting proxy or a flaky mirror is what usually breaks image builds (see docker/net-doctor.sh).
    docker pull -q python:3.11-slim-bookworm >/dev/null 2>&1 || true
    ND_RC=0
    if [ "${SKIP_NET_CHECK:-0}" != 1 ] && [ -x docker/net-doctor.sh ]; then docker/net-doctor.sh || ND_RC=$?; fi
    if [ "$ND_RC" = 1 ]; then die "this machine cannot reach the package index; fix the network (or use a mirror: PIP_INDEX_URL) and run again"; fi
    if [ "$ND_RC" = 2 ] || [ "${USE_WHEELHOUSE:-0}" = 1 ]; then
        note "OS packages: downloading them on the host too (backend/debs), the build's apt cannot be relied on here"
        python3 docker/fetch-debs.py || note "could not pre-fetch OS packages; the build will try apt (set DEBIAN_MIRRORS=https://<mirror>/debian and re-run)"
        note "building from a local wheelhouse (backend/wheels)"
        _ok=0; _rc=0
        for _t in 1 2 3; do
            if python3 docker/fetch-wheels.py; then _ok=1; break; else _rc=$?; fi
            [ "$_rc" = 3 ] && break      # 3 = not retryable (untrusted certificate / index serves no files): retrying cannot help
            note "wheel download attempt $_t incomplete, retrying"; sleep 5
        done
        [ "$_ok" = 1 ] || die "could not fetch every wheel (see the reason above); fix it, or run 'python3 docker/fetch-wheels.py' again later (finished files are kept), or set PIP_INDEX_URL"
    fi
    # one build per distinct image, one at a time (backend_1..4 share one image; building all four in parallel hammered the mirror)
    python3 -I - "$CFG_JSON" > "$OUT_DIR/.tmp/build-services" <<'PY'
import json, sys
seen, out = set(), []
for name, s in json.load(open(sys.argv[1])).get("services", {}).items():
    if "build" in s and s.get("image") and s["image"] not in seen:
        seen.add(s["image"]); out.append(name)
print("\n".join(out))
PY
    while read -r _svc; do
        [ -z "$_svc" ] && continue
        note "building $_svc"
        _b=0; for _t in 1 2 3; do COMPOSE_PARALLEL_LIMIT=1 dc build "$_svc" && { _b=1; break; }; note "build of $_svc failed (attempt $_t of 3)"; sleep 10; done
        if [ "$_b" != 1 ] && ! ls backend/debs/*.deb >/dev/null 2>&1; then
            note "apt inside the build keeps failing -- fetching the OS packages on the host (backend/debs) and building once more"
            python3 docker/fetch-debs.py && COMPOSE_PARALLEL_LIMIT=1 dc build "$_svc" && _b=1
        fi
        if [ "$_b" != 1 ] && ! ls backend/wheels/*.whl >/dev/null 2>&1; then
            note "direct download inside the build keeps failing -- switching to the host-side wheelhouse (backend/wheels) and building once more"
            python3 docker/fetch-wheels.py && COMPOSE_PARALLEL_LIMIT=1 dc build "$_svc" && _b=1
        fi
        [ "$_b" = 1 ] || die "build of $_svc failed; if the error mentions certificates see docker/ca/README.md, if it mentions 502/timeouts run: USE_WHEELHOUSE=1 ./export-for-offline.sh"
    done < "$OUT_DIR/.tmp/build-services"
fi
python3 -I - "$CFG_JSON" > "$OUT_DIR/.tmp/app-images" <<'PY'
import json, sys
svcs = json.load(open(sys.argv[1])).get("services", {})
print("\n".join(sorted({s["image"] for s in svcs.values() if "build" in s and s.get("image")})))
PY
[ -s "$OUT_DIR/.tmp/app-images" ] || die "no service with build: + image: found in $COMPOSE_FILE"
dc config --images | sort -u > "$OUT_DIR/images.required"
while read -r img; do
    [ -z "$img" ] && continue
    case "$img" in *":${VERSION}") ;; *) die "app image '$img' is not tagged with the version. Use image: <name>:\${APP_VERSION:-latest} in the compose file.";; esac
    docker image inspect "$img" >/dev/null 2>&1 || die "built image $img not found locally"
    note "$img"
done < "$OUT_DIR/.tmp/app-images"

# A build that "succeeded" can still hold an image without its Python packages (this once shipped an image with no asyncpg).
# Prove every backend image can import what the app and the migration script need BEFORE it goes into a bundle.
while read -r img; do
    case "$img" in marketsim-backend:*)
        if docker run --rm --entrypoint python "$img" -c "import asyncpg, fastapi, uvicorn, redis, sqlalchemy, oracledb, confluent_kafka, kafka, cryptography, numpy, orjson, httpx, passlib, yaml, pydantic, prometheus_client" 2>"$OUT_DIR/.tmp/smoke.err"; then
            note "smoke test ok: $img can import its Python dependencies"
        else
            cat "$OUT_DIR/.tmp/smoke.err" >&2
            die "image $img is missing Python packages (see above). Rebuild with the network doctor output visible: ./export-for-offline.sh ... (add USE_WHEELHOUSE=1 to download the packages on the host instead of inside the build)"
        fi;;
    esac
done < "$OUT_DIR/.tmp/app-images"

echo "==> [3/7] Saving images"
if [ "$FULL_IMAGES" = 1 ]; then cp "$OUT_DIR/images.required" "$OUT_DIR/.tmp/to-save"
else cp "$OUT_DIR/.tmp/app-images" "$OUT_DIR/.tmp/to-save"; note "update bundle: application images only (--full-images adds postgres/redis/redpanda/nginx/monitoring/...)"; fi
while read -r img; do
    [ -z "$img" ] && continue
    if ! docker image inspect "$img" >/dev/null 2>&1; then note "$img not present locally -- pulling"; docker pull "$img"; fi
    f="images/$(echo "$img" | tr '/:' '__').tar"
    note "$img -> $f"
    docker save "$img" -o "$OUT_DIR/$f"
done < "$OUT_DIR/.tmp/to-save"

# ---------------------------------------------------------- release files --
echo "==> [4/7] Release-managed files"
ship() {  # ship <project-relative path> <bundle subtree: files|defaults> [bundle-relative target]
    local src="$1" tree="$2" dst="${3:-$1}"
    if [ -d "$src" ]; then
        mkdir -p "$OUT_DIR/$tree/$dst"; cp -a "$src/." "$OUT_DIR/$tree/$dst/"
        find "$OUT_DIR/$tree/$dst" \( -name __pycache__ -o -name '*.pyc' \) -prune -exec rm -rf {} + 2>/dev/null || true
    elif [ -f "$src" ]; then
        mkdir -p "$OUT_DIR/$tree/$(dirname "$dst")"; cp -p "$src" "$OUT_DIR/$tree/$dst"
    else
        return 1
    fi
}
for f in "${RELEASE_PATHS[@]}" "${EXTRA[@]+"${EXTRA[@]}"}"; do
    [ -z "$f" ] && continue
    if ship "$f" files; then note "$f"; else echo "    !! $f not found -- skipped"; fi
done
ndocs=0; for d in "${DOC_FILES[@]}"; do [ -f "$d" ] && ship "$d" files && ndocs=$((ndocs+1)); done
[ "$ndocs" -gt 0 ] && note "docs: $ndocs guide PDF(s) (docs/en, docs/fa)" || echo "    !! no guide PDFs found under docs/en, docs/fa (scripts/docs/build_guides.py builds them) -- skipped"
for f in "${DEFAULT_PATHS[@]}"; do ship "$f" defaults && note "defaults: $f (installed only if missing)" || echo "    !! default file $f not found -- skipped"; done
[ -f "$OUT_DIR/files/$COMPOSE_FILE" ] || die "$COMPOSE_FILE is not in the release file list (RELEASE_PATHS / COMPOSE_FILE mismatch)"
for s in import-on-offline.sh manage.sh preflight-check.sh; do [ -f "$s" ] || die "$s not found next to this script (project root)"; done
find "$OUT_DIR/files" -name '*.sh' -exec chmod 755 {} +

# Safety net: everything compose reads from the host must be shipped here, generated by the server, or
# live outside the project. A bind-mounted FILE that does not exist on the server silently becomes an empty
# DIRECTORY and the container then fails to start -- so this is an error, not a note.
echo "    checking that every host path compose reads will exist on the server ..."
UNSHIPPED_RC=0
python3 -I - "$CFG_JSON" "$PROJECT_ROOT" \
    "${RELEASE_PATHS[*]} ${EXTRA[*]:-} ${DEFAULT_PATHS[*]}" "${SERVER_OWNED[*]}" > "$OUT_DIR/.tmp/unshipped.txt" <<'PY' || UNSHIPPED_RC=$?
import json, os, sys
cfg, root = json.load(open(sys.argv[1])), os.path.realpath(sys.argv[2])
shipped = [os.path.normpath(p) for p in sys.argv[3].split()]
owned = [os.path.normpath(p) for p in sys.argv[4].split()]
def under(rel, bases): return any(rel == b or rel.startswith(b + os.sep) for b in bases)
bad = 0; seen = set()
def check(svc, src, what):
    global bad
    if not src: return
    real = os.path.realpath(src)
    if not (real == root or real.startswith(root + os.sep)):
        print(f"    NOTE {svc}: {what} {src} is outside the project -- the server provides it"); return
    rel = os.path.relpath(real, root)
    if (svc, rel) in seen or under(rel, shipped) or under(rel, owned): return
    # A DIRECTORY mount that contains shipped files (the backup service mounts the whole docker/ folder as /cfg)
    # is fine: the folder exists on the server because its shipped files land inside it.
    if os.path.isdir(real) and any(b == rel or b.startswith(rel + os.sep) or rel == "." for b in shipped + owned): return
    seen.add((svc, rel)); bad = 1
    print(f"    !! {svc}: {what} {rel} is read from the host but is neither shipped nor generated on the server.\n"
          f"       Add it to RELEASE_PATHS / EXTRA_RELEASE_FILES (config), or bake it into the image.")
for name, s in (cfg.get("services") or {}).items():
    for v in (s.get("volumes") or []):
        if isinstance(v, dict) and v.get("type") == "bind": check(name, v.get("source"), "bind mount")
    ef = s.get("env_file") or []
    for e in (ef if isinstance(ef, list) else [ef]):
        check(name, e if isinstance(e, str) else (e or {}).get("path"), "env_file")
for name, sec in (cfg.get("secrets") or {}).items():
    if isinstance(sec, dict) and sec.get("file"): check("secrets", sec["file"], f"secret '{name}' file")
sys.exit(2 if bad else 0)
PY
cat "$OUT_DIR/.tmp/unshipped.txt"
if [ "$UNSHIPPED_RC" != 0 ]; then
    [ "${ALLOW_UNSHIPPED:-0}" = 1 ] && echo "    (ALLOW_UNSHIPPED=1: continuing anyway)" || die "see the !! lines above (ALLOW_UNSHIPPED=1 to override)"
fi

# ----------------------------------------------------------------- state ---
if [ "$WITH_STATE" = 1 ]; then
    echo "==> [5/7] Server state requested (--with-state): docker/certs + backend/.env"
    mkdir -p "$OUT_DIR/state/docker" "$OUT_DIR/state/backend"
    if [ -d docker/certs ]; then cp -a docker/certs "$OUT_DIR/state/docker/certs"; note "docker/certs  (contains a TLS PRIVATE KEY)"
    else note "(no docker/certs here -- the server will generate its own certificate)"; fi
    if [ -f backend/.env ]; then
        # BOM/CRLF removed; secret-looking keys dropped: the container reads those from Docker secrets / compose
        sed -e '1s/^\xEF\xBB\xBF//' -e 's/\r$//' backend/.env | { grep -vE '^(ENCRYPTION_KEY|JWT_SECRET|DATABASE_URL|REDIS_URL)=' || true; } > "$OUT_DIR/state/backend/.env"
        note "backend/.env  (ENCRYPTION_KEY, JWT_SECRET, DATABASE_URL, REDIS_URL removed)"
    else note "(no backend/.env here -- the server will create a default one)"; fi
else
    echo "==> [5/7] Server state: not included (the server generates its own secrets and certificate; an update never touches them)"
fi

# ------------------------------------------------------------------ data ---
if [ "$WITH_DATA" = 1 ]; then
    echo "==> [6/7] Database seed (pg_dump -Fc $PGDB_) + ENCRYPTION_KEY"
    mkdir -p "$OUT_DIR/seed"
    [ -n "$(dc ps --status running -q postgres 2>/dev/null)" ] || die "postgres is not running here -- start the dev stack so there is something to dump"
    # Which key encrypted the data? The one the RUNNING backends read: the rendered Docker secret. docker/.env is its source.
    key_secret=""; [ -f "$COMPOSE_DIR/secrets/encryption_key" ] && key_secret="$(tr -d '\r\n[:space:]' < "$COMPOSE_DIR/secrets/encryption_key")"
    key_env="$(env_val "$COMPOSE_DIR/.env" ENCRYPTION_KEY | tr -d '[:space:]')"
    if [ -n "$key_secret" ] && [ -n "$key_env" ] && [ "$key_secret" != "$key_env" ]; then
        die "ENCRYPTION_KEY in $COMPOSE_DIR/.env differs from $COMPOSE_DIR/secrets/encryption_key (what the running containers use). Run: (cd $COMPOSE_DIR && ./secretsctl.sh render) and restart the stack, then export again."
    fi
    KEY="${key_secret:-$key_env}"
    [[ "$KEY" =~ ^[A-Za-z0-9_-]{43}=$ ]] || die "no valid ENCRYPTION_KEY (Fernet, 44 characters) found in $COMPOSE_DIR/.env or $COMPOSE_DIR/secrets/encryption_key"
    dc exec -T postgres pg_dump -U "$PGUSER_" -Fc "$PGDB_" > "$OUT_DIR/seed/trading_db.dump"
    [ -s "$OUT_DIR/seed/trading_db.dump" ] || die "pg_dump produced an empty file"
    dc exec -T postgres pg_restore -l < "$OUT_DIR/seed/trading_db.dump" >/dev/null || die "the dump is not readable by pg_restore"
    ( umask 077; printf '%s' "$KEY" > "$OUT_DIR/seed/ENCRYPTION_KEY" )
    note "seed/trading_db.dump ($(du -h "$OUT_DIR/seed/trading_db.dump" | cut -f1)), verified readable"
    note "seed/ENCRYPTION_KEY (the data is useless without it)"
else
    echo "==> [6/7] Database seed: not included (an update keeps the server's own data)"
fi

# --------------------------------------------------------------- finalize --
echo "==> [7/7] Finalizing"
for s in import-on-offline.sh manage.sh preflight-check.sh; do cp "$s" "$OUT_DIR/$s"; chmod 755 "$OUT_DIR/$s"; done
cat > "$OUT_DIR/release.env" <<EOF
BUNDLE_FORMAT=$BUNDLE_FORMAT
VERSION=$VERSION
BUILT_AT=$(date -u +%Y-%m-%dT%H:%M:%SZ)
BUILT_ON=$(hostname)
COMPOSE_FILE=$COMPOSE_FILE
APP_IMAGES="$(tr '\n' ' ' < "$OUT_DIR/.tmp/app-images" | sed 's/ $//')"
FULL_IMAGES=$FULL_IMAGES
PROFILES=${COMPOSE_PROFILES:-}
WITH_STATE=$WITH_STATE
WITH_DATA=$WITH_DATA
EOF
rm -rf "$OUT_DIR/.tmp"
( cd "$OUT_DIR" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS )
SENSITIVE=0; { [ "$WITH_STATE" = 1 ] || [ "$WITH_DATA" = 1 ]; } && SENSITIVE=1
[ "$SENSITIVE" = 1 ] && chmod -R go-rwx "$OUT_DIR"
if command -v pigz >/dev/null; then GZ=(pigz -3); else GZ=(gzip -3); fi    # image layers are already compressed: favour speed
# GNU tar exits 1 with "file changed as we read it" when something touches an entry while it is being read. On an external NTFS/exFAT drive
# (or with a file indexer / antivirus watching the folder) that happens to the bundle FOLDER ITSELF (its timestamp), although every file in it
# is final. That is not a failed export, so it must not throw the finished bundle away. Anything else from tar, or any failure of the
# compressor, still aborts. The importer verifies every file against SHA256SUMS on the server, so a damaged archive cannot slip through.
TAR_ERR="$OUT_TGZ.tar.err"
set +e
tar cf - -C "$OUT_BASE" "$OUT_NAME" 2> "$TAR_ERR" | "${GZ[@]}" > "$OUT_TGZ.part"
PS_ST=("${PIPESTATUS[@]}")
set -e
if [ "${PS_ST[1]}" != 0 ]; then cat "$TAR_ERR" >&2; rm -f "$TAR_ERR" "$OUT_TGZ.part"; die "compressing the bundle failed"; fi
if [ "${PS_ST[0]}" = 1 ] && ! grep -v 'file changed as we read it' "$TAR_ERR" | grep -q .; then
    note "tar noticed the bundle folder's timestamp change while packing it (external drive or a file indexer): harmless, the files are final"
elif [ "${PS_ST[0]}" != 0 ]; then
    cat "$TAR_ERR" >&2; rm -f "$TAR_ERR" "$OUT_TGZ.part"; die "tar failed while packing the bundle"
fi
rm -f "$TAR_ERR"
"${GZ[@]}" -t "$OUT_TGZ.part" || { rm -f "$OUT_TGZ.part"; die "the packed bundle is not a valid gzip file"; }
mv "$OUT_TGZ.part" "$OUT_TGZ"
[ "$SENSITIVE" = 1 ] && chmod 600 "$OUT_TGZ"
rm -rf "$OUT_DIR"
( cd "$OUT_BASE" && sha256sum "${OUT_NAME}.tar.gz" > "${OUT_NAME}.tar.gz.sha256" )
trap - EXIT
[ -n "$TMP_ENV_CREATED" ] && rm -f "$TMP_ENV_CREATED"

echo
echo "==> Done: $OUT_TGZ  ($(du -h "$OUT_TGZ" | cut -f1))"
echo "    sha256: $(cut -d' ' -f1 "${OUT_TGZ}.sha256")   (also in ${OUT_NAME}.tar.gz.sha256 -- compare after the transfer: sha256sum -c)"
[ "$SENSITIVE" = 1 ] && echo "    !! this bundle contains secrets (--with-state / --with-data): transfer and store it accordingly, delete it after the install."
echo "    On the server:  tar xzf ${OUT_NAME}.tar.gz && cd ${OUT_NAME} && ./import-on-offline.sh --dir /opt/marketsim --host <server-ip>$([ "$WITH_DATA" = 1 ] && echo ' --seed')"
echo "    (an update needs no flags: the importer finds the existing deployment by itself)"
