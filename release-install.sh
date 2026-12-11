#!/usr/bin/env bash
# install.sh -- the single entry point inside marketsim-release_<version>.tar.gz. Run it on the server, from this folder.
#
#   ./install.sh [--dir DIR] [--host IP-or-NAME] [--plan] [--yes] [--tune] [--seed] [--enable-hubd]  [... any importer option]
#
# It looks at the server, prints what it found and what it WILL do, then does it:
#   A  no Docker                       -> install Docker + Compose from this package (Ubuntu 24.04 only), then FIRST install
#   B  Docker, no Market Simulator     -> FIRST install (new secrets, certificate for --host, admin created)
#   C  Market Simulator already there  -> UPDATE: verified backup, migrations, only changed containers are recreated;
#                                         .env, secrets, certificate and ALL data volumes are kept (never `down -v`)
#   same version again                 -> asks before redeploying
#   older version than the installed   -> refuses unless you pass --allow-downgrade (use ./manage.sh rollback instead)
# --plan prints the plan and stops (changes nothing). Re-running after an interruption is safe.
set -Eeuo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; cd "$HERE"
say() { printf '==> %s\n' "$*"; }
die() { printf '!! %s\n' "$*" >&2; exit 1; }
PLAN_ONLY=0; DIR=""; ARGS=(); DOWNGRADE=0
while [ $# -gt 0 ]; do
    case "$1" in
        --plan) PLAN_ONLY=1 ;;
        --dir) DIR="${2:?directory}"; ARGS+=("$1" "$2"); shift ;;
        --allow-downgrade) DOWNGRADE=1 ;;
        -h|--help) sed -n '2,/^set -E/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) ARGS+=("$1") ;;
    esac; shift
done
VERSION="$(sed -n 's/^version: *//p' RELEASE-INFO.txt 2>/dev/null | head -n1)"; [ -n "$VERSION" ] || VERSION="$(ls offline-bundle_*.tar.gz | head -n1 | sed 's/offline-bundle_//; s/.tar.gz//')"
CONTENT="$(sed -n 's/^content: *//p' RELEASE-INFO.txt 2>/dev/null | head -n1)"
OS="$(. /etc/os-release 2>/dev/null; echo "${ID:-?} ${VERSION_ID:-?}")"

# ---- what is on this server ---------------------------------------------------------------------------------------------
HAVE_DOCKER=0; command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1 && HAVE_DOCKER=1
CAN_DOCKER=0; [ "$HAVE_DOCKER" = 1 ] && docker info >/dev/null 2>&1 && CAN_DOCKER=1
HAVE_PREREQS=0; ls marketsim-prereqs_*.tar.gz >/dev/null 2>&1 && HAVE_PREREQS=1
EXISTING_DIR=""; INSTALLED=""; HAVE_VOL=0
if [ "$CAN_DOCKER" = 1 ]; then
    wd="$(docker inspect marketsim-nginx --format '{{ index .Config.Labels "com.docker.compose.project.working_dir" }}' 2>/dev/null || true)"
    case "$wd" in */docker) EXISTING_DIR="${wd%/docker}" ;; esac
    docker volume ls -q 2>/dev/null | grep -qx 'marketsim_postgres-data' && HAVE_VOL=1
fi
[ -z "$EXISTING_DIR" ] && [ -n "$DIR" ] && [ -f "$DIR/docker/.env" ] && EXISTING_DIR="$DIR"
[ -n "$EXISTING_DIR" ] && INSTALLED="$(cat "$EXISTING_DIR/.deployed-version" 2>/dev/null || true)"

if [ "$HAVE_DOCKER" = 0 ]; then SCEN="A"; elif [ -n "$EXISTING_DIR" ] || [ "$HAVE_VOL" = 1 ]; then SCEN="C"; else SCEN="B"; fi

echo "Market Simulator release $VERSION  (${CONTENT:-?})"
echo "  server        : $OS, $(id -un)"
echo "  Docker+Compose: $([ "$HAVE_DOCKER" = 1 ] && docker --version | head -n1 || echo 'not installed')"
echo "  existing app  : ${EXISTING_DIR:-none}${INSTALLED:+  (version $INSTALLED)}$([ "$HAVE_VOL" = 1 ] && echo '  [data volume marketsim_postgres-data present]')"
case "$SCEN" in
  A) echo "  PLAN          : A) raw server -> install Docker + Compose from this package, then FIRST install"
     [ "$HAVE_PREREQS" = 1 ] || die "Docker is missing and this release is LITE (no Docker packages). Install Docker + Compose first, or use the full package."
     case "$OS" in "ubuntu 24.04") : ;; *) die "the carried Docker packages are for Ubuntu 24.04 (this is: $OS). Install Docker + Compose yourself, then run ./install.sh again." ;; esac ;;
  B) echo "  PLAN          : B) Docker present, no Market Simulator -> FIRST install into ${DIR:-\$HOME/marketsim}" ;;
  C) echo "  PLAN          : C) existing installation -> UPDATE ${INSTALLED:+$INSTALLED -> }$VERSION in ${EXISTING_DIR:-<found by the importer>}; data, secrets, certificate and .env are kept"
     if [ -n "$INSTALLED" ] && [ "$INSTALLED" = "$VERSION" ]; then echo "                  (this exact version is already installed; you will be asked before it is redeployed)"; fi
     if [ -n "$INSTALLED" ] && [ "$INSTALLED" \> "$VERSION" ] && [ "$DOWNGRADE" = 0 ]; then die "installed version $INSTALLED is NEWER than $VERSION. To go back use ./manage.sh rollback, or pass --allow-downgrade."; fi
     [ -z "$DIR" ] && [ -n "$EXISTING_DIR" ] && ARGS+=(--dir "$EXISTING_DIR") ;;
esac
[ "$SCEN" = C ] && echo "  safety        : a verified database backup is taken before any migration (backups/pre-<version>_*.dump)"
[ "$PLAN_ONLY" = 1 ] && { echo; echo "(--plan: nothing was changed)"; exit 0; }
echo
exec ./INSTALL.sh "${ARGS[@]+"${ARGS[@]}"}"
