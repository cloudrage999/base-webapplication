#!/usr/bin/env bash
# Removes files that newer hotfixes replaced (a zip can add and overwrite files, but cannot delete them).
set -e
cd "$(dirname "$0")/.."
for f in frontend-src/src/features/dashboard/hubGate.ts; do [ -e "$f" ] && { rm -v "$f"; } || true; done
echo "stale files cleaned"
