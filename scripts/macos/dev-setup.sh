#!/usr/bin/env bash
# Developer workstation setup on macOS (Intel or Apple Silicon). Needs Docker Desktop (or OrbStack / Colima) and git.
# On Apple Silicon the Go services, Postgres, Redis, nginx and the monitoring stack run natively (arm64). The backend image picks the
# arm64 Oracle Instant Client by itself; its Python lock must cover aarch64 first (see docs/PLATFORM_SUPPORT.md), until then:
#   export DOCKER_DEFAULT_PLATFORM=linux/amd64     # backend under Rosetta emulation: works, slower to build
set -Eeuo pipefail
cd "$(dirname "$0")/../.."
if [ "$(uname -m)" = arm64 ] && ! grep -q aarch64 backend/requirements.lock 2>/dev/null; then
  echo "note: backend/requirements.lock covers x86_64 only -> building the backend for linux/amd64 (Rosetta)."
  echo "      For a native arm64 backend run once on a connected machine: LOCK_ARCHS=\"x86_64 aarch64\" docker/lock-requirements.sh"
  export DOCKER_DEFAULT_PLATFORM=linux/amd64
fi
exec scripts/common-dev-setup.sh "$@"
