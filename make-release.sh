#!/usr/bin/env bash
# make-release.sh -- ONE command, ONE output file. Meant for Jenkins/GitLab (also works by hand).
#
#   ./make-release.sh [--version V] [--out DIR] [--lite] [--prereqs-source docker|ubuntu] [--skip-prereqs] [--with-data]
#
# Produces   <out>/marketsim-release_<V>.tar.gz   (+ .sha256)   -- the only artefact you have to carry to a server.
# On ANY server, after `tar xzf` + `cd marketsim-release_<V>`, the same command does the right thing:
#
#       ./install.sh --dir /opt/marketsim --host <ip-or-dns>
#
#   1 raw Ubuntu 24.04, no Docker        -> installs Docker + Compose from the carried packages, then a FIRST install
#   2 Docker + Compose already there     -> FIRST install
#   3 Market Simulator already installed -> UPDATE (database, secrets, certificate, .env are kept; verified backup first)
#   (the plan is printed first; `./install.sh --plan` only prints it)
#
# By default the package carries EVERYTHING (all images + the Docker packages), so it works for every case above and also when a
# third-party image version changed.  --lite = application images + release files only (small; updates only, server needs Docker).
#
# Container engine: real Docker, or Podman (Oracle Linux / RHEL build agents). With Podman a `docker` shim is put on PATH for
# this run only (podman + a compose provider: `dnf install podman podman-docker docker-compose` or podman-compose).
set -Eeuo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; cd "$HERE"
die() { echo "!! $*" >&2; exit 1; }
say() { echo "==> $*"; }
VERSION=""; OUT="$HERE/build"; LITE=0; PASS=()
while [ $# -gt 0 ]; do
    case "$1" in
        --version) VERSION="${2:?version}"; shift ;;
        --out) OUT="${2:?dir}"; shift ;;
        --lite) LITE=1 ;;
        -h|--help) sed -n '2,/^set -E/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) PASS+=("$1") ;;
    esac; shift
done

# ---- container engine ---------------------------------------------------------------------------------------------------
SHIM=""
if ! command -v docker >/dev/null 2>&1 || docker --version 2>/dev/null | grep -qi podman; then
    command -v podman >/dev/null 2>&1 || die "neither docker nor podman found on this machine"
    say "Using Podman through a temporary 'docker' shim ($(podman --version))"
    SHIM="$(mktemp -d)"; trap '[ -z "$SHIM" ] || rm -rf "$SHIM"' EXIT
    printf '#!/bin/sh\nexec podman "$@"\n' > "$SHIM/docker"; chmod 755 "$SHIM/docker"; export PATH="$SHIM:$PATH"
    export BUILDAH_FORMAT=docker PODMAN_IGNORE_CGROUPSV1_WARNING=1
fi
docker compose version >/dev/null 2>&1 || die "'docker compose' does not work (Podman: install podman-compose or docker-compose and the compose provider)"
command -v python3 >/dev/null || die "python3 is required"

# ---- version ------------------------------------------------------------------------------------------------------------
if [ -z "$VERSION" ]; then
    br="${BRANCH_NAME:-${GIT_BRANCH:-$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo local)}}"; br="$(echo "${br##*/}" | tr -c 'A-Za-z0-9.\n' '-' | cut -c1-20)"
    sha="$(git rev-parse --short=7 HEAD 2>/dev/null || echo nogit)"
    VERSION="$(date +%Y%m%d-%H%M)-${br}-${sha}${BUILD_NUMBER:+-b$BUILD_NUMBER}"
fi
[[ "$VERSION" =~ ^[A-Za-z0-9._-]+$ ]] || die "version '$VERSION' may only contain letters, digits, . _ -"
say "Release version: $VERSION"

# ---- build --------------------------------------------------------------------------------------------------------------
chmod +x ./*.sh docker/*.sh 2>/dev/null || true
mkdir -p "$OUT"; OUT="$(cd "$OUT" && pwd)"
STAGE="$(mktemp -d "$OUT/.release.XXXXXX")"; trap 'rm -rf "$STAGE"; [ -z "$SHIM" ] || rm -rf "$SHIM"' EXIT
if [ "$LITE" = 1 ]; then
    ./make-transfer-package.sh --update --version "$VERSION" --out "$STAGE" "${PASS[@]+"${PASS[@]}"}"
else
    ./make-transfer-package.sh --version "$VERSION" --out "$STAGE" "${PASS[@]+"${PASS[@]}"}"
fi
FOLDER="$(ls -d "$STAGE"/marketsim-transfer_* | head -n1)"; [ -d "$FOLDER" ] || die "no transfer folder produced"
NAME="marketsim-release_${VERSION}"
mv "$FOLDER" "$STAGE/$NAME"
cp -p release-install.sh "$STAGE/$NAME/install.sh"; chmod 755 "$STAGE/$NAME/install.sh"
cat > "$STAGE/$NAME/RELEASE-INFO.txt" <<TXT
version:   $VERSION
built:     $(date -Is)
git:       $(git rev-parse HEAD 2>/dev/null || echo n/a)  branch: ${BRANCH_NAME:-${GIT_BRANCH:-$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo n/a)}}
content:   $([ "$LITE" = 1 ] && echo "LITE (application images + release files; updates only)" || echo "FULL (all images + Docker/Compose packages for Ubuntu 24.04)")
engine:    $(docker --version 2>/dev/null | head -n1)
TXT
( cd "$STAGE/$NAME" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS )
say "Packing (this can take a few minutes: the images are already compressed)"
tar -C "$STAGE" -cf - "$NAME" | gzip -1 > "$OUT/$NAME.tar.gz"
( cd "$OUT" && sha256sum "$NAME.tar.gz" > "$NAME.tar.gz.sha256" )
rm -rf "$STAGE"; trap - EXIT; [ -z "$SHIM" ] || rm -rf "$SHIM"
echo; say "Done: $OUT/$NAME.tar.gz  ($(du -sh "$OUT/$NAME.tar.gz" | cut -f1))"
echo "    On the server:  sha256sum -c $NAME.tar.gz.sha256 && tar xzf $NAME.tar.gz && cd $NAME && ./install.sh --dir /opt/marketsim --host <ip>"
