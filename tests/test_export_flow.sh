#!/usr/bin/env bash
# export-for-offline.sh against the project's REAL docker-compose.yml (via the real `docker compose config`)
# with a fake daemon (tests/fakedocker/docker). Checks what goes into a bundle -- and, as important, what does NOT.
set -uo pipefail
# shellcheck source=tests/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

P="$T/proj"; mkproject "$P"
new_state "$T/s.json"
x() { ( cd "$P" && SKIP_FRONTEND_BUILD=1 ./export-for-offline.sh "$@" ) > "$T/ex.txt" 2>&1; }
unpack() { rm -rf "$T/u"; mkdir -p "$T/u"; tar xzf "$1" -C "$T/u"; }
SECRET_MARKERS='DEVPGSECRET|DEVREDISSECRET|DEVAKHQSECRET|DEVGRAFANASECRET|DEVHUBDSECRET|DEVJWTSECRET|DEVKEYPEM|DDDDDDDDDDDDDDDDDDDD'

echo "== 1. update bundle (default)"
x --version t1; rc=$?
ok "exit 0" "[ $rc = 0 ]"; B="$P/offline-bundle_t1.tar.gz"
ok "tarball + .sha256 produced, scratch dir removed" "[ -f $B ] && [ -f $B.sha256 ] && [ ! -d $P/offline-bundle_t1 ] && (cd $P && sha256sum -c --quiet offline-bundle_t1.tar.gz.sha256)"
unpack "$B"; U="$T/u/offline-bundle_t1"
ok "ships the 6 application images, no third-party tar" "[ \$(ls $U/images | wc -l) = 6 ] && ls $U/images | grep -q marketsim-backend_t1.tar && ls $U/images | grep -q marketsim-hubd_t1.tar && ls $U/images | grep -q marketsim-respd_t1.tar && ls $U/images | grep -q marketsim-backup_t1.tar && ls $U/images | grep -q marketsim-genworker_t1.tar && ls $U/images | grep -q marketsim-dockerhealth_t1.tar"
ok "images.required lists app images (version-tagged) AND third-party pins" "grep -qx 'marketsim-backend:t1' $U/images.required && grep -qx 'postgres:15-alpine' $U/images.required && grep -q 'redpanda:v22.3.25' $U/images.required && grep -q 'grafana/grafana' $U/images.required"
ok "nginx-akhq-claims-auth.sh shipped (nginx bind-mounts it) and executable" "[ -x $U/files/docker/nginx-akhq-claims-auth.sh ]"
ok "compose, nginx.conf, akhq, monitoring configs, helper scripts, schema shipped" "for f in docker/docker-compose.yml docker/nginx.conf docker/akhq/application.yml docker/monitoring/prometheus/prometheus.yml docker/monitoring/prometheus/alerts.yml docker/monitoring/grafana/dashboards/marketsim.json docker/bootstrap-secrets.sh docker/secretsctl.sh docker/resourcectl.sh docker/rotate-db-password.sh docker/generate_certs.sh backend/schema.sql; do [ -f $U/files/\$f ] || { echo missing \$f; exit 1; }; done"
ok "hot-standby entrypoint shipped (the replica profile bind-mounts it)" "[ -f $U/files/docker/replica/standby-entrypoint.sh ]"
ok "the six guide PDFs are shipped per language, the .docx sources are not" "[ \$(ls $U/files/docs/en/*_EN.pdf | wc -l) = 6 ] && [ \$(ls $U/files/docs/fa/*_FA.pdf | wc -l) = 6 ] && [ -z \"\$(find $U -name '*.docx')\" ]"
ok "resources.conf shipped as a DEFAULT (installed only if missing), not as a release file" "[ -f $U/defaults/docker/resources.conf ] && [ ! -f $U/files/docker/resources.conf ]"
ok "import + manage + preflight scripts inside, executable" "[ -x $U/import-on-offline.sh ] && [ -x $U/manage.sh ] && [ -x $U/preflight-check.sh ] && grep -q '^BUNDLE_FORMAT=2' $U/release.env"
ok "NO state/, NO seed/, NO .env, NO secrets dir" "[ ! -e $U/state ] && [ ! -e $U/seed ] && [ -z \"\$(find $U -name '.env' -o -name secrets -o -name '*.key')\" ]"
ok "NO secret value from the dev machine appears anywhere in the bundle" "! grep -rIlE '$SECRET_MARKERS' $U >/dev/null 2>&1"
ok "dev-only override file not shipped" "[ -z \"\$(find $U -name 'docker-compose.override*')\" ]"
ok "bundle is not world-readable-restricted when it holds no secrets (plain 644 ok)" "[ \"\$(stat -c %a $B)\" != 600 ]"
ok "SHA256SUMS verify" "(cd $U && sha256sum -c --quiet SHA256SUMS)"

echo "== 1b. tar warns 'file changed as we read it' (exit 1) -> the finished bundle is kept; a real tar error still fails"
mkdir -p "$T/tarshim"; REALTAR="$(command -v tar)"
printf '#!/bin/sh\n"%s" "$@"; rc=$?\ncase "$*" in "cf -"*) echo "tar: offline-bundle_t1b: file changed as we read it" >&2; exit 1;; esac\nexit $rc\n' "$REALTAR" > "$T/tarshim/tar"; chmod +x "$T/tarshim/tar"
( cd "$P" && PATH="$T/tarshim:$PATH" SKIP_FRONTEND_BUILD=1 ./export-for-offline.sh --version t1b ) > "$T/ex.txt" 2>&1; rc=$?
ok "exit 0, tarball + checksum produced, note printed" "[ $rc = 0 ] && [ -f $P/offline-bundle_t1b.tar.gz ] && (cd $P && sha256sum -c --quiet offline-bundle_t1b.tar.gz.sha256) && grep -q 'harmless' $T/ex.txt"
unpack "$P/offline-bundle_t1b.tar.gz"
ok "the kept tarball is complete (SHA256SUMS verify)" "(cd $T/u/offline-bundle_t1b && sha256sum -c --quiet SHA256SUMS)"
printf '#!/bin/sh\n"%s" "$@"; rc=$?\ncase "$*" in "cf -"*) echo "tar: Cannot write: No space left on device" >&2; exit 2;; esac\nexit $rc\n' "$REALTAR" > "$T/tarshim/tar"
( cd "$P" && PATH="$T/tarshim:$PATH" SKIP_FRONTEND_BUILD=1 ./export-for-offline.sh --version t1c ) > "$T/ex.txt" 2>&1; rc=$?
ok "a genuine tar failure still aborts and leaves no tarball" "[ $rc != 0 ] && grep -q 'tar failed' $T/ex.txt && [ ! -f $P/offline-bundle_t1c.tar.gz ]"

echo "== 2. --first-install (= --full-images): every third-party image, still no secrets"
x --first-install --version t2; rc=$?; B2="$P/offline-bundle_t2.tar.gz"; unpack "$B2"; U2="$T/u/offline-bundle_t2"
ok "exit 0" "[ $rc = 0 ]"
ok "one tar per required image" "[ \$(ls $U2/images | wc -l) = \$(wc -l < $U2/images.required) ] && [ \$(ls $U2/images | wc -l) -ge 15 ]"
ok "still no secrets and mode is not 600" "! grep -rIlE '$SECRET_MARKERS' $U2 >/dev/null 2>&1 && [ \"\$(stat -c %a $B2)\" != 600 ]"

echo "== 3. --with-state: certs + backend/.env only, cleaned"
x --with-state --version t3; rc=$?; B3="$P/offline-bundle_t3.tar.gz"; unpack "$B3"; U3="$T/u/offline-bundle_t3"
ok "exit 0, bundle mode 600, warns about secrets" "[ $rc = 0 ] && [ \"\$(stat -c %a $B3)\" = 600 ] && grep -q 'contains secrets' $T/ex.txt"
ok "certs shipped" "[ -f $U3/state/docker/certs/server.crt ] && [ -f $U3/state/docker/certs/server.key ]"
ok "backend/.env shipped without ENCRYPTION_KEY/JWT_SECRET/DATABASE_URL, without BOM and CR, keeps the tuning" "f=$U3/state/backend/.env; [ -f \$f ] && ! grep -qE '^(ENCRYPTION_KEY|JWT_SECRET|DATABASE_URL)=' \$f && ! grep -q \$'\\r' \$f && [ \"\$(head -c3 \$f | od -An -tx1 | tr -d ' ')\" != efbbbf ] && grep -q '^REFDATA_SYNC_INTERVAL_SECONDS=300' \$f"
ok "docker/.env (passwords, tokens) is NEVER shipped" "[ ! -e $U3/state/docker/.env ] && ! grep -rIlE 'DEVPGSECRET|DEVREDISSECRET|DEVAKHQSECRET|DEVGRAFANASECRET|DEVHUBDSECRET' $U3 >/dev/null 2>&1"

echo "== 4. --with-data: guards, then dump + the key that encrypted it"
x --with-data --version t4; rc=$?
ok "refused while the dev postgres is not running" "[ $rc != 0 ] && grep -q 'postgres is not running' $T/ex.txt && [ -z \"\$(ls -d $P/offline-bundle_t4* 2>/dev/null)\" ]"
python3 -I - "$FAKE_STATE" "$P/docker" <<'PY'
import json, sys
st, wd = sys.argv[1:3]
S = json.load(open(st)) if __import__("os").path.exists(st) else {}
S.setdefault("images", {}); S.setdefault("volumes", []); S["users"] = 3; S["admins"] = 1
S["containers"] = {"c_postgres": {"name": "marketsim-postgres", "image_tag": "postgres:15-alpine", "image_id": "x", "health": "healthy",
                   "labels": {"com.docker.compose.project.working_dir": wd, "com.docker.compose.service": "postgres"}}}
json.dump(S, open(st, "w"))
PY
printf '%s\r' "$DEV_KEY2" > "$P/docker/secrets/encryption_key"
x --with-data --version t4; rc=$?
ok "refused when docker/.env and the rendered secret disagree about ENCRYPTION_KEY (which key encrypted the data?)" "[ $rc != 0 ] && grep -q 'differs' $T/ex.txt"
printf '%s\r' "$DEV_KEY" > "$P/docker/secrets/encryption_key"
x --with-data --version t4; rc=$?; B4="$P/offline-bundle_t4.tar.gz"; unpack "$B4"; U4="$T/u/offline-bundle_t4"
ok "exit 0" "[ $rc = 0 ]"
ok "seed/trading_db.dump present" "[ -s $U4/seed/trading_db.dump ]"
ok "seed/ENCRYPTION_KEY is exactly the key (no CR/LF), file mode 600, bundle mode 600" "[ \"\$(cat $U4/seed/ENCRYPTION_KEY)\" = '$DEV_KEY' ] && [ \"\$(stat -c %a $U4/seed/ENCRYPTION_KEY)\" = 600 ] && [ \"\$(stat -c %a $B4)\" = 600 ]"
ok "only the encryption key travels: no passwords/tokens, no certs" "! grep -rIlE 'DEVPGSECRET|DEVREDISSECRET|DEVAKHQSECRET|DEVGRAFANASECRET|DEVHUBDSECRET' $U4 >/dev/null 2>&1 && [ ! -e $U4/state ]"

echo "== 5. host paths compose reads must be shipped (an unshipped bind-mounted FILE becomes an empty directory on the server)"
cp "$P/docker/docker-compose.yml" "$T/compose.orig"
sed -i 's#^\(\s*\)- ./nginx.conf:/etc/nginx/conf.d/default.conf:ro#&\n\1- ./extra.conf:/etc/nginx/extra.conf:ro#' "$P/docker/docker-compose.yml"
echo 'x' > "$P/docker/extra.conf"
x --version t5; rc=$?
ok "unshipped bind mount refused, names the file" "[ $rc != 0 ] && grep -q 'docker/extra.conf' $T/ex.txt && [ -z \"\$(ls -d $P/offline-bundle_t5* 2>/dev/null)\" ]"
( cd "$P" && EXTRA_RELEASE_FILES="docker/extra.conf" SKIP_FRONTEND_BUILD=1 ./export-for-offline.sh --version t5 ) > "$T/ex.txt" 2>&1; rc=$?
ok "EXTRA_RELEASE_FILES makes it pass, and ships it" "[ $rc = 0 ] && [ -n \"\$(tar tzf $P/offline-bundle_t5.tar.gz | grep 'files/docker/extra.conf')\" ]"
cp "$T/compose.orig" "$P/docker/docker-compose.yml"; rm -f "$P/docker/extra.conf" "$P"/offline-bundle_t5*

echo "== 6. option / environment guards"
x --version 'bad tag!'; rc=$?
ok "invalid version tag refused" "[ $rc != 0 ] && grep -q 'not a valid image tag' $T/ex.txt"
x --version t1; rc=$?
ok "existing bundle is not overwritten" "[ $rc != 0 ] && grep -q 'already exists' $T/ex.txt"
mv "$P/backend/.env" "$T/backend.env.keep"
x --version t6; rc=$?
ok "works without backend/.env (CI checkout), leaves no stray file behind" "[ $rc = 0 ] && [ ! -e $P/backend/.env ]"
mv "$T/backend.env.keep" "$P/backend/.env"
rm -f "$P/frontend-src/dist/index.html"
x --version t7; rc=$?
ok "missing frontend dist refused with a clear message" "[ $rc != 0 ] && grep -q 'dist/index.html' $T/ex.txt"

echo; echo "passed=$PASS failed=$FAIL"; [ "$FAIL" = 0 ]
