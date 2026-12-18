#!/usr/bin/env bash
# resourcectl.sh -- dedicate CPU / RAM to every container from one config file.
#   ./resourcectl.sh show     host size, computed plan, and what each running container actually has
#   ./resourcectl.sh plan     print the values that WOULD be written (no change)
#   ./resourcectl.sh apply    write them into docker/.env (managed block) and recreate the changed containers
# Source of truth: docker/resources.conf. The Monitoring tab shows the same numbers live (limit vs usage).
set -Eeuo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
CONF=resources.conf; ENV_FILE=.env
B='# BEGIN resourcectl (generated -- edit resources.conf, not this block)'; E='# END resourcectl'
[ -f "$CONF" ] || { echo "!! $CONF missing" >&2; exit 1; }
# shellcheck disable=SC1090
. "$CONF"
HOST_RAM_MB="${HOST_RAM_MB:-$(awk '/MemTotal/{printf "%d",$2/1024}' /proc/meminfo)}"
HOST_CPUS="${HOST_CPUS:-$(nproc)}"

compute() {
    local usable=$(( HOST_RAM_MB - RESERVE_RAM_MB )); [ "$usable" -ge 2048 ] || usable=2048
    local cpus=$(( HOST_CPUS - RESERVE_CPUS )); [ "$cpus" -ge 1 ] || cpus=1
    local tot=$(( SHARE_BACKEND*4 + SHARE_REDIS + SHARE_POSTGRES + SHARE_GUACD + SHARE_NGINX + SHARE_MONITORING ))
    [ "$tot" -le 100 ] || { echo "!! memory shares sum to $tot% (> 100)" >&2; exit 1; }
    mb() { echo $(( usable * $1 / 100 )); }
    local be redis pg gd ng mon
    be=$(mb "$SHARE_BACKEND"); redis=$(mb "$SHARE_REDIS"); pg=$(mb "$SHARE_POSTGRES")
    gd=$(mb "$SHARE_GUACD"); ng=$(mb "$SHARE_NGINX"); mon=$(mb "$SHARE_MONITORING")
    be=${OVERRIDE_BACKEND_MEM_MB:-$be}; redis=${OVERRIDE_REDIS_MEM_MB:-$redis}; pg=${OVERRIDE_POSTGRES_MEM_MB:-$pg}; gd=${OVERRIDE_GUACD_MEM_MB:-$gd}
    [ "$ng" -le 256 ] || ng=256; [ "$mon" -le 6144 ] || mon=6144
    [ "$be" -ge 768 ] || be=768; [ "$ng" -ge 64 ] || ng=64; [ "$gd" -ge 512 ] || gd=512
    [ "$pg" -ge 512 ] || pg=512; [ "$redis" -ge 512 ] || redis=512
    # CPU ceilings: a backend is one event loop + a thread pool; give it half the cores (min 1.5). guacd encodes every open
    # desktop's picture: a third of the cores (min 1)
    local be_c pg_c gd_c
    be_c=${OVERRIDE_BACKEND_CPUS:-$(awk -v c="$cpus" 'BEGIN{v=c/2; if(v<1.5)v=1.5; if(v>c)v=c; printf "%.1f",v}')}
    pg_c=$(awk -v c="$cpus" 'BEGIN{v=c/3; if(v<1)v=1; if(v>c)v=c; printf "%.1f",v}')
    gd_c=$(awk -v c="$cpus" 'BEGIN{v=c/3; if(v<1)v=1; if(v>c)v=c; printf "%.1f",v}')
    cat <<OUT
BACKEND_MEM=${be}m
BACKEND_CPUS=${be_c}
REDIS_MEM_LIMIT=${redis}m
REDIS_MAXMEMORY=$(( redis * 65 / 100 ))mb   # 65%: an AOF rewrite / RDB fork needs headroom (copy-on-write) above the data
REDIS_CPUS=1.5
POSTGRES_MEM=${pg}m
POSTGRES_CPUS=${pg_c}
POSTGRES_SHM=$(( pg / 8 ))m
PG_SHARED_BUFFERS=$(( pg / 4 ))MB
PG_EFFECTIVE_CACHE=$(( pg * 70 / 100 ))MB
PG_WORK_MEM=$(( pg / 200 > 4 ? (pg / 200 > 32 ? 32 : pg / 200) : 4 ))MB
GUACD_MEM=${gd}m
GUACD_CPUS=${gd_c}
NGINX_MEM=${ng}m
PROMETHEUS_MEM=$(( mon * 55 / 100 ))m
GRAFANA_MEM=$(( mon * 45 / 100 ))m
OUT
}

case "${1:-show}" in
    plan) echo "# host: ${HOST_RAM_MB} MB RAM, ${HOST_CPUS} cores"; [ "${MODE:-auto}" = auto ] && compute || echo "# MODE=manual: nothing computed" ;;
    apply)
        [ -f "$ENV_FILE" ] || { echo "!! $ENV_FILE missing (run ./bootstrap-secrets.sh)" >&2; exit 1; }
        tmp="$(mktemp)"; awk -v b="$B" -v e="$E" '$0==b{skip=1} !skip{print} $0==e{skip=0}' "$ENV_FILE" > "$tmp"
        { cat "$tmp"; [ -n "$(tail -c1 "$tmp")" ] && echo; echo "$B"; [ "${MODE:-auto}" = auto ] && compute
          echo "$E"; } > "$ENV_FILE.new"
        mv "$ENV_FILE.new" "$ENV_FILE"; chmod 600 "$ENV_FILE"; rm -f "$tmp"
        echo "==> written to docker/.env"
        if command -v docker >/dev/null && docker compose version >/dev/null 2>&1 && [ -z "${NO_RECREATE:-}" ]; then
            docker compose -f docker-compose.yml up -d --no-build --pull never
        fi ;;
    show)
        echo "host: ${HOST_RAM_MB} MB RAM, ${HOST_CPUS} cores   (reserve ${RESERVE_RAM_MB} MB / ${RESERVE_CPUS} cores)"
        echo "--- plan (${MODE:-auto}) ---"; [ "${MODE:-auto}" = auto ] && compute | sed 's/^/  /'
        if command -v docker >/dev/null && docker info >/dev/null 2>&1; then
            echo "--- running containers: memory limit / cpu limit ---"
            docker ps --format '{{.Names}}' | sort | while read -r n; do
                docker inspect -f '{{.Name}} mem={{if .HostConfig.Memory}}{{div .HostConfig.Memory 1048576}}MB{{else}}unlimited{{end}} cpus={{if .HostConfig.NanoCpus}}{{printf "%.1f" (div (float64 .HostConfig.NanoCpus) 1e9)}}{{else}}unlimited{{end}}' "$n" 2>/dev/null || true
            done
        fi ;;
    *) sed -n '2,6p' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac
