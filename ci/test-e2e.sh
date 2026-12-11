#!/usr/bin/env bash
# Browser end-to-end suite against the simulated stack (no real hub, Oracle or servers needed): see testkit/README.md.
set -Eeuo pipefail
cd "$(dirname "$0")/.."
bash testkit/e2e/run_all.sh
