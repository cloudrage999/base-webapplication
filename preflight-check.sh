#!/usr/bin/env bash
# preflight-check.sh -- is THIS machine ready to run the Market Simulator?  Run it on the (offline) server:
#
#   ./preflight-check.sh                 report only (changes nothing)
#   sudo ./preflight-check.sh --fix      also apply the kernel settings below (and nothing else)
#   ./preflight-check.sh --quiet         print problems only; exit code 0 = nothing blocking, 1 = blocking problem
#   ./preflight-check.sh --dir /opt/marketsim   also check the free space where the deployment will live
#
# It can run on a RAW Ubuntu 24.04 (before Docker exists): a missing Docker is reported as "install the prerequisites",
# not as a crash. Everything it checks is read-only except --fix, which writes /etc/sysctl.d/99-marketsim.conf
# (vm.overcommit_memory=1 for Redis, fs.aio-max-nr for Redpanda) and applies it.
#
# Result lines:  ok  = fine   WARN = works, but you should look   FAIL = the stack will not start / run correctly
set -uo pipefail
FIX=0; QUIET=0; DIR=""; BAD=0; WARNS=0
while [ $# -gt 0 ]; do
    case "$1" in
        --fix) FIX=1 ;; --quiet|-q) QUIET=1 ;;
        --dir) DIR="${2:?--dir needs a path}"; shift ;;
        -h|--help) sed -n '2,/^set -/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "unknown option $1" >&2; exit 2 ;;
    esac; shift
done
ok()   { [ "$QUIET" = 1 ] || printf '  ok    %s\n' "$*"; }
warn() { WARNS=$((WARNS + 1)); printf '  WARN  %s\n' "$*"; }
fail() { BAD=$((BAD + 1)); printf '  FAIL  %s\n' "$*"; }
hdr()  { [ "$QUIET" = 1 ] || printf '\n== %s\n' "$*"; }

hdr "System"
. /etc/os-release 2>/dev/null || true
if [ "${ID:-}" = ubuntu ] && [ "${VERSION_ID:-}" = 24.04 ]; then ok "Ubuntu 24.04 (${PRETTY_NAME:-})"
else warn "this is ${PRETTY_NAME:-an unknown OS}; the shipped packages and tests target Ubuntu 24.04"; fi
arch="$(dpkg --print-architecture 2>/dev/null || uname -m)"
case "$arch" in amd64|x86_64) ok "CPU architecture $arch" ;; *) warn "CPU architecture $arch: the images in the bundle are built for amd64" ;; esac
cpus="$(nproc 2>/dev/null || echo 1)"; ram_mb="$(awk '/MemTotal/{printf "%d",$2/1024}' /proc/meminfo 2>/dev/null || echo 0)"
[ "$cpus" -ge 4 ] && ok "$cpus CPU cores" || { [ "$cpus" -ge 2 ] && warn "only $cpus CPU cores (4+ recommended: 4 backends, Redpanda, Postgres, hubd/respd)" || fail "only $cpus CPU core"; }
if   [ "$ram_mb" -ge 15000 ]; then ok "$ram_mb MB RAM"
elif [ "$ram_mb" -ge 7500 ];  then warn "$ram_mb MB RAM (16 GB+ recommended; resourcectl sizes the containers to what exists)"
else fail "$ram_mb MB RAM is too little for the whole stack (8 GB is the practical minimum)"; fi
swapon --noheadings 2>/dev/null | grep -q . && ok "swap present" || warn "no swap (not required, but a safety net under memory spikes)"

hdr "Docker"
if ! command -v docker >/dev/null 2>&1; then
    fail "docker is not installed -> run install-prereqs.sh from the marketsim-prereqs_* archive (sudo ./install-prereqs.sh --user <login>)"
else
    ok "$(docker --version 2>/dev/null)"
    if docker compose version >/dev/null 2>&1; then ok "$(docker compose version 2>/dev/null)"
    else fail "the Docker Compose v2 plugin is missing ('docker compose'); the stack does not use the old 'docker-compose'"; fi
    if docker info >/dev/null 2>&1; then
        ok "the Docker daemon answers for $(id -un)"
        root="$(docker info --format '{{.DockerRootDir}}' 2>/dev/null)"
        cg="$(docker info --format '{{.CgroupVersion}}' 2>/dev/null)"
        [ "$cg" = 2 ] && ok "cgroup v2 (container CPU/memory limits are enforced)" || warn "cgroup version '$cg': CPU/memory limits behave differently on v1"
    else
        if [ -S /var/run/docker.sock ]; then
            id -nG 2>/dev/null | tr ' ' '\n' | grep -qx docker && fail "docker is installed and you are in the 'docker' group, but the daemon does not answer: systemctl status docker" \
                || fail "cannot use the Docker daemon as $(id -un): add yourself to the docker group (sudo usermod -aG docker $(id -un), then log out/in) or run as root"
        else fail "the Docker daemon is not running (sudo systemctl enable --now docker)"; fi
        root=/var/lib/docker
    fi
fi

hdr "Tools the scripts use"
for t in openssl sha256sum awk sed grep tar gzip flock curl; do
    if command -v "$t" >/dev/null 2>&1; then ok "$t"
    elif [ "$t" = curl ]; then warn "curl missing (only used for the final health probe)"
    else fail "$t missing (install-prereqs.sh carries openssl/curl/ca-certificates; the rest is part of a normal Ubuntu Server)"; fi
done
command -v python3 >/dev/null 2>&1 && ok "python3 (only needed on the BUILD machine, not here)" || ok "python3 not installed (not needed on the server)"

hdr "Disk"
chk_space() {   # chk_space <path> <need_gb> <label>
    local p="$1" need="$2" label="$3" free
    while [ -n "$p" ] && [ ! -d "$p" ]; do p="$(dirname "$p")"; done
    free="$(df -Pk "$p" 2>/dev/null | awk 'NR==2{printf "%d",$4/1048576}')"
    [ -n "$free" ] || return 0
    if [ "$free" -ge "$need" ]; then ok "$label: ${free} GB free (need ~${need} GB)"
    else fail "$label: only ${free} GB free under $p (need ~${need} GB)"; fi
}
chk_space "${root:-/var/lib/docker}" 20 "Docker data (images + volumes)"
[ -n "$DIR" ] && chk_space "$DIR" 10 "deployment dir $DIR (backups, bundle copy)"

hdr "Network / ports"
for port in 80 443; do
    if command -v ss >/dev/null 2>&1; then
        if ss -ltnH "sport = :$port" 2>/dev/null | grep -q .; then
            if docker ps --format '{{.Names}} {{.Ports}}' 2>/dev/null | grep -q "marketsim-nginx.*:$port->"; then ok "port $port is held by marketsim-nginx (an existing deployment)"
            else fail "port $port is already in use by another program (nginx publishes 80/443)"; fi
        else ok "port $port is free"; fi
    fi
done
if command -v timedatectl >/dev/null 2>&1; then
    if [ "$(timedatectl show -p NTPSynchronized --value 2>/dev/null)" = yes ]; then ok "clock is synchronised (NTP)"
    else warn "clock is NOT NTP-synchronised: TLS validity, session cookies and the MMTP date/time fields depend on it (point chrony/timesyncd at your internal time source)"; fi
fi
if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -q 'Status: active'; then
    ufw status 2>/dev/null | grep -qE '(^|\s)(443|443/tcp)\s' && ok "ufw is active and allows 443" || warn "ufw is active: allow 443 (and 80) or users cannot reach the site. NOTE: Docker-published ports bypass ufw anyway"
fi

hdr "Kernel settings (Redis / Redpanda)"
oc="$(cat /proc/sys/vm/overcommit_memory 2>/dev/null || echo ?)"
aio="$(cat /proc/sys/fs/aio-max-nr 2>/dev/null || echo 0)"
NEED_FIX=0
[ "$oc" = 1 ] && ok "vm.overcommit_memory=1" || { warn "vm.overcommit_memory=$oc (Redis wants 1: background saves/AOF rewrites can fail under memory pressure)"; NEED_FIX=1; }
[ "$aio" -ge 1048576 ] 2>/dev/null && ok "fs.aio-max-nr=$aio" || { warn "fs.aio-max-nr=$aio (Redpanda wants >= 1048576)"; NEED_FIX=1; }
if [ "$FIX" = 1 ] && [ "$NEED_FIX" = 1 ]; then
    if [ "$(id -u)" != 0 ]; then fail "--fix needs root: sudo $0 --fix"
    else
        printf 'vm.overcommit_memory = 1\nfs.aio-max-nr = 1048576\n' > /etc/sysctl.d/99-marketsim.conf
        sysctl --system >/dev/null 2>&1 && ok "applied and persisted in /etc/sysctl.d/99-marketsim.conf" || warn "wrote /etc/sysctl.d/99-marketsim.conf but 'sysctl --system' reported a problem"
    fi
elif [ "$NEED_FIX" = 1 ]; then
    [ "$QUIET" = 1 ] || echo "        -> fix:  sudo $0 --fix"
fi

echo
if [ "$BAD" -gt 0 ]; then echo "RESULT: $BAD blocking problem(s), $WARNS warning(s). Fix the FAIL lines before installing."; exit 1; fi
if [ "$WARNS" -gt 0 ]; then echo "RESULT: ready ($WARNS warning(s) above)."; else echo "RESULT: ready."; fi
exit 0
