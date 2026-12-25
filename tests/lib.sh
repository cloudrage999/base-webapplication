#!/usr/bin/env bash
# Shared helpers for tests/test_export_flow.sh and tests/test_deploy_flow.sh (source this file).
# Needs: bash, python3 (+pyyaml not required), openssl, and the real `docker` CLI WITH the compose plugin
# (no daemon: only `docker compose config` is delegated to it; everything else is tests/fakedocker/docker).
KIT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REAL_DOCKER="$(command -v docker || true)"
[ -n "$REAL_DOCKER" ] || { echo "tests need the docker CLI with the compose plugin (no daemon required)"; exit 2; }
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
export FAKE_REAL_DOCKER="$REAL_DOCKER" PATH="$KIT/tests/fakedocker:$PATH" HOME="$T/home"; mkdir -p "$HOME"
PASS=0; FAIL=0
ok() { if eval "$2"; then PASS=$((PASS+1)); printf '  ok   %s\n' "$1"; else FAIL=$((FAIL+1)); printf '  FAIL %s   [%s]\n' "$1" "$2"; fi; }
new_state() { export FAKE_STATE="$1"; rm -f "$1" "$1.log"; }
lineno() { grep -n -- "$1" "$FAKE_STATE.log" | head -n1 | cut -d: -f1; }
lastline() { grep -n -- "$1" "$FAKE_STATE.log" | tail -n1 | cut -d: -f1; }
fake_images() { python3 -I -c "import json;print(' '.join(json.load(open('$FAKE_STATE'))['images']))"; }

# a 44-character Fernet-shaped key from a seed letter
fernet() { python3 -I -c "print(('$1'*43)[:43]+'=')"; }
DEV_KEY="$(fernet D)"; DEV_KEY2="$(fernet E)"

# mkproject <dir> : a project tree built from the kit's REAL files, with FAKE secrets (CRLF .env, like one edited on Windows)
mkproject() {
    local P="$1"; rm -rf "$P"; mkdir -p "$P/docker/certs" "$P/docker/secrets" "$P/backend" "$P/frontend-src/dist" "$P/tools" "$P/backups"
    for f in docker-compose.yml docker-compose.debug.yml nginx.conf generate_certs.sh bootstrap-secrets.sh \
             secretsctl.sh resourcectl.sh rotate-db-password.sh .env.example resources.conf; do cp -p "$KIT/docker/$f" "$P/docker/$f"; done
    cp -a "$KIT/docker/monitoring" "$KIT/docker/backup" "$KIT/docker/replica" "$P/docker/"
    cp -a "$KIT/backend/schema.sql" "$P/backend/"; cp -a "$KIT/backend/scripts" "$P/backend/"
    for d in dockerhealth; do [ -d "$KIT/tools/$d" ] && mkdir -p "$P/tools/$d" && cp "$KIT/tools/$d/Dockerfile" "$P/tools/$d/" 2>/dev/null || true; done
    mkdir -p "$P/docs/adr" "$P/docs/images" "$P/scripts"   # stand-ins for the guides, plus one file that must NOT ship
    for n in INSTALL USER-GUIDE SECURITY-MODEL BACKUP-RECOVERY; do echo "# $n" > "$P/docs/$n.md"; done
    echo '# ADR' > "$P/docs/adr/0001-stand-in.md"; printf '\x89PNG stand-in' > "$P/docs/images/login.png"
    echo 'not shipped' > "$P/docs/notes.txt"
    cp -p "$KIT"/{export-for-offline.sh,import-on-offline.sh,manage.sh,preflight-check.sh} "$P/"
    echo '<html>dist</html>' > "$P/frontend-src/dist/index.html"
    printf 'ENCRYPTION_KEY=%s\r\nPOSTGRES_PASSWORD=DEVPGSECRET\r\nREDIS_PASSWORD=DEVREDISSECRET\r\nGRAFANA_ADMIN_PASSWORD=DEVGRAFANASECRET\r\nREDIS_MAXMEMORY=1gb\r\n' "$DEV_KEY" > "$P/docker/.env"
    printf '%s\r' "$DEV_KEY" > "$P/docker/secrets/encryption_key"
    printf '\xEF\xBB\xBF# Database\r\nDATABASE_URL=postgresql+asyncpg://postgres:DEVPGSECRET@postgres/app_db\r\nENCRYPTION_KEY=%s\r\nJWT_SECRET=DEVJWTSECRET\r\nWS_BATCH_WINDOW_MS=15\r\n' "$DEV_KEY" > "$P/backend/.env"
    echo DEVCERT > "$P/docker/certs/server.crt"; echo DEVKEYPEM-PRIVATE > "$P/docker/certs/server.key"
}
