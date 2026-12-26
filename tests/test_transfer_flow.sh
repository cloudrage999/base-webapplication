#!/usr/bin/env bash
# make-transfer-package.sh + INSTALL.sh (fake daemon). The prerequisites archive needs a real ubuntu:24.04 container, so it is
# skipped here (--skip-prereqs); its pieces are checked separately by hand.
set -uo pipefail
# shellcheck source=tests/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
P="$T/proj"; mkproject "$P"; cp -p "$KIT"/{make-transfer-package.sh,INSTALL.sh,export-prereqs.sh,install-prereqs.sh,prereqs-fetch-inner.sh} "$P/"
new_state "$T/s.json"
( cd "$P" && SKIP_FRONTEND_BUILD=1 ./make-transfer-package.sh --skip-prereqs --version tp1 --out "$T/out" ) > "$T/m.txt" 2>&1; rc=$?
ok "builds a transfer folder" "[ $rc = 0 ] && [ -d $T/out/appbase-transfer_tp1 ]"
F="$T/out/appbase-transfer_tp1"
ok "contains bundle, INSTALL.sh, preflight, README, SHA256SUMS" "[ -f $F/offline-bundle_tp1.tar.gz ] && [ -x $F/INSTALL.sh ] && [ -x $F/preflight-check.sh ] && [ -f $F/README.txt ] && (cd $F && sha256sum -c --quiet SHA256SUMS)"
ok "first-install bundle carries third-party images" "[ \$(tar tzf $F/offline-bundle_tp1.tar.gz | grep -c 'images/postgres') -ge 1 ]"
( cd "$F" && ./INSTALL.sh --dir "$T/srv" --host 10.0.0.5 --yes --apply-resources ) > "$T/i.txt" 2>&1; rc=$?
[ $rc = 0 ] || tail -15 "$T/i.txt"
ok "INSTALL.sh installs end to end (docker present, preflight ok)" "[ $rc = 0 ] && [ -f $T/srv/.deployed-version ]"
ok "importer options passed through (--apply-resources)" "grep -q '^# BEGIN resourcectl' $T/srv/docker/.env && grep -q '^BACKEND_MEM=' $T/srv/docker/.env"
cp "$F/offline-bundle_tp1.tar.gz" "$T/x.tgz"; echo corrupt >> "$F/README.txt"
( cd "$F" && ./INSTALL.sh --dir "$T/srv2" --yes ) > "$T/i2.txt" 2>&1; rc=$?
ok "a damaged package is refused before anything happens" "[ $rc != 0 ] && grep -q 'checksum mismatch' $T/i2.txt && [ ! -d $T/srv2/docker ]"
echo; echo "passed=$PASS failed=$FAIL"; [ "$FAIL" = 0 ]
