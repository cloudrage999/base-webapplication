#!/usr/bin/env bash
# Shared part of scripts/linux/dev-setup.sh and scripts/macos/dev-setup.sh (POSIX hosts). Windows: scripts/windows/dev-setup.ps1.
#   --check     only report what is missing
#   --no-up     prepare everything but do not start the stack
set -Eeuo pipefail
cd "$(dirname "$0")/.."
CHECK=0; UP=1
for a in "$@"; do case "$a" in --check) CHECK=1;; --no-up) UP=0;; -h|--help) sed -n 2,4p "$0"; exit 0;; esac; done
ok() { printf '  \033[32m✓\033[0m %s\n' "$1"; }
bad() { printf '  \033[31m✗\033[0m %s\n' "$1"; MISSING=1; }
MISSING=0
echo "Host prerequisites"
command -v git >/dev/null && ok "git $(git --version | awk '{print $3}')" || bad "git (https://git-scm.com/downloads)"
if command -v docker >/dev/null; then
  ok "docker $(docker version --format '{{.Client.Version}}' 2>/dev/null || echo '?')"
  docker compose version >/dev/null 2>&1 && ok "docker compose v2" || bad "Docker Compose v2 plugin (docker compose version)"
  docker info >/dev/null 2>&1 && ok "docker daemon reachable" || bad "Docker daemon not reachable (start Docker Desktop / the docker service)"
else
  bad "docker (Docker Desktop on macOS, Docker Engine on Linux)"
fi
if command -v node >/dev/null; then ok "node $(node -v) (optional: frontend work outside Docker)"; else echo "  - node 22 not found (optional: only for frontend work outside Docker)"; fi
command -v python3 >/dev/null && ok "python $(python3 -V | awk '{print $2}') (optional: backend tests outside Docker)" || echo "  - python3 not found (optional)"
[ "$CHECK" = 1 ] && exit "$MISSING"
[ "$MISSING" = 1 ] && { echo "Install what is marked ✗ and run this again."; exit 1; }

echo "Configuration"
[ -f docker/.env ] || { cp docker/.env.example docker/.env; ok "docker/.env created from docker/.env.example"; }
[ -f backend/.env ] || { cp backend/.env.example backend/.env; ok "backend/.env created from backend/.env.example"; }
( cd docker && ./bootstrap-secrets.sh >/dev/null && ok "secrets generated (docker/.env)" ) || echo "  - docker/bootstrap-secrets.sh failed: run it by hand"
[ "$UP" = 1 ] || exit 0
echo "Starting the stack (first build takes a few minutes)"
cd docker && docker compose up -d --build
echo "Open https://localhost  (self-signed certificate on first run)."
