#!/usr/bin/env bash
# export-prereqs.sh -- run on the ONLINE machine. Builds a tarball that installs Docker Engine + the Compose v2
# plugin (and the few tools the importer needs) on a RAW Ubuntu 24.04 server with no internet and nothing installed.
#
#   ./export-prereqs.sh                     official Docker packages (docker-ce, containerd.io, docker-compose-plugin)
#   ./export-prereqs.sh --source ubuntu     Ubuntu's own packages (docker.io, docker-compose-v2) -- older, but only
#                                           needs Ubuntu's archive; use it if download.docker.com is blocked for you
#   ./export-prereqs.sh --ubuntu 23.10      the SERVER's Ubuntu release (22.04, 23.04, 23.10, 24.04; default 24.04). EOL releases
#                                           (23.x) are fetched from old-releases.ubuntu.com automatically
#   ./export-prereqs.sh --no-container      run directly on an Ubuntu 24.04 machine (needs root) instead of in a container
#   ./export-prereqs.sh --out DIR
#
# WHY A CONTAINER: the packages must match the SERVER's release (24.04 "noble"), not this machine's (you said Ubuntu
# 23.x, which would hand out the wrong package versions). The download therefore runs inside an ubuntu:$UBU
# container, whose minimal base lets apt compute exactly which extra packages a bare 24.04 needs.
# Needs on this machine: docker (daemon running) and internet. Output:
#   marketsim-prereqs_ubuntu24.04_<arch>_<source>_<date>.tar.gz  (+ .sha256)
# On the server:  tar xzf <that file> && cd marketsim-prereqs_* && sudo ./install-prereqs.sh

set -Eeuo pipefail
SOURCE=docker; OUT_BASE="$(pwd)"; USE_CONTAINER=1; PLATFORM="linux/amd64"; UBU=24.04
die() { echo "!! $*" >&2; exit 1; }
while [ $# -gt 0 ]; do
    case "$1" in
        --source) SOURCE="${2:?docker|ubuntu}"; shift ;;
        --out) OUT_BASE="${2:?directory}"; shift ;;
        --no-container) USE_CONTAINER=0 ;;
        --platform) PLATFORM="${2:?}"; shift ;;
        --ubuntu) UBU="${2:?22.04|23.04|23.10|24.04}"; shift ;;
        -h|--help) sed -n '2,/^set -E/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) die "unknown option $1" ;;
    esac; shift
done
case "$UBU" in 22.04) CODENAME=jammy ;; 23.04) CODENAME=lunar ;; 23.10) CODENAME=mantic ;; 24.04) CODENAME=noble ;; *) die "--ubuntu must be 22.04, 23.04, 23.10 or 24.04" ;; esac
case "$SOURCE" in docker|ubuntu) ;; *) die "--source must be docker or ubuntu" ;; esac
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[ -f "$HERE/prereqs-fetch-inner.sh" ] && [ -f "$HERE/install-prereqs.sh" ] || die "prereqs-fetch-inner.sh / install-prereqs.sh must sit next to this script"
mkdir -p "$OUT_BASE"; OUT_BASE="$(cd "$OUT_BASE" && pwd)"
case "$PLATFORM" in linux/amd64) ARCH=amd64 ;; linux/arm64) ARCH=arm64 ;; *) die "unsupported platform $PLATFORM" ;; esac
NAME="marketsim-prereqs_ubuntu${UBU}_${ARCH}_${SOURCE}_$(date +%Y%m%d)"
W="$OUT_BASE/$NAME"; [ -e "$W" ] && die "$W already exists"; mkdir -p "$W"
trap 'rc=$?; [ $rc -ne 0 ] && { rm -rf "$W"; echo "!! failed -- partial output removed" >&2; }; exit $rc' EXIT

if [ "$USE_CONTAINER" = 1 ]; then
    command -v docker >/dev/null && docker info >/dev/null 2>&1 || die "docker is not usable here (start the daemon), or use --no-container on an Ubuntu 24.04 machine"
    echo "==> Downloading packages inside an ubuntu:$UBU container ($SOURCE)"
    docker run --rm --platform "$PLATFORM" -e SOURCE="$SOURCE" -e OUT=/out -e CODENAME="$CODENAME" -e UBU="$UBU" \
        -v "$W:/out" -v "$HERE/prereqs-fetch-inner.sh:/inner.sh:ro" ubuntu:$UBU bash /inner.sh
    # the container wrote as root: hand the files back to the caller
    docker run --rm -v "$W:/out" ubuntu:$UBU chown -R "$(id -u):$(id -g)" /out
else
    [ "$(id -u)" = 0 ] || die "--no-container needs root"
    echo "==> Downloading packages on this Ubuntu 24.04 machine ($SOURCE)"
    SOURCE="$SOURCE" OUT="$W" CODENAME="$CODENAME" UBU="$UBU" bash "$HERE/prereqs-fetch-inner.sh"
fi

cp "$HERE/install-prereqs.sh" "$W/install-prereqs.sh"; chmod 755 "$W/install-prereqs.sh"
[ -f "$HERE/preflight-check.sh" ] && { cp "$HERE/preflight-check.sh" "$W/preflight-check.sh"; chmod 755 "$W/preflight-check.sh"; }
( cd "$W" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS )
tar czf "$OUT_BASE/$NAME.tar.gz" -C "$OUT_BASE" "$NAME"; rm -rf "$W"
( cd "$OUT_BASE" && sha256sum "$NAME.tar.gz" > "$NAME.tar.gz.sha256" )
trap - EXIT
echo; echo "==> Done: $OUT_BASE/$NAME.tar.gz  ($(du -h "$OUT_BASE/$NAME.tar.gz" | cut -f1))"
echo "    Copy it (and the .sha256) to the server together with the offline-bundle, then there:"
echo "      tar xzf $NAME.tar.gz && cd $NAME && sudo ./install-prereqs.sh --user <your-login>"
