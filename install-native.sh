#!/usr/bin/env bash
# install-native.sh -- run as root on the OFFLINE Ubuntu server, from the extracted marketsim-native_* folder. No Docker, no internet.
# Installs PostgreSQL, Redis, nginx (from the bundled local apt repo), a Python venv (bundled wheels), the Go daemons and systemd units.
#
#   sudo ./install-native.sh --host 10.1.2.3            first install, or an UPDATE of an existing install (data and secrets are kept)
#   options: --dir /opt/marketsim     where the application lives (default)
#            --host IP|NAME           address people use in the browser: goes into the TLS certificate (repeat for several)
#            --backends N             backend processes (default 1; each is one slot, 8001..800N)
#            --hubd                   let the Go daemon own the hub sockets (HUBD_URL); default = in-process here (the Docker install uses hubd by default)
#            --redis-maxmemory 2gb    (default 1gb)
#            --force                  continue on a different Ubuntu release than the bundle was built for
#            --dry-run                print what would happen, change nothing
# After it: https://<host>/ ; logs: journalctl -u 'marketsim-*' ; control: systemctl status marketsim.target
set -Eeuo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DIR=/opt/marketsim; HOSTS=(); NB=1; HUBD=0; RMEM=1gb; FORCE=0; DRY=0
die()  { echo "!! $*" >&2; exit 1; }
say()  { printf '\n==> %s\n' "$*"; }
note() { printf '    %s\n' "$*"; }
run()  { if [ "$DRY" = 1 ]; then echo "    [dry-run] $*"; else "$@"; fi; }
while [ $# -gt 0 ]; do
    case "$1" in
        --dir) DIR="${2:?}"; shift ;;
        --host) HOSTS+=("${2:?}"); shift ;;
        --backends) NB="${2:?}"; shift ;;
        --hubd) HUBD=1 ;;
        --redis-maxmemory) RMEM="${2:?}"; shift ;;
        --force) FORCE=1 ;;
        --dry-run) DRY=1 ;;
        -h|--help) sed -n '2,/^set -E/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) die "unknown option $1" ;;
    esac; shift
done
case "$NB" in [1-4]) ;; *) die "--backends must be 1..4 (nginx.conf defines slots 1-4)" ;; esac
[ "$DRY" = 1 ] || [ "$(id -u)" = 0 ] || exec sudo -E "$0" "$@"
. /etc/os-release
BUILT_FOR="$(sed -n 's/^source=.*ubuntu=\([0-9.]*\).*/\1/p' "$HERE/MANIFEST.txt" | head -n1)"
if [ "${ID:-}" != ubuntu ] || [ "${VERSION_ID:-}" != "$BUILT_FOR" ]; then
    [ "$FORCE" = 1 ] || die "this bundle is for Ubuntu ${BUILT_FOR:-?}; this server is ${PRETTY_NAME:-unknown}. Build the bundle with: ./export-native.sh --ubuntu ${VERSION_ID:-<version>}  (or --force)"
fi
[ "$(dpkg --print-architecture)" = amd64 ] || die "this bundle is for amd64"
[ -d /run/systemd/system ] || [ "$DRY" = 1 ] || die "systemd is not running here"
[ ${#HOSTS[@]} -gt 0 ] || HOSTS=("$(hostname -I 2>/dev/null | awk '{print $1}')"); [ -n "${HOSTS[0]}" ] || die "give the server address: --host <ip-or-name>"

say "Verifying the bundle"
( cd "$HERE" && sha256sum -c --quiet SHA256SUMS ) || die "checksum mismatch -- the archive was damaged in transfer; copy it again"

say "Installing PostgreSQL, Redis, nginx, python3-venv from the local repository (no network)"
if [ "$DRY" = 0 ]; then
    SRC="$(mktemp)"; trap 'rm -f "$SRC"' EXIT
    echo "deb [trusted=yes] file:$HERE/debs ./" > "$SRC"
    APT=(-o "Dir::Etc::sourcelist=$SRC" -o Dir::Etc::sourceparts=/dev/null -o APT::Get::List-Cleanup=0 -o Acquire::Languages=none -o APT::Sandbox::User=root)
    export DEBIAN_FRONTEND=noninteractive
    apt-get "${APT[@]}" update -q
    mapfile -t PKGS < "$HERE/PACKAGES"
    apt-get "${APT[@]}" install -y -q --no-install-recommends "${PKGS[@]}"
else echo "    [dry-run] apt-get install $(tr '\n' ' ' < "$HERE/PACKAGES")"; fi

say "System user and folders"
id marketsim >/dev/null 2>&1 || run useradd --system --home "$DIR" --shell /usr/sbin/nologin marketsim
SEC=/etc/marketsim/secrets; run install -d -m 0750 -o root -g marketsim /etc/marketsim "$SEC" /etc/marketsim/certs
run install -d -m 0755 -o root -g root "$DIR" "$DIR/bin"
run install -d -m 0750 -o marketsim -g marketsim "$DIR/data"

say "Application files and Python environment"
if [ "$DRY" = 0 ]; then
    rm -rf "$DIR/app.new"; cp -a "$HERE/app" "$DIR/app.new"
    rm -rf "$DIR/app.old"; [ -d "$DIR/app" ] && mv "$DIR/app" "$DIR/app.old"; mv "$DIR/app.new" "$DIR/app"
    rm -rf "$DIR/scripts"; cp -a "$HERE/scripts" "$DIR/scripts"
    chown -R root:root "$DIR/app" "$DIR/scripts"; chmod -R go-w "$DIR/app" "$DIR/scripts"
    [ -x "$DIR/venv/bin/python" ] || python3 -m venv "$DIR/venv"
    # wheels were chosen for the Python of the target release; refuse a mismatch with a clear message
    WANT="$(cat "$HERE/PYTHON")"; HAVE="$("$DIR/venv/bin/python" -c 'import sys;print("%d.%d"%sys.version_info[:2])')"
    [ "$WANT" = "$HAVE" ] || die "the bundle's wheels are for Python $WANT but this server's python3 is $HAVE. Rebuild: ./export-native.sh --ubuntu ${VERSION_ID:-<release>}"
    "$DIR/venv/bin/pip" install -q --no-index --find-links "$HERE/wheels" -r "$HERE/conf/pins.txt"
    "$DIR/venv/bin/pip" check >/dev/null || die "python dependencies are inconsistent (pip check)"
    for b in respd hubd; do [ -f "$HERE/bin/$b" ] && install -m 0755 "$HERE/bin/$b" "$DIR/bin/$b"; done
    note "python $HAVE, $(ls "$HERE/wheels"/*.whl | wc -l) wheels installed; binaries: $(ls "$DIR/bin" | tr '\n' ' ')"
fi

say "Secrets (existing ones are never overwritten)"
mk() { # mk NAME GENERATOR...
    local f="$SEC/$1"; shift
    if [ -s "$f" ]; then note "$(basename "$f"): kept"; return; fi
    if [ "$DRY" = 1 ]; then note "[dry-run] would generate $f"; return; fi
    "$@" > "$f"; chmod 0640 "$f"; chown root:marketsim "$f"; note "$(basename "$f"): generated"
}
hex()    { openssl rand -hex 32; }
fernet() { openssl rand -base64 32 | tr '+/' '-_'; }
mk postgres_password hex; mk redis_password hex; mk encryption_key fernet; mk akhq_claims_token hex; mk hubd_token hex
[ "$DRY" = 1 ] || note "BACK UP $SEC/encryption_key: losing it makes stored hub/DB credentials unreadable"

say "PostgreSQL"
if [ "$DRY" = 0 ]; then
    systemctl enable --now postgresql >/dev/null 2>&1 || true
    for i in $(seq 1 30); do sudo -u postgres pg_isready -q && break; sleep 1; done
    sudo -u postgres pg_isready -q || die "PostgreSQL does not answer: systemctl status postgresql"
    PGPW="$(cat "$SEC/postgres_password")"
    sudo -u postgres psql -qAtc "ALTER USER postgres PASSWORD '$PGPW'" >/dev/null
    sudo -u postgres psql -qAtc "SELECT 1 FROM pg_database WHERE datname='trading_db'" | grep -q 1 || sudo -u postgres createdb trading_db
    note "database trading_db ready (listens on localhost only)"
fi

say "Redis (password, noeviction, localhost only)"
if [ "$DRY" = 0 ]; then
    RC=/etc/redis/redis.conf; RPW="$(cat "$SEC/redis_password")"
    sed -i '/^# >>> marketsim/,/^# <<< marketsim/d' "$RC"
    cat >> "$RC" <<RCONF
# >>> marketsim (managed block; later directives win)
bind 127.0.0.1 -::1
protected-mode yes
requirepass $RPW
maxmemory $RMEM
maxmemory-policy noeviction
# <<< marketsim
RCONF
    systemctl enable redis-server >/dev/null 2>&1 || true; systemctl restart redis-server
    for i in $(seq 1 20); do REDISCLI_AUTH="$RPW" redis-cli ping 2>/dev/null | grep -q PONG && break; sleep 1; done
    REDISCLI_AUTH="$RPW" redis-cli ping | grep -q PONG || die "Redis does not answer: systemctl status redis-server"
fi

say "Service settings"
BACKENDS=$(seq 1 "$NB" | tr '\n' ',' | sed 's/,$//')
ENVF=/etc/marketsim/backend.env
if [ "$DRY" = 0 ]; then
cat > "$ENVF" <<ENV
DATABASE_URL=postgresql+asyncpg://postgres@127.0.0.1:5432/trading_db
POSTGRES_PASSWORD_FILE=$SEC/postgres_password
REDIS_URL=redis://127.0.0.1:6379/0
REDIS_PASSWORD_FILE=$SEC/redis_password
ENCRYPTION_KEY_FILE=$SEC/encryption_key
AKHQ_CLAIMS_TOKEN_FILE=$SEC/akhq_claims_token
HUBD_TOKEN_FILE=$SEC/hubd_token
KAFKA_BOOTSTRAP_SERVERS=127.0.0.1:29092
KAFKA_ARCHIVER_PROCESS=0
REQUIRE_SECRETS=1
ENVIRONMENT=production
PYTHONDONTWRITEBYTECODE=1
MMTP_RESPONSE_CONCURRENCY=150
WS_BATCH_WINDOW_MS=15
ORACLE_POOL_MAX_WORKERS=40
CPU_POOL_WORKERS=1
DB_POOL_SIZE=5
DB_MAX_OVERFLOW=5
RESPD_ADDR=127.0.0.1:7070
HUBD_URL=$([ "$HUBD" = 1 ] && echo http://127.0.0.1:9300)
RESPD_MIN_BATCH=16
PLACEMENT_SLOTS=$BACKENDS
ENV
chmod 0640 "$ENVF"; chown root:marketsim "$ENVF"
fi

say "Database schema (migrations)"
if [ "$DRY" = 0 ]; then
    ( set -a; . "$ENVF"; set +a; cd "$DIR/scripts"; "$DIR/venv/bin/python" migrate.py --schema "$DIR/scripts/schema.sql" ) || die "database migration failed (see above); nothing was started"
fi

say "systemd units"
if [ "$DRY" = 0 ]; then
cat > /etc/systemd/system/marketsim-backend@.service <<UNIT
[Unit]
Description=Market Simulator backend slot %i
After=network.target postgresql.service redis-server.service marketsim-respd.service
Wants=postgresql.service redis-server.service marketsim-respd.service
PartOf=marketsim.target
[Service]
User=marketsim
Group=marketsim
WorkingDirectory=$DIR/app
EnvironmentFile=$ENVF
Environment=BACKEND_SLOT=%i
ExecStart=$DIR/venv/bin/uvicorn main:app --host 127.0.0.1 --port 800%i --ws-ping-interval 30 --ws-ping-timeout 120 --no-access-log --timeout-graceful-shutdown 30
Restart=always
RestartSec=3
TimeoutStopSec=40
LimitNOFILE=65536
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true
[Install]
WantedBy=marketsim.target
UNIT
cat > /etc/systemd/system/marketsim-respd.service <<UNIT
[Unit]
Description=Market Simulator respd (response applier)
After=redis-server.service
Wants=redis-server.service
PartOf=marketsim.target
[Service]
User=marketsim
Environment=REDIS_ADDR=127.0.0.1:6379 REDIS_PASSWORD_FILE=$SEC/redis_password RESPD_LISTEN=127.0.0.1:7070 GOMAXPROCS=2
ExecStart=$DIR/bin/respd
Restart=always
RestartSec=2
NoNewPrivileges=true
ProtectSystem=strict
PrivateTmp=true
[Install]
WantedBy=marketsim.target
UNIT
cat > /etc/systemd/system/marketsim-hubd.service <<UNIT
[Unit]
Description=Market Simulator hubd (MMTP hub sockets)
After=marketsim-respd.service
Wants=marketsim-respd.service
PartOf=marketsim.target
[Service]
User=marketsim
Environment=HUBD_LISTEN=127.0.0.1:9300 HUBD_TOKEN_FILE=$SEC/hubd_token HUBD_RING=200000 GOMAXPROCS=2 RESPD_ADDR=127.0.0.1:7070
ExecStart=$DIR/bin/hubd
Restart=always
RestartSec=2
NoNewPrivileges=true
ProtectSystem=strict
PrivateTmp=true
[Install]
WantedBy=marketsim.target
UNIT
cat > /etc/systemd/system/marketsim.target <<UNIT
[Unit]
Description=Market Simulator
Wants=postgresql.service redis-server.service nginx.service
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
fi

say "nginx (TLS on 443, same routing as the Docker setup)"
if [ "$DRY" = 0 ]; then
    CD=/etc/marketsim/certs
    if [ ! -s "$CD/server.crt" ]; then
        T="$(mktemp -d)"; cp -a "$HERE/conf/generate_certs.sh" "$T/"; mkdir -p "$T/certs"
        ( cd "$T" && ./generate_certs.sh "${HOSTS[@]}" >/dev/null ) || die "certificate generation failed"
        cp "$T"/certs/*.crt "$T"/certs/*.key "$CD/"; rm -rf "$T"; chmod 0640 "$CD"/*.key; chown -R root:marketsim "$CD"
        note "self-signed certificate for: ${HOSTS[*]} -> import $CD/ca.crt into browsers to get a clean padlock"
    else note "certificate kept"; fi
    CONF=/etc/nginx/conf.d/marketsim.conf
    python3 - "$HERE/conf/nginx.conf" "$NB" > "$CONF" <<'PY'
import re, sys
s = open(sys.argv[1]).read(); nb = int(sys.argv[2])
s = re.sub(r"backend_(\d):8000", lambda m: "127.0.0.1:800%d" % min(int(m.group(1)), nb), s)
s = s.replace("http://akhq:8080", "http://127.0.0.1:8080").replace("http://10.250.78.3:3000", "http://127.0.0.1:3000")
s = s.replace("/etc/nginx/certs/", "/etc/marketsim/certs/")
print(s)
PY
    # Ubuntu's nginx.conf already switches some of these on at http level; a second copy is an [emerg]
    for d in gzip gzip_comp_level gzip_min_length gzip_vary gzip_proxied gzip_types server_tokens; do
        grep -qE "^[[:space:]]*${d}[[:space:]]" /etc/nginx/nginx.conf && sed -i -E "/^${d}[[:space:]]/d" "$CONF"
    done
    rm -f /etc/nginx/sites-enabled/default
    nginx -t 2>&1 | sed 's/^/    /' || true
    nginx -t >/dev/null 2>&1 || die "nginx rejected the generated configuration (see above): $CONF"
fi

say "Starting"
if [ "$DRY" = 0 ]; then
    for i in $(seq 1 "$NB"); do systemctl enable "marketsim-backend@$i" >/dev/null 2>&1; done
    systemctl enable marketsim-respd marketsim.target >/dev/null 2>&1
    [ "$HUBD" = 1 ] && systemctl enable marketsim-hubd >/dev/null 2>&1 || { systemctl disable --now marketsim-hubd >/dev/null 2>&1 || true; }
    systemctl restart marketsim-respd; [ "$HUBD" = 1 ] && systemctl restart marketsim-hubd
    for i in $(seq 1 "$NB"); do systemctl restart "marketsim-backend@$i"; done
    systemctl enable nginx >/dev/null 2>&1; systemctl restart nginx
    ok=0; for t in $(seq 1 60); do curl -fsS http://127.0.0.1:8001/health >/dev/null 2>&1 && { ok=1; break; }; sleep 1; done
    [ "$ok" = 1 ] || { journalctl -u marketsim-backend@1 -n 40 --no-pager >&2; die "backend 1 did not become healthy (log above)"; }
    curl -fskS https://127.0.0.1/health >/dev/null && note "https answers" || note "!! nginx did not answer on https: systemctl status nginx"
fi
say "Done. Open https://${HOSTS[0]}/   (kept for rollback: $DIR/app.old)"
echo "    logs:    journalctl -u 'marketsim-*' -f        status: systemctl status 'marketsim-*' --no-pager"
echo "    restart: systemctl restart marketsim-backend@1 nginx"
echo "    Redpanda/Kafka, Grafana and AKHQ are not part of the native kit: Kafka archiving is off (KAFKA_ARCHIVER_PROCESS=0)."
