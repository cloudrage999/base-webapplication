#!/usr/bin/env bash
# export-native.sh -- run on the ONLINE machine. Builds ONE tarball that installs Market Simulator WITHOUT Docker on a raw,
# offline Ubuntu server: PostgreSQL, Redis, nginx, a Python venv with every wheel, the Go daemons (respd/hubd), systemd units.
#
#   ./export-native.sh --ubuntu 24.04            the SERVER's release: 22.04 | 23.04 | 23.10 | 24.04   (default 24.04)
#   ./export-native.sh --ubuntu 23.10 --out ~/transfer
#   options: --skip-frontend-build   use the existing frontend-src/dist
#            --no-go                 do not build respd/hubd (install-native.sh then runs without them: not recommended)
#            --index URL             package index for the wheels (default $PIP_INDEX_URL or https://pypi.org/simple)
#
# The packages and wheels must match the SERVER's Ubuntu (its Python: 22.04=3.10, 23.x=3.11, 24.04=3.12), not this machine's, so
# the OS packages are downloaded inside an ubuntu:<release> container (needs Docker HERE, only here) and the wheels are chosen
# for that Python. Output: marketsim-native_ubuntu<rel>_<arch>_<date>.tar.gz (+ .sha256).
# On the server:  tar xzf <file> && cd marketsim-native_* && sudo ./install-native.sh --host <server-ip>
set -Eeuo pipefail
UBU=24.04; OUT_BASE="$(pwd)"; SKIP_FE=0; NO_GO=0; INDEX="${PIP_INDEX_URL:-https://pypi.org/simple}"
die()  { echo "!! $*" >&2; exit 1; }
say()  { printf '==> %s\n' "$*"; }
while [ $# -gt 0 ]; do
    case "$1" in
        --ubuntu) UBU="${2:?}"; shift ;;
        --out) OUT_BASE="${2:?}"; shift ;;
        --skip-frontend-build) SKIP_FE=1 ;;
        --no-go) NO_GO=1 ;;
        --index) INDEX="${2:?}"; shift ;;
        -h|--help) sed -n '2,/^set -E/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) die "unknown option $1" ;;
    esac; shift
done
case "$UBU" in 22.04) CODENAME=jammy; PYV=3.10 ;; 23.04) CODENAME=lunar; PYV=3.11 ;; 23.10) CODENAME=mantic; PYV=3.11 ;; 24.04) CODENAME=noble; PYV=3.12 ;;
    *) die "--ubuntu must be 22.04, 23.04, 23.10 or 24.04" ;; esac
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; cd "$HERE"
for f in install-native.sh prereqs-fetch-inner.sh backend/requirements.lock docker/fetch-wheels.py docker/nginx.conf docker/generate_certs.sh; do [ -f "$f" ] || die "missing $f (run from the project root)"; done
mkdir -p "$OUT_BASE"; OUT_BASE="$(cd "$OUT_BASE" && pwd)"
ARCH=amd64; NAME="marketsim-native_ubuntu${UBU}_${ARCH}_$(date +%Y%m%d)"
W="$OUT_BASE/$NAME"; [ -e "$W" ] && die "$W already exists"; mkdir -p "$W"/{app,wheels,bin,conf}
trap 'rc=$?; [ $rc -ne 0 ] && { rm -rf "$W"; echo "!! failed -- partial output removed" >&2; }; exit $rc' EXIT

say "1/5 frontend"
fe_fresh=0
if [ -f frontend-src/dist/index.html ]; then
    if [ "$SKIP_FE" = 1 ] || [ -z "$(find frontend-src/src -newer frontend-src/dist/index.html -type f 2>/dev/null | head -1)" ]; then fe_fresh=1; fi
fi
if [ "$fe_fresh" = 0 ]; then
    [ "$SKIP_FE" = 1 ] && die "frontend-src/dist is missing; build it first"
    command -v npm >/dev/null || die "npm is needed to build the frontend (or build frontend-src/dist elsewhere and use --skip-frontend-build)"
    ( cd frontend-src && { [ -d node_modules ] || npm ci; } && npx vite build )
fi

say "2/5 python wheels for CPython $PYV (the server's python3 on Ubuntu $UBU)"
rc=0; for t in 1 2 3; do
    if python3 docker/fetch-wheels.py --python "$PYV" --dest "$W/wheels" --index "$INDEX"; then rc=0; break; else rc=$?; fi
    [ "$rc" = 3 ] && break; echo "   attempt $t incomplete, retrying"; sleep 5
done
[ "$rc" = 0 ] || die "could not fetch every wheel (see above; run docker/net-doctor.sh, or set PIP_INDEX_URL / use --index)"
# pins without hashes: the hashes in requirements.lock belong to the cp311 files; for this Python the SHA256SUMS next to the wheels is the check
python3 - backend/requirements.lock > "$W/conf/pins.txt" <<'PY'
import re,sys
for l in open(sys.argv[1]):
    m=re.match(r"^([A-Za-z0-9_.\-]+==[^\s\\]+)",l.strip())
    if m and not l.lstrip().startswith("#"): print(m.group(1))
PY

say "3/5 Go daemons (respd, hubd) -- static binaries"
if [ "$NO_GO" = 1 ]; then echo "   skipped (--no-go)"; else
    for d in respd hubd; do
        if command -v go >/dev/null; then
            ( cd tools/$d && CGO_ENABLED=0 GOOS=linux GOARCH=amd64 go build -trimpath -ldflags="-s -w" -o "$W/bin/$d" . )
        else
            command -v docker >/dev/null && docker info >/dev/null 2>&1 || die "need 'go' or a running docker to build $d (or --no-go)"
            docker run --rm -v "$HERE/tools/$d:/src:ro" -v "$W/bin:/out" -w /src -e CGO_ENABLED=0 -e GOFLAGS=-mod=mod golang:1.24-alpine \
                sh -c "cp -r /src /build && cd /build && go build -trimpath -ldflags='-s -w' -o /out/$d . && chmod 755 /out/$d"
            docker run --rm -v "$W/bin:/out" alpine chown -R "$(id -u):$(id -g)" /out
        fi
        echo "   built $d"
    done
fi

say "4/5 OS packages for Ubuntu $UBU ($CODENAME): postgresql redis nginx python3-venv ..."
command -v docker >/dev/null && docker info >/dev/null 2>&1 || die "docker is needed on THIS machine to download the packages for Ubuntu $UBU (the server needs none)"
docker run --rm --platform linux/amd64 -e SOURCE=native -e OUT=/out -e CODENAME="$CODENAME" -e UBU="$UBU" \
    -v "$W:/out" -v "$HERE/prereqs-fetch-inner.sh:/inner.sh:ro" ubuntu:"$UBU" bash /inner.sh
docker run --rm -v "$W:/out" ubuntu:"$UBU" chown -R "$(id -u):$(id -g)" /out

say "5/5 application files"
cp -a backend/app/. "$W/app/"; find "$W/app" -name __pycache__ -prune -exec rm -rf {} + ; rm -f "$W/app/dump.rdb"
mkdir -p "$W/app/static" "$W/scripts"; cp -a frontend-src/dist/. "$W/app/static/"
cp -a backend/scripts/. "$W/scripts/"; cp backend/schema.sql "$W/scripts/schema.sql"; find "$W/scripts" -name __pycache__ -prune -exec rm -rf {} +
cp docker/nginx.conf "$W/conf/nginx.conf"; cp docker/generate_certs.sh "$W/conf/generate_certs.sh"
cp install-native.sh "$W/"; chmod 755 "$W/install-native.sh" "$W/conf/generate_certs.sh"
[ -f preflight-check.sh ] && cp preflight-check.sh "$W/"
echo "${APP_VERSION:-$(date +%Y%m%d)}" > "$W/VERSION"; echo "$PYV" > "$W/PYTHON"
( cd "$W" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS )
tar czf "$OUT_BASE/$NAME.tar.gz" -C "$OUT_BASE" "$NAME"; rm -rf "$W"
( cd "$OUT_BASE" && sha256sum "$NAME.tar.gz" > "$NAME.tar.gz.sha256" )
trap - EXIT
echo; say "Done: $OUT_BASE/$NAME.tar.gz ($(du -h "$OUT_BASE/$NAME.tar.gz" | cut -f1))"
echo "    Copy it (+ .sha256) to the server, then:  tar xzf $NAME.tar.gz && cd $NAME && sudo ./install-native.sh --host <server-ip>"
