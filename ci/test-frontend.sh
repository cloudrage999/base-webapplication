#!/usr/bin/env bash
set -Eeuo pipefail
ENGINE="$(command -v podman || command -v docker)"; [ -n "$ENGINE" ] || { echo "no container engine"; exit 1; }
"$ENGINE" run --rm -v "$PWD/frontend-src:/src:Z" -w /src docker.io/library/node:22-bookworm bash -ec 'npm ci --no-audit --no-fund && npx tsc -p tsconfig.app.json --noEmit && npx eslint src && node scripts/contrast.mjs'
