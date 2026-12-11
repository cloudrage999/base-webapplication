#!/usr/bin/env bash
# prereqs-fetch-inner.sh -- runs INSIDE an Ubuntu (CODENAME) environment (a container started by
# export-prereqs.sh, or directly on a noble host/chroot). It downloads Docker + every package they need that a
# minimal Ubuntu 24.04 does not already have, and builds a tiny local apt repository from them.
#
#   SOURCE=docker|ubuntu   docker = Docker's official apt repo (docker-ce, containerd.io, docker-compose-plugin)
#                          ubuntu = Ubuntu's own archive (docker.io, docker-compose-v2)
#   OUT=/out               where to write debs/ (the apt repo), PACKAGES, MANIFEST.txt
set -Eeuo pipefail
SOURCE="${SOURCE:-docker}"; OUT="${OUT:-/out}"; ARCH="$(dpkg --print-architecture)"
. /etc/os-release
CODENAME="${CODENAME:-noble}"
[ "${VERSION_CODENAME:-}" = "$CODENAME" ] || { echo "!! this must run on Ubuntu ${UBU:-24.04} ($CODENAME), found ${PRETTY_NAME:-unknown}" >&2; exit 1; }
# End-of-life releases (23.04 lunar, 23.10 mantic) are no longer on archive.ubuntu.com
case "$CODENAME" in lunar|mantic)
    for f in /etc/apt/sources.list /etc/apt/sources.list.d/*.sources /etc/apt/sources.list.d/ubuntu.sources; do
        [ -f "$f" ] && sed -i -E 's#https?://(archive|security)\.ubuntu\.com/ubuntu#http://old-releases.ubuntu.com/ubuntu#g; s#https?://ports\.ubuntu\.com/ubuntu-ports#http://old-releases.ubuntu.com/ubuntu#g' "$f"
    done ;;
esac
export DEBIAN_FRONTEND=noninteractive
# What this minimal system had BEFORE we installed any helper tool: a raw server has (at least) this much.
BASE_FILE="$(mktemp)"; dpkg-query -W -f='${Package}\n' | sort -u > "$BASE_FILE"

case "$SOURCE" in
    docker) PKGS=(docker-ce docker-ce-cli containerd.io docker-compose-plugin) ;;
    ubuntu) PKGS=(docker.io docker-compose-v2) ;;
    native) PKGS=(postgresql redis-server nginx python3 python3-venv openssl curl ca-certificates sudo) ;;   # no-Docker install (export-native.sh)
    *) echo "!! SOURCE must be docker, ubuntu or native" >&2; exit 1 ;;
esac
# tools the importer needs; re-downloaded even if present here, because a raw server may lack them
EXTRAS=(openssl curl ca-certificates)

apt-get update -q
apt-get install -y -q --no-install-recommends ca-certificates curl gnupg apt-utils >/dev/null
if [ "$SOURCE" = docker ]; then
    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
    chmod a+r /etc/apt/keyrings/docker.asc
    echo "deb [arch=$ARCH signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $CODENAME stable" > /etc/apt/sources.list.d/docker.list
    apt-get update -q
fi

# Helper tools installed above (curl, gnupg, ...) are NOT on a raw server, and apt would otherwise skip downloading them
# (and their libraries) because they are "already installed" here. Download them too: anything that is installed now but was
# not in the baseline.
NOW_FILE="$(mktemp)"; dpkg-query -W -f='${Package}\n' | sort -u > "$NOW_FILE"
mapfile -t NEW < <(comm -13 "$BASE_FILE" "$NOW_FILE")
rm -rf "$OUT/debs"; mkdir -p "$OUT/debs/partial"
# --download-only fetches the named packages and EVERY dependency this minimal system lacks (or has too old)
apt-get install -y -q --download-only --reinstall --no-install-recommends \
    -o Dir::Cache::archives="$OUT/debs/" -o APT::Sandbox::User=root "${PKGS[@]}" "${EXTRAS[@]}" "${NEW[@]}"
rmdir "$OUT/debs/partial" 2>/dev/null || true
rm -f "$OUT/debs/lock"
ls "$OUT"/debs/*.deb >/dev/null 2>&1 || { echo "!! nothing was downloaded" >&2; exit 1; }

( cd "$OUT/debs" && apt-ftparchive packages . > Packages && gzip -kf Packages && apt-ftparchive release . > Release )
printf '%s\n' "${PKGS[@]}" > "$OUT/PACKAGES"
{
    echo "source=$SOURCE  ubuntu=${UBU:-24.04}  arch=$ARCH  built=$(date -u +%Y-%m-%dT%H:%M:%SZ)  base=$PRETTY_NAME"
    for p in "${PKGS[@]}"; do echo "$p $(apt-cache policy "$p" | awk '/Candidate:/{print $2}')"; done
    echo "--- all packages in debs/ ($(ls "$OUT"/debs/*.deb | wc -l)):"
    ( cd "$OUT/debs" && ls -1 *.deb )
} > "$OUT/MANIFEST.txt"
echo "downloaded $(ls "$OUT"/debs/*.deb | wc -l) packages ($(du -sh "$OUT/debs" | cut -f1))"
