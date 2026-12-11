#!/usr/bin/env bash
# docker/generate_certs.sh
# ============================================================================
# item 17 (2026-08): generates a self-signed CA + server certificate for
# nginx to terminate HTTPS with, entirely offline (no external CA, no
# internet access needed -- matches the air-gapped deployment requirement).
#
# Usage:
#   ./generate_certs.sh <server-ip-or-hostname> [additional-san ...]
#
# Examples:
#   ./generate_certs.sh 172.17.38.50
#   ./generate_certs.sh marketsim.internal.company.com
#   ./generate_certs.sh 172.17.38.50 marketsim.internal.company.com localhost
#
# Produces (in ./certs/, created if missing):
#   ca.key, ca.crt        -- the self-signed root CA (import ca.crt into
#                             your browser/OS trust store to avoid the
#                             "not secure" warning; NOT required for the
#                             app to function, only for a clean padlock)
#   server.key, server.crt -- the actual cert nginx presents, signed by
#                             the CA above, valid for the IP/hostname(s)
#                             you pass in PLUS localhost/127.0.0.1 always
#
# Re-running this script regenerates everything from scratch (old certs
# are overwritten, not merged) -- safe to re-run whenever the server's
# IP changes (e.g. redeploying to a different host).
# ============================================================================
set -euo pipefail

if [ $# -lt 1 ]; then
    echo "Usage: $0 <server-ip-or-hostname> [additional-san ...]" >&2
    echo "Example: $0 172.17.38.50" >&2
    exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CERT_DIR="${SCRIPT_DIR}/certs"
mkdir -p "$CERT_DIR"
cd "$CERT_DIR"

PRIMARY_HOST="$1"
shift
EXTRA_SANS=("$@")

echo "==> Generating certs for: ${PRIMARY_HOST} ${EXTRA_SANS[*]:-} (+ localhost, 127.0.0.1 always included)"

# ---------------------------------------------------------------------------
# 1. Root CA (self-signed, 10-year validity -- this is a lab/internal CA,
#    not meant to be reissued often)
# ---------------------------------------------------------------------------
openssl genrsa -out ca.key 4096 2>/dev/null
openssl req -x509 -new -nodes -key ca.key -sha256 -days 3650 \
    -out ca.crt \
    -subj "/C=XX/O=MarketSimulator/OU=Internal/CN=MarketSimulator Internal CA"

# ---------------------------------------------------------------------------
# 2. Server key + CSR
# ---------------------------------------------------------------------------
openssl genrsa -out server.key 2048 2>/dev/null

# Build the SAN list. IP addresses go under IP:, everything else under DNS:.
# A crude-but-reliable IPv4 check: four dot-separated numeric groups.
build_san_entry() {
    local host="$1"
    if [[ "$host" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
        echo "IP:${host}"
    else
        echo "DNS:${host}"
    fi
}

SAN_ENTRIES=("DNS:localhost" "IP:127.0.0.1" "$(build_san_entry "$PRIMARY_HOST")")
for h in "${EXTRA_SANS[@]:-}"; do
    [ -n "$h" ] && SAN_ENTRIES+=("$(build_san_entry "$h")")
done
# De-duplicate while preserving order
SAN_LIST=$(printf '%s\n' "${SAN_ENTRIES[@]}" | awk '!seen[$0]++' | paste -sd, -)

echo "==> SAN list: ${SAN_LIST}"

openssl req -new -key server.key -out server.csr \
    -subj "/C=XX/O=MarketSimulator/OU=Internal/CN=${PRIMARY_HOST}"

# ---------------------------------------------------------------------------
# 3. Sign the server cert with our CA, embedding the SAN list (this is the
#    part a plain -subj CN alone can't do -- modern browsers require SAN,
#    not just CN, to trust a cert for an IP or hostname)
# ---------------------------------------------------------------------------
cat > server.ext <<EOF
basicConstraints=CA:FALSE
keyUsage=digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=${SAN_LIST}
EOF

openssl x509 -req -in server.csr -CA ca.crt -CAkey ca.key -CAcreateserial \
    -out server.crt -days 825 -sha256 -extfile server.ext

rm -f server.csr server.ext ca.srl
chmod 600 ca.key server.key
chmod 644 ca.crt server.crt

echo ""
echo "==> Done. Files written to ${CERT_DIR}/:"
ls -la "$CERT_DIR"
echo ""
echo "nginx uses server.crt + server.key (see docker-compose.yml's nginx"
echo "service volume mounts) -- no further action needed for the app to"
echo "work over HTTPS."
echo ""
echo "Optional, browser-only: import ca.crt into your OS/browser trust"
echo "store to get a clean padlock instead of a 'not secure' warning."
echo "This does NOT affect whether the app itself works -- only whether"
echo "your browser complains about it."
