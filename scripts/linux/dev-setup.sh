#!/usr/bin/env bash
# Developer workstation setup on any Linux (Ubuntu, Debian, Fedora, Arch ...). NOT the server installer: servers use install.sh /
# release-install.sh at the project root. Docker is the runtime; the host only needs Docker (with Compose v2), git and, for frontend
# work outside Docker, Node.js 22.
set -Eeuo pipefail
cd "$(dirname "$0")/../.."
exec scripts/common-dev-setup.sh "$@"
