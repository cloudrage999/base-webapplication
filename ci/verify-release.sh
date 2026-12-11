#!/usr/bin/env bash
# Sanity-checks the finished package without installing it: checksum, required files, inner checksums, install.sh --plan.
set -Eeuo pipefail
f="$(ls $1 | head -n1)"; [ -f "$f" ] || { echo "no package"; exit 1; }
( cd "$(dirname "$f")" && sha256sum -c "$(basename "$f").sha256" )
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
tar xzf "$f" -C "$T"; d="$(ls -d "$T"/marketsim-release_*)"
for x in install.sh INSTALL.sh preflight-check.sh RELEASE-INFO.txt SHA256SUMS; do [ -e "$d/$x" ] || { echo "missing $x"; exit 1; }; done
ls "$d"/offline-bundle_*.tar.gz >/dev/null
( cd "$d" && sha256sum -c --quiet SHA256SUMS )
( cd "$d" && bash install.sh --plan | sed 's/^/  /' ) || true
cat "$d/RELEASE-INFO.txt"; ls -lh "$f"
