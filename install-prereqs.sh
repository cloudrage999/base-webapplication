#!/usr/bin/env bash
# install-prereqs.sh -- run on the OFFLINE Ubuntu 24.04 server, from the extracted marketsim-prereqs_* folder:
#
#   sudo ./install-prereqs.sh [--user LOGIN] [--no-start] [--force]
#
# Installs Docker Engine + the Compose v2 plugin from the packages in debs/ (a local apt repository, so apt resolves
# versions itself and never downgrades what the server already has). Nothing is downloaded. If Docker and
# `docker compose` already work it does nothing and says so.
#
#   --user LOGIN   add LOGIN to the 'docker' group (default: the user who ran sudo). Log out/in afterwards.
#   --no-start     do not enable/start the services (also the default where systemd is not running)
#   --force        install even if the OS is not Ubuntu 24.04 / Docker is already present / another flavour is installed

set -Eeuo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
USER_ADD="${SUDO_USER:-}"; START=1; FORCE=0
say() { printf '==> %s\n' "$*"; }
note() { printf '    %s\n' "$*"; }
die() { printf '!! %s\n' "$*" >&2; exit 1; }
while [ $# -gt 0 ]; do
    case "$1" in
        --user) USER_ADD="${2:?login}"; shift ;;
        --no-start) START=0 ;;
        --force) FORCE=1 ;;
        -h|--help) sed -n '2,/^set -E/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) die "unknown option $1" ;;
    esac; shift
done
[ "$(id -u)" = 0 ] || exec sudo -E "$0" "$@"

. /etc/os-release
BUILT_FOR="$(sed -n 's/^source=.*ubuntu=\([0-9.]*\).*/\1/p' "$HERE/MANIFEST.txt" | head -n1)"; BUILT_FOR="${BUILT_FOR:-24.04}"
if [ "${ID:-}" != ubuntu ] || [ "${VERSION_ID:-}" != "$BUILT_FOR" ]; then
    [ "$FORCE" = 1 ] || die "these packages are for Ubuntu $BUILT_FOR; this is ${PRETTY_NAME:-unknown}. Build the set for this release: ./export-prereqs.sh --ubuntu ${VERSION_ID:-<version>}  (or --force to try anyway)"
fi
[ "$(dpkg --print-architecture)" = "$(sed -n 's/^source=.*arch=\([a-z0-9]*\).*/\1/p' "$HERE/MANIFEST.txt" | head -n1)" ] || \
    die "CPU architecture differs from the one these packages were built for (see MANIFEST.txt)"

if command -v docker >/dev/null && docker compose version >/dev/null 2>&1 && [ "$FORCE" = 0 ]; then
    say "Docker and 'docker compose' are already installed -- nothing to do"
    note "$(docker --version)   /   $(docker compose version)"
    exit 0
fi

say "Verifying the package set"
( cd "$HERE" && sha256sum -c --quiet SHA256SUMS ) || die "checksum mismatch -- the prerequisites archive was damaged in transfer. Copy it again."
mapfile -t PKGS < "$HERE/PACKAGES"
# another Docker flavour installed? apt would REMOVE it (docker-ce conflicts with docker.io) -- do not do that silently
for other in docker.io docker-ce podman-docker; do
    if dpkg -s "$other" >/dev/null 2>&1 && ! printf '%s\n' "${PKGS[@]}" | grep -qx "$other"; then
        [ "$FORCE" = 1 ] || die "package '$other' is installed and conflicts with this set (${PKGS[*]}). Remove it first or use --force."
    fi
done

say "Installing from the local repository (no network)"
SRC="$(mktemp)"; trap 'rm -f "$SRC"' EXIT
echo "deb [trusted=yes] file:$HERE/debs ./" > "$SRC"
APT=(-o "Dir::Etc::sourcelist=$SRC" -o Dir::Etc::sourceparts=/dev/null -o APT::Get::List-Cleanup=0 -o Acquire::Languages=none
     -o APT::Sandbox::User=root)   # root: the _apt user cannot read a folder extracted under /root or a 700 home
export DEBIAN_FRONTEND=noninteractive
apt-get "${APT[@]}" update -q
apt-get "${APT[@]}" install -y -q --no-install-recommends "${PKGS[@]}" openssl curl ca-certificates

if [ "$START" = 1 ] && [ -d /run/systemd/system ]; then
    say "Enabling and starting the Docker services"
    systemctl enable --now containerd docker
else
    note "services not started (--no-start, or systemd is not running)"
fi
if [ -n "$USER_ADD" ] && [ "$USER_ADD" != root ] && id "$USER_ADD" >/dev/null 2>&1; then
    usermod -aG docker "$USER_ADD"; note "added $USER_ADD to the 'docker' group (log out and in again, or run: newgrp docker)"
else
    note "no login added to the 'docker' group (use --user LOGIN); root can use docker directly"
fi

say "Checking"
docker --version; docker compose version
if [ "$START" = 1 ] && [ -d /run/systemd/system ]; then docker info >/dev/null 2>&1 && note "docker daemon answers" || die "docker is installed but the daemon does not answer: systemctl status docker"; fi
missing=""; for t in openssl sha256sum awk flock; do command -v "$t" >/dev/null || missing="$missing $t"; done
[ -z "$missing" ] || note "!! still missing tools the importer needs:$missing"
echo
[ -x "$HERE/preflight-check.sh" ] && note "check the rest of the server (disk, ports, clock, kernel settings):  $HERE/preflight-check.sh"
say "Done. Next:  cd <offline-bundle folder> && ./import-on-offline.sh --dir /opt/marketsim --host <server-ip>"
