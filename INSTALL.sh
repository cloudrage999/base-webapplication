#!/usr/bin/env bash
# INSTALL.sh -- run on the OFFLINE Ubuntu 24.04 server, from the extracted/copied marketsim-transfer_* folder.
#
#   ./INSTALL.sh [--dir DIR] [--host IP-or-NAME] [--seed] [--enable-hubd] [--tune] [--yes] [...importer options]
#
# 1 verifies SHA256SUMS            2 installs Docker + Compose from the carried packages if absent (needs sudo)
# 3 [--tune] applies kernel settings 4 runs preflight-check.sh      5 unpacks the bundle and runs import-on-offline.sh
# Every option it does not know is passed to import-on-offline.sh (see its --help). Safe to re-run.
set -Eeuo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; cd "$HERE"
say()  { printf '==> %s\n' "$*"; }
die()  { printf '!! %s\n' "$*" >&2; exit 1; }
TUNE=0; ARGS=()
for a in "$@"; do case "$a" in --tune) TUNE=1 ;; -h|--help) sed -n '2,/^set -E/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit 0 ;; *) ARGS+=("$a") ;; esac; done

say "Verifying the package"
[ -f SHA256SUMS ] && sha256sum -c --quiet SHA256SUMS || die "checksum mismatch or SHA256SUMS missing: copy the folder again"
LOGIN="${SUDO_USER:-$(id -un)}"
SUDO=""; [ "$(id -u)" = 0 ] || SUDO="sudo"

if ! { command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; }; then
    PRE="$(ls marketsim-prereqs_*.tar.gz 2>/dev/null | head -n1 || true)"
    [ -n "$PRE" ] || die "Docker / Compose are not installed and this package has no marketsim-prereqs_*.tar.gz (build it without --skip-prereqs)"
    say "Docker is not installed: installing it from $PRE (no network needed)"
    [ -f "${PRE}.sha256" ] && sha256sum -c --quiet "${PRE}.sha256" 2>/dev/null || true
    rm -rf .prereqs && mkdir .prereqs && tar xzf "$PRE" -C .prereqs
    $SUDO "$(echo .prereqs/marketsim-prereqs_*)/install-prereqs.sh" --user "$LOGIN"
    rm -rf .prereqs
else
    say "Docker + Compose already installed: $(docker --version)"
fi

if [ "$TUNE" = 1 ]; then say "Applying kernel settings"; $SUDO ./preflight-check.sh --fix --quiet || true; fi

# the docker group membership only applies to NEW login sessions: continue inside the group when needed
if ! docker info >/dev/null 2>&1 && [ "$(id -u)" != 0 ]; then
    if id -nG "$LOGIN" | tr ' ' '\n' | grep -qx docker && command -v sg >/dev/null; then
        say "Continuing inside the 'docker' group"
        # shellcheck disable=SC2145
        exec sg docker -c "$(printf '%q ' "$HERE/INSTALL.sh" "${ARGS[@]}")"
    fi
    die "your user cannot use Docker yet: log out and in again (or run: newgrp docker), then re-run ./INSTALL.sh"
fi

say "Preflight"
./preflight-check.sh --quiet || die "fix the FAIL lines above and re-run ./INSTALL.sh   (kernel settings: ./INSTALL.sh --tune)"

BUNDLE="$(ls offline-bundle_*.tar.gz 2>/dev/null | head -n1 || true)"; [ -n "$BUNDLE" ] || die "no offline-bundle_*.tar.gz in $HERE"
NAME="${BUNDLE%.tar.gz}"
if [ ! -d "$NAME" ]; then say "Unpacking $BUNDLE"; tar xzf "$BUNDLE"; fi
cd "$NAME"
say "Running the importer"
exec ./import-on-offline.sh "${ARGS[@]+"${ARGS[@]}"}" --skip-preflight
