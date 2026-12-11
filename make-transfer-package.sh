#!/usr/bin/env bash
# make-transfer-package.sh -- run on the ONLINE machine, from the project root. Produces ONE folder to copy to the
# offline server (USB disk, scp, ...) that contains everything needed to go from a RAW Ubuntu 24.04 to a running stack:
#
#   marketsim-transfer_<version>/
#     marketsim-prereqs_ubuntu24.04_*.tar.gz   Docker Engine + Compose v2 + openssl/curl/ca-certificates (offline apt repo)
#     offline-bundle_<version>.tar.gz          all application + third-party images, compose/nginx/monitoring files, scripts
#     preflight-check.sh  INSTALL.sh  README.txt  SHA256SUMS
#
#   ./make-transfer-package.sh                       first install, no data      (= export-for-offline.sh --first-install)
#   ./make-transfer-package.sh --with-data           first install carrying THIS machine's database + ENCRYPTION_KEY
#   ./make-transfer-package.sh --update              app-only update bundle, no prerequisites (small)
#   ./make-transfer-package.sh --prereqs-source ubuntu   use Ubuntu's own docker.io + docker-compose-v2 packages
#                                                    (if download.docker.com is blocked for you)
#   ./make-transfer-package.sh --skip-prereqs        server already has Docker
#   ./make-transfer-package.sh --out /media/usb      where to create the folder (default: the project root)
#   any other option is passed to export-for-offline.sh (--version V, --with-state, --skip-build, ...)
#
# Needs here: docker (daemon running, internet), and what export-for-offline.sh needs (npm for a stale frontend, python3).
# Behind a TLS-intercepting proxy: PIP_EXTRA_ARGS="--trusted-host pypi.org --trusted-host files.pythonhosted.org" (docker/.env or env).
set -Eeuo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; cd "$HERE"
die() { echo "!! $*" >&2; exit 1; }
SRC=docker; PREREQS=1; OUT="$HERE"; MODE=--first-install; PASS=()
while [ $# -gt 0 ]; do
    case "$1" in
        --prereqs-source) SRC="${2:?docker|ubuntu}"; shift ;;
        --skip-prereqs) PREREQS=0 ;;
        --update) MODE=""; PREREQS=0 ;;
        --out) OUT="${2:?directory}"; shift ;;
        -h|--help) sed -n '2,/^set -E/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) PASS+=("$1") ;;
    esac; shift
done
for f in export-for-offline.sh import-on-offline.sh manage.sh preflight-check.sh INSTALL.sh; do [ -f "$f" ] || die "$f not found in $HERE"; done
[ "$PREREQS" = 0 ] || for f in export-prereqs.sh install-prereqs.sh prereqs-fetch-inner.sh; do [ -f "$f" ] || die "$f not found in $HERE"; done
mkdir -p "$OUT"; OUT="$(cd "$OUT" && pwd)"
STAGE="$(mktemp -d "$OUT/.transfer.XXXXXX")"; trap 'rm -rf "$STAGE"' EXIT

echo "==> [1/3] Application bundle"
# shellcheck disable=SC2086
./export-for-offline.sh $MODE "${PASS[@]+"${PASS[@]}"}" --out "$STAGE"
BUNDLE="$(ls "$STAGE"/offline-bundle_*.tar.gz | head -n1)"; [ -f "$BUNDLE" ] || die "export produced no bundle"
VERSION="$(basename "$BUNDLE" .tar.gz)"; VERSION="${VERSION#offline-bundle_}"

if [ "$PREREQS" = 1 ]; then
    echo "==> [2/3] Docker prerequisites for Ubuntu 24.04 (built inside an ubuntu:24.04 container)"
    ./export-prereqs.sh --source "$SRC" --out "$STAGE"
else
    echo "==> [2/3] Prerequisites: skipped"
fi

echo "==> [3/3] Assembling"
FINAL="$OUT/marketsim-transfer_${VERSION}"; [ -e "$FINAL" ] && die "$FINAL already exists"
cp -p preflight-check.sh INSTALL.sh "$STAGE/"; chmod 755 "$STAGE/preflight-check.sh" "$STAGE/INSTALL.sh"
cat > "$STAGE/README.txt" <<TXT
Market Simulator transfer package ${VERSION}

On the offline Ubuntu 24.04 server (as your normal admin user, in this folder):

    ./preflight-check.sh                      # optional: what is missing? (read-only)
    ./INSTALL.sh --dir /opt/marketsim --host <server-ip-or-dns>
    #   add --seed          if this package was built with --with-data
    #   add --enable-hubd   to let the Go daemon (hubd) own the hub sockets and push responses to respd
    #   add --tune          to apply the kernel settings Redis/Redpanda want (needs sudo)
    #   add --yes           to skip the questions

INSTALL.sh verifies the checksums, installs Docker + Compose from the carried packages if they are missing,
runs the preflight check, then runs import-on-offline.sh. Re-running it is safe; the same command also updates.
Afterwards back up the secrets:  /opt/marketsim/docker/secretsctl.sh backup /safe/place/marketsim-secrets.enc
TXT
( cd "$STAGE" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS )
mv "$STAGE" "$FINAL"; trap - EXIT
echo; echo "==> Done: $FINAL  ($(du -sh "$FINAL" | cut -f1))"
echo "    Copy the whole folder to the server, then:  cd $(basename "$FINAL") && ./INSTALL.sh --dir /opt/marketsim --host <server-ip>"
