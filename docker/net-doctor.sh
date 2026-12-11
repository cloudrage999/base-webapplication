#!/usr/bin/env bash
# Build-network doctor: finds out why `docker build` cannot download (TLS-inspecting proxy, broken mirror) and fixes
# what can be fixed safely.  Run by export-for-offline.sh before building; also usable on its own.
#
#   docker/net-doctor.sh            diagnose, and copy the CA certificate the HOST already trusts into docker/ca/
#   docker/net-doctor.sh --check    diagnose only (nothing is written)
#
# Exit 0: builds can download.  Exit 2: they cannot, but the wheelhouse route works (docker/fetch-wheels.py).
# Exit 1: even the host cannot reach the package index.  Verdict is also written to docker/.net-doctor.state.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
MODE=fix; [ "${1:-}" = "--check" ] && MODE=check
CA_DIR=docker/ca; STATE=docker/.net-doctor.state
INDEX_HOST="${NET_DOCTOR_HOST:-pypi.org}"
say() { printf '%s\n' "$*"; }
ok()  { printf '  ok    %s\n' "$*"; }
bad() { printf '  FAIL  %s\n' "$*"; }
mkdir -p "$CA_DIR"

say "==> Network doctor (index host: $INDEX_HOST)"
# 1. the host itself
code=$(curl -sS -m 25 ${NET_DOCTOR_CURL_OPTS:-} -o /dev/null -w '%{http_code}' "https://$INDEX_HOST/simple/pip/" 2>/tmp/nd.err) || code=000
if [ "$code" != 200 ]; then
  bad "host -> https://$INDEX_HOST/simple/pip/ : HTTP $code $(head -c 200 /tmp/nd.err)"
  if grep -qiE "certificate|SSL" /tmp/nd.err; then
    # A TLS-inspecting proxy / VPN / gateway re-signs HTTPS with its own root certificate, which this machine does not trust yet.
    # Verification must stay ON. We only fetch the certificate the network presents so you can check it (with your IT team) and install it.
    cand=docker/ca-candidate; mkdir -p "$cand"; tmpd=$(mktemp -d)
    openssl s_client -showcerts -servername "$INDEX_HOST" -connect "$INDEX_HOST:443" </dev/null 2>/dev/null \
      | awk -v d="$tmpd" '/BEGIN CERTIFICATE/{n++; on=1} on{print > d"/c"n".pem"} /END CERTIFICATE/{on=0; close(d"/c"n".pem")}'
    last=$(ls "$tmpd"/c*.pem 2>/dev/null | sort -V | tail -1)
    say ""
    say "  This machine does not trust the certificate that the network presents for $INDEX_HOST."
    say "  That means something on the path (company proxy, firewall, VPN, security software) is re-signing HTTPS. It is not a project bug."
    if [ -n "$last" ] && openssl x509 -in "$last" -noout >/dev/null 2>&1; then
      cp -f "$last" "$cand/$INDEX_HOST-root.crt"
      say "  The network's top certificate was saved for you to CHECK (it is NOT trusted by anything yet): $cand/$INDEX_HOST-root.crt"
      say "      subject:     $(openssl x509 -in "$last" -noout -subject | cut -c1-120)"
      say "      issuer:      $(openssl x509 -in "$last" -noout -issuer | cut -c1-120)"
      say "      fingerprint: $(openssl x509 -in "$last" -noout -fingerprint -sha256)"
    fi
    rm -rf "$tmpd"
    say "  If that is your organisation's proxy certificate (ask IT, compare the fingerprint), install it on this machine, then run again:"
    say "      Debian/Ubuntu:  sudo cp $cand/$INDEX_HOST-root.crt /usr/local/share/ca-certificates/ && sudo update-ca-certificates"
    say "      Fedora/RHEL:    sudo cp $cand/$INDEX_HOST-root.crt /etc/pki/ca-trust/source/anchors/ && sudo update-ca-trust"
    say "  The doctor then copies the trusted root into docker/ca/ by itself for the image builds."
    say "  If you are not behind such a proxy, something is intercepting your traffic: do not continue, check the network."
    say "  Other ways out: turn the VPN/proxy off, use a mirror (PIP_INDEX_URL=https://<mirror>/simple), or, when the images are already"
    say "  built and only need exporting, SKIP_NET_CHECK=1 ./export-for-offline.sh (uses Docker's cached layers; needs no download)."
  fi
  echo "VERDICT=host-offline" > "$STATE"; exit 1
fi
ok "host reaches https://$INDEX_HOST (TLS verified by the host's trust store)"

# 2. a container (same view as `docker build`), with the extra CAs mounted like the Dockerfiles add them
PYIMG=$(docker images --format '{{.Repository}}:{{.Tag}}' 2>/dev/null | grep -m1 '^python:3.11-slim' || true)
container_tls() {
  [ -n "$PYIMG" ] || return 3
  # Test through `docker build` (BuildKit), NOT `docker run`: a build can take a different network path than a plain container
  # (daemon/BuildKit proxy settings, TLS inspection) -- a `docker run` check once said "ok" while every build failed with
  # "self-signed certificate in certificate chain".
  local d rc; d=$(mktemp -d)
  cat > "$d/Dockerfile" <<DF
FROM $PYIMG
COPY --from=ca / /tmp/extra-ca/
RUN python -c "import ssl,glob,urllib.request;c=ssl.create_default_context();[c.load_verify_locations(f) for f in glob.glob('/tmp/extra-ca/*.crt')+glob.glob('/tmp/extra-ca/*.pem')];urllib.request.urlopen(urllib.request.Request('https://$INDEX_HOST/simple/pip/'),timeout=30,context=c).read(100);print('tls ok')"
DF
  docker build --no-cache --progress=plain --build-context ca="$PWD/$CA_DIR" "$d" >/tmp/nd.c 2>&1; rc=$?
  if [ $rc -ne 0 ] && grep -qiE "unknown flag|unknown option|build-context" /tmp/nd.c; then   # old docker: fall back to a plain container
    docker run --rm -v "$PWD/$CA_DIR:/extra:ro" "$PYIMG" python -c "import ssl,glob,urllib.request;c=ssl.create_default_context();[c.load_verify_locations(f) for f in glob.glob('/extra/*.crt')+glob.glob('/extra/*.pem')];urllib.request.urlopen(urllib.request.Request('https://$INDEX_HOST/simple/pip/'),timeout=30,context=c).read(100)" >/tmp/nd.c 2>&1; rc=$?
  fi
  rm -rf "$d"
  return $rc
}
if [ -z "$PYIMG" ]; then
  say "  ..    python:3.11-slim image not pulled yet: container check skipped (pulling it first makes this check exact)"
elif container_tls; then
  ok "docker builds reach https://$INDEX_HOST with TLS verification"
else
  bad "docker builds cannot verify https://$INDEX_HOST: $(grep -iE "error|certificate" /tmp/nd.c | tail -n1 | cut -c1-160)"
  if [ "$MODE" = fix ]; then
    say "  ..    looking for the certificate your host trusts ..."
    n=0
    # (a) CA certificates an administrator installed on this host
    while IFS= read -r f; do
      if openssl x509 -in "$f" -noout >/dev/null 2>&1; then cp -f "$f" "$CA_DIR/host-$(basename "$f" .crt).crt"; n=$((n+1)); say "        copied $f"
      else say "        skipped $f (not a PEM certificate)"; fi
    done \
      < <(find /usr/local/share/ca-certificates -type f -name '*.crt' 2>/dev/null)
    # (b) the root of the chain actually served for the index host, if the host trusts it
    tmpd=$(mktemp -d)
    openssl s_client -showcerts -servername "$INDEX_HOST" -connect "$INDEX_HOST:443" </dev/null 2>/dev/null \
      | awk -v d="$tmpd" '/BEGIN CERTIFICATE/{n++; on=1} on{print > d"/c"n".pem"} /END CERTIFICATE/{on=0; close(d"/c"n".pem")}'
    last=$(ls "$tmpd"/c*.pem 2>/dev/null | sort -V | tail -1)
    if [ -n "$last" ] && openssl x509 -in "$last" -noout >/dev/null 2>&1 && [ "$(openssl x509 -in "$last" -noout -subject_hash)" = "$(openssl x509 -in "$last" -noout -issuer_hash)" ] \
       && openssl verify -CApath /etc/ssl/certs "$last" >/dev/null 2>&1; then
      cp -f "$last" "$CA_DIR/chain-root-$INDEX_HOST.crt"; n=$((n+1))
      say "        copied the chain's root certificate ($(openssl x509 -in "$last" -noout -subject | cut -c1-90))"
    fi
    rm -rf "$tmpd"
    if [ "$n" -gt 0 ] && container_tls; then ok "docker builds now verify https://$INDEX_HOST (CA added from the host)"; else
      bad "still failing. Put your proxy's root certificate (PEM) into $CA_DIR/ and run again (see $CA_DIR/README.md)"; fi
  fi
fi

# 3. file downloads: probe the first PINNED wheel (what the build really needs), with curl (the trust that works on this host)
meta_ok=1
if [ -f backend/requirements.lock ] && command -v python3 >/dev/null; then
  pout=$(python3 docker/fetch-wheels.py --probe 2>&1); prc=$?
  printf '%s\n' "$pout" | sed 's/^/  /'
  if [ $prc -ne 0 ]; then
    meta_ok=0
    say "  WARN  the index did not serve the pinned file to THIS host either. Real fixes: ask whoever runs the mirror/proxy,"
    say "        use another index (PIP_INDEX_URL=https://<mirror>/simple), or copy prebuilt wheels into backend/wheels/ (kept and verified)."
  elif printf '%s' "$pout" | grep -q "note .*metadata"; then
    meta_ok=0; say "  note  pip inside docker build needs .metadata files and the mirror does not serve them: the wheelhouse route is used instead."
  fi
fi

if [ -n "$PYIMG" ] && ! container_tls; then verdict=wheelhouse; elif [ "$meta_ok" = 0 ]; then verdict=wheelhouse; else verdict=direct; fi
echo "VERDICT=$verdict" > "$STATE"
if [ "$verdict" = direct ]; then say "==> builds can download directly"; exit 0; fi
say "==> builds cannot download reliably from inside Docker: the wheelhouse route will be used (python packages are fetched by the host)"
exit 2
