#!/usr/bin/env bash
# The REAL exporter's bundles fed to the REAL importer / manage.sh, against the project's real docker-compose.yml
# (real `docker compose config`) and a fake daemon (tests/fakedocker/docker): fresh install, update that must keep
# server state, seeded install, legacy adoption, failing migration, unhealthy release + rollback, refusals.
# A fake daemon cannot prove behaviour of a real one -- do the first real install/update while watching it.
set -uo pipefail
# shellcheck source=tests/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

P="$T/proj"; mkproject "$P"; S="$T/srv"
PEEK='DEVPGSECRET|DEVREDISSECRET|DEVAKHQSECRET|DEVGRAFANASECRET|DEVHUBDSECRET'
exportv() { local v="$1"; shift; ( cd "$P" && SKIP_FRONTEND_BUILD=1 ./export-for-offline.sh --version "$v" "$@" ) > "$T/ex_$v.txt" 2>&1 || { cat "$T/ex_$v.txt"; return 1; }; }
unb() { rm -rf "$T/b_$1"; mkdir -p "$T/b_$1"; tar xzf "$P/offline-bundle_$1.tar.gz" -C "$T/b_$1"; echo "$T/b_$1/offline-bundle_$1"; }
# imp <version> [importer args...] : unpack that bundle and run its importer; output in $T/o.txt, status in $rc
imp() { local v="$1"; shift; local B; B="$(unb "$v")"; ( cd "$B" && ./import-on-offline.sh --skip-space-check "$@" ) > "$T/o.txt" 2>&1; rc=$?; }
devpg_running() {  # make `compose ps --status running postgres` answer for the project's docker folder
python3 -I - "$FAKE_STATE" "$P/docker" <<'PY'
import json, os, sys
st, wd = sys.argv[1:3]
S = json.load(open(st)) if os.path.exists(st) else {}
S.setdefault("images", {}); S.setdefault("volumes", []); S["users"] = 3; S["admins"] = 1
S["containers"] = {"c_postgres": {"name": "marketsim-postgres", "image_tag": "postgres:15-alpine", "image_id": "x", "health": "healthy",
                   "labels": {"com.docker.compose.project.working_dir": wd, "com.docker.compose.service": "postgres"}}}
json.dump(S, open(st, "w"))
PY
}

echo "== A. FRESH INSTALL from a --first-install bundle (no secrets inside; the server makes its own)"
new_state "$T/sA.json"
exportv v1 --first-install || exit 1
imp v1 --dir "$S" --host 10.1.2.3 --yes
ok "exit 0" "[ $rc = 0 ]"
[ "$rc" = 0 ] || sed 's/^/      | /' "$T/o.txt" | tail -n 25
E="$S/docker/.env"
ok "docker/.env created on the server, mode 600, no CR" "[ -f $E ] && [ \"\$(stat -c %a $E)\" = 600 ] && ! grep -q \$'\\r' $E"
ok "every secret generated: postgres/redis 64 hex, encryption key 44, tokens" "grep -qE '^POSTGRES_PASSWORD=[0-9a-f]{64}\$' $E && grep -qE '^REDIS_PASSWORD=[0-9a-f]{64}\$' $E && grep -qE '^ENCRYPTION_KEY=[A-Za-z0-9_-]{43}=\$' $E && grep -qE '^AKHQ_CLAIMS_TOKEN=[0-9a-f]{64}\$' $E && grep -qE '^HUBD_TOKEN=[0-9a-f]{64}\$' $E && grep -qE '^GRAFANA_ADMIN_PASSWORD=.{24}\$' $E"
ok "none of the dev machine's secrets reached the server" "! grep -rIlE '$PEEK|DEVJWTSECRET|DEVKEYPEM' $S >/dev/null 2>&1 && ! grep -q '$DEV_KEY' $E"
ok "docker/secrets rendered: dir 700, 7 files, in sync with .env" "[ \"\$(stat -c %a $S/docker/secrets)\" = 700 ] && [ \$(ls $S/docker/secrets | wc -l) = 7 ] && [ \"\$(cat $S/docker/secrets/postgres_password)\" = \"\$(grep ^POSTGRES_PASSWORD= $E | cut -d= -f2-)\" ] && [ \"\$(cat $S/docker/secrets/encryption_key)\" = \"\$(grep ^ENCRYPTION_KEY= $E | cut -d= -f2-)\" ]"
ok "TLS certificate generated for the --host address (+ localhost), key 600 (root install)" "[ -f $S/docker/certs/server.crt ] && [ -f $S/docker/certs/ca.crt ] && openssl x509 -in $S/docker/certs/server.crt -noout -text | grep -q 'IP Address:10.1.2.3' && [ \"\$(stat -c %a $S/docker/certs/server.key)\" = 600 ] && [ \"\$(stat -c %a $S/docker/certs/server.crt)\" = 644 ]"
ok "backend/.env created (not shipped), mode 600" "[ -f $S/backend/.env ] && [ \"\$(stat -c %a $S/backend/.env)\" = 600 ] && ! grep -qE '^(ENCRYPTION_KEY|JWT_SECRET|DATABASE_URL)=' $S/backend/.env"
ok "resource sizing for THIS host written (managed block), resources.conf installed from defaults" "grep -q '^# BEGIN resourcectl' $E && grep -q '^BACKEND_MEM=' $E && [ -f $S/docker/resources.conf ]"
ok "dev .env's 1gb Redis sizing did not travel (server has its own)" "! grep -q '^REDIS_MAXMEMORY=1gb' $E"
ok "claims-auth script, monitoring configs, docs and manage.sh laid down" "[ -x $S/docker/nginx-akhq-claims-auth.sh ] && [ -f $S/docker/monitoring/prometheus/alerts.yml ] && [ -x $S/manage.sh ] && { [ ! -f $KIT/SERVER-SETUP.md ] || [ -f $S/docs/SERVER-SETUP.md ]; }"
ok "backups/ traversable by the backup container, auto/ handed to uid 10001 via the backup image" "[ \"\$(stat -c %a $S/backups)\" = 711 ] && [ -d $S/backups/auto ] && grep -q 'run --rm --network none --user 0:0 .*marketsim-backup:v1.*10001:10001 /backups/auto' $FAKE_STATE.log"
ok "APP_VERSION=v1 in .env, .deployed-version, history.log" "grep -q '^APP_VERSION=v1\$' $E && [ \"\$(cat $S/.deployed-version)\" = v1 ] && grep -q '|v1|fresh|' $S/releases/history.log"
ok "no backup on a fresh install; migration ran BEFORE the services were switched" "! grep -q pg_dump $FAKE_STATE.log && [ \"\$(lineno ' run --rm --no-deps')\" -lt \"\$(lineno 'remove-orphans')\" ]"
ok "all 5 application images + third-party started from the real compose file" "python3 -I -c \"import json;c=json.load(open('$FAKE_STATE'))['containers'];t={v['image_tag'] for v in c.values()};import sys;sys.exit(0 if {'marketsim-backend:v1','marketsim-hubd:v1','marketsim-respd:v1','marketsim-backup:v1','marketsim-dockerhealth:v1'} <= t and len(c)>=19 else 1)\""
ok "no admin existed + no terminal -> nothing created, no default password anywhere, operator told to run manage.sh reset-admin" "! grep -q reset_admin_password.py $FAKE_STATE.log && ! grep -q 'admin123' $T/o.txt && grep -q 'manage.sh reset-admin' $T/o.txt"
ok "tells the operator to back up the secrets" "grep -q 'secretsctl.sh backup' $T/o.txt"
ok "import log written" "grep -q 'import of v1' $S/releases/import.log"

echo "== B. UPDATE (app-only bundle): server state survives, config changes recreate the right containers"
echo 'REDIS_MAXMEMORY=2gb' >> "$E"; echo '# server customisation' >> "$E"
echo SERVERCERT > "$S/docker/certs/server.crt"; echo 'FOO=SERVER' > "$S/backend/.env"
ENC_BEFORE="$(grep ^ENCRYPTION_KEY= $E)"; PG_BEFORE="$(grep ^POSTGRES_PASSWORD= $E)"
echo '# v2 change' >> "$P/docker/nginx.conf"; echo '# v2 change' >> "$P/docker/monitoring/prometheus/prometheus.yml"
echo '# v2 change' >> "$P/docker/nginx-akhq-claims-auth.sh"
exportv v2 || exit 1
NGINX_CREATED_BEFORE=$(grep -c 'container nginx created' "$FAKE_STATE.log")
imp v2 --yes
ok "exit 0 (deployment dir found from the container labels)" "[ $rc = 0 ]"
[ "$rc" = 0 ] || sed 's/^/      | /' "$T/o.txt" | tail -n 25
ok "server .env kept: customisation, ENCRYPTION_KEY and POSTGRES_PASSWORD unchanged" "grep -q '^REDIS_MAXMEMORY=2gb' $E && [ \"\$(grep ^ENCRYPTION_KEY= $E)\" = \"$ENC_BEFORE\" ] && [ \"\$(grep ^POSTGRES_PASSWORD= $E)\" = \"$PG_BEFORE\" ]"
ok "server certificate and backend/.env NOT overwritten" "[ \"\$(cat $S/docker/certs/server.crt)\" = SERVERCERT ] && [ \"\$(cat $S/backend/.env)\" = 'FOO=SERVER' ]"
ok "APP_VERSION v2, previous v1" "grep -q '^APP_VERSION=v2\$' $E && [ \"\$(cat $S/.previous-version)\" = v1 ]"
ok "backup (verified) -> migrate -> switch, in that order" "f=\$(ls $S/backups/pre-v2_*.dump | head -1); [ -s \$f ] && [ \"\$(lastline pg_dump)\" -lt \"\$(lastline ' run --rm --no-deps')\" ] && [ \"\$(lastline ' run --rm --no-deps')\" -lt \"\$(lastline 'remove-orphans')\" ]"
ok "state archive (.env, certs) taken with the backup" "tar tzf \$(ls $S/backups/state-*.tar.gz | head -1) | grep -q 'docker/.env' "
ok "migration used the NEW image" "grep ' run --rm --no-deps' $FAKE_STATE.log | tail -1 | grep -q 'APP_VERSION=v2'"
ok "nginx recreated (nginx.conf AND claims-auth script changed), prometheus recreated (prometheus.yml changed)" "[ \$(grep -c 'container nginx created' $FAKE_STATE.log) -gt $NGINX_CREATED_BEFORE ] && [ \$(grep -c 'container prometheus created' $FAKE_STATE.log) = 2 ]"
ok "grafana, postgres, redis NOT recreated (nothing they use changed)" "[ \$(grep -c 'container grafana created' $FAKE_STATE.log) = 1 ] && [ \$(grep -c 'container postgres created' $FAKE_STATE.log) = 1 ] && [ \$(grep -c 'container redis created' $FAKE_STATE.log) = 1 ]"
ok "previous release files saved for rollback, including claims-auth script and compose" "[ -f $S/releases/v1/files/docker/docker-compose.yml ] && [ -f $S/releases/v1/files/docker/nginx-akhq-claims-auth.sh ] && ! grep -q 'v2 change' $S/releases/v1/files/docker/nginx.conf"
ok "v1 application images still present (rollback target)" "fake_images | tr ' ' '\\n' | grep -qx 'marketsim-respd:v1' && fake_images | tr ' ' '\\n' | grep -qx 'marketsim-backend:v1'"
ok "no second question about the admin (one exists)" "! grep -q 'admin123' $T/o.txt"

echo "== C. a --with-state bundle on an EXISTING server must not overwrite its files"
exportv v2b --with-state || exit 1
imp v2b --yes
ok "exit 0" "[ $rc = 0 ]"
ok "server cert / backend/.env / .env untouched, importer says so" "[ \"\$(cat $S/docker/certs/server.crt)\" = SERVERCERT ] && [ \"\$(cat $S/backend/.env)\" = 'FOO=SERVER' ] && grep -q '^REDIS_MAXMEMORY=2gb' $E && grep -q 'keep    docker/certs/server.crt' $T/o.txt && grep -q 'keep    backend/.env' $T/o.txt"

echo "== D. migration failure: nothing is switched"
exportv v3 || exit 1
B="$(unb v3)"; ( cd "$B" && FAKE_MIGRATE_FAIL=1 ./import-on-offline.sh --skip-space-check --yes ) > "$T/o.txt" 2>&1; rc=$?
ok "exit non-zero, says services were NOT switched" "[ $rc != 0 ] && grep -q 'NOT switched' $T/o.txt"
ok "APP_VERSION unchanged (v2b); no 'up' after the failed migration; backup of the attempt exists" "grep -q '^APP_VERSION=v2b\$' $E && [ \"\$(lastline 'remove-orphans')\" -lt \"\$(lastline ' run --rm --no-deps')\" ] && ls $S/backups/pre-v3_*.dump >/dev/null 2>&1"

echo "== D2. image without Python packages (the asyncpg incident): refused before the migration, nothing switched"
exportv v3b || exit 1
B="$(unb v3b)"; ( cd "$B" && FAKE_NO_ASYNCPG=1 ./import-on-offline.sh --skip-space-check --yes ) > "$T/o.txt" 2>&1; rc=$?
ok "exit non-zero with a plain explanation" "[ $rc != 0 ] && grep -q 'asyncpg is missing' $T/o.txt && grep -q 'NOT switched' $T/o.txt"
ok "APP_VERSION still v2b" "grep -q '^APP_VERSION=v2b\$' $E"

exportv v3c || exit 1
B="$(unb v3c)"; ( cd "$B" && FAKE_RUN_ERR=1 ./import-on-offline.sh --skip-space-check --yes ) > "$T/o.txt" 2>&1; rc=$?
ok "a test container that cannot START is reported as that (with docker's message), not as 'no Python packages'" "[ $rc != 0 ] && grep -q 'no space left on device' $T/o.txt && ! grep -q 'asyncpg is missing' $T/o.txt && grep -q 'NOT switched' $T/o.txt"

echo "== E. unhealthy release + automatic rollback (--yes)"
exportv v4 || exit 1
B="$(unb v4)"; ( cd "$B" && MS_HEALTH_TIMEOUT=4 FAKE_UNHEALTHY=v4 ./import-on-offline.sh --skip-space-check --yes ) > "$T/o.txt" 2>&1; rc=$?
ok "exit non-zero" "[ $rc != 0 ]"
ok "rolled back: APP_VERSION v2b, every application container runs v2b again" "grep -q '^APP_VERSION=v2b\$' $E && python3 -I -c \"import json,sys;c=json.load(open('$FAKE_STATE'))['containers'];sys.exit(0 if all(c[k]['image_tag'].endswith(':v2b') for k in c if c[k]['image_tag'].startswith('marketsim-')) else 1)\""

echo "== F. manage.sh"
ok "down -v is refused and nothing is brought down" "! $S/manage.sh down -v >/dev/null 2>&1 && ! grep -q 'compose down' $FAKE_STATE.log"
ok "rollback to a version whose images were never imported is refused" "! $S/manage.sh rollback nosuchversion >/dev/null 2>&1"
$S/manage.sh prune --keep 0 --quiet >/dev/null 2>&1
ok "prune keeps live (v2b) and previous (v4 after the rollback), for EVERY application image, and removes the rest" "i=\$(fake_images | tr ' ' '\\n'); echo \"\$i\" | grep -qx marketsim-hubd:v2b && echo \"\$i\" | grep -qx marketsim-respd:v4 && ! echo \"\$i\" | grep -qx marketsim-hubd:v1 && ! echo \"\$i\" | grep -qx marketsim-backend:v3 && echo \"\$i\" | grep -qx postgres:15-alpine"

echo "== G. SEEDED fresh install (--with-data bundle): the data's key travels, the passwords do not"
new_state "$T/sG.json"; devpg_running
exportv s1 --first-install --with-data || exit 1
python3 -I -c "import json;S=json.load(open('$FAKE_STATE'));S['containers']={};S['users']=0;S['admins']=0;json.dump(S,open('$FAKE_STATE','w'))"   # the dev stack is not the server
S2="$T/srv2"
imp s1 --dir "$S2" --host 10.9.9.9 --seed --yes
ok "exit 0" "[ $rc = 0 ]"
[ "$rc" = 0 ] || sed 's/^/      | /' "$T/o.txt" | tail -n 25
E2="$S2/docker/.env"
ok "server .env now uses the SEED's ENCRYPTION_KEY (and the generated one was kept aside)" "grep -q '^ENCRYPTION_KEY=$DEV_KEY\$' $E2 && ls $S2/docker/.env.pre-seed-* >/dev/null 2>&1 && [ \"\$(cat $S2/docker/secrets/encryption_key)\" = '$DEV_KEY' ]"
ok "passwords are the SERVER's own (not the dev machine's)" "! grep -qE '$PEEK' $E2 && grep -qE '^POSTGRES_PASSWORD=[0-9a-f]{64}\$' $E2"
ok "dump restored before migrations, migrations before the switch" "[ \"\$(lineno 'pg_restore -U')\" -lt \"\$(lineno ' run --rm --no-deps')\" ] && [ \"\$(lineno ' run --rm --no-deps')\" -lt \"\$(lineno 'remove-orphans')\" ]"
ok "seed already contains an admin: none is created" "! grep -q reset_admin_password.py $FAKE_STATE.log"
imp s1 --dir "$S" --seed --yes
ok "--seed on a server that already ran a deployment is refused" "[ $rc != 0 ] && grep -q 'only for a fresh install' $T/o.txt"

echo "== H. LEGACY server (pre-hardening: CRLF .env with only ENCRYPTION_KEY/JWT, no secrets dir, db password 'trading123')"
new_state "$T/sH.json"; L="$T/legacy"; mkdir -p "$L"
cp -a "$P/docker" "$L/docker"; rm -rf "$L/docker/secrets" "$L/docker/resources.conf"; mkdir -p "$L/backend"; cp "$P/backend/schema.sql" "$L/backend/"; echo 'X=1' > "$L/backend/.env"
printf 'ENCRYPTION_KEY=%s\r\nJWT_SECRET=LEGACYJWT\r\n' "$DEV_KEY2" > "$L/docker/.env"
python3 -I - "$FAKE_STATE" "$L/docker" <<'PY'
import hashlib, json, sys
st, wd = sys.argv[1:3]
def iid(t): return "sha256:" + hashlib.sha256(t.encode()).hexdigest()
img = "marketsim-backend:latest"
S = {"images": {img: iid(img)}, "volumes": ["marketsim_postgres-data"], "users": 4, "admins": 1, "containers": {}}
S["containers"]["c_backend_1"] = {"name": "marketsim-backend-1", "image_tag": img, "image_id": S["images"][img], "health": "healthy",
    "labels": {"com.docker.compose.project.working_dir": wd, "com.docker.compose.service": "backend_1"}}
S["containers"]["c_postgres"] = {"name": "marketsim-postgres", "image_tag": "postgres:15-alpine", "image_id": "x", "health": "healthy",
    "labels": {"com.docker.compose.project.working_dir": wd, "com.docker.compose.service": "postgres"}}
json.dump(S, open(st, "w"))
PY
exportv l1 --first-install || exit 1
imp l1 --rotate-db-password --yes
ok "exit 0 and installed into the EXISTING folder (found via container labels)" "[ $rc = 0 ] && grep -q '^APP_VERSION=l1\$' $L/docker/.env && [ ! -d $T/home/marketsim ]"
[ "$rc" = 0 ] || sed 's/^/      | /' "$T/o.txt" | tail -n 25
ok "CRLF removed from the old .env; its ENCRYPTION_KEY kept (stored credentials stay readable); no CR leaked into secrets/" "! grep -q \$'\\r' $L/docker/.env && grep -q '^ENCRYPTION_KEY=$DEV_KEY2\$' $L/docker/.env && [ \"\$(cat $L/docker/secrets/encryption_key)\" = '$DEV_KEY2' ] && ! grep -qa \$'\\r' $L/docker/secrets/*"
ok "volume existed -> bootstrap kept the legacy db password so the data stays reachable, then the rotation replaced it" "grep -q \"ALTER USER postgres PASSWORD\" $FAKE_STATE.log && ! grep -q '^POSTGRES_PASSWORD=trading123' $L/docker/.env && grep -qE '^POSTGRES_PASSWORD=[0-9a-f]{64}\$' $L/docker/.env"
ok "legacy image tagged so there is something to roll back to; previous-version recorded" "fake_images | tr ' ' '\\n' | grep -q '^marketsim-backend:legacy-' && grep -q '^legacy-' $L/.previous-version"
ok "old data: pre-update backup taken, no admin forced on an existing user table" "ls $L/backups/pre-l1_*.dump >/dev/null 2>&1 && ! grep -q reset_admin_password.py $FAKE_STATE.log"
ok "existing server without a sizing block: resources.conf installed, sizing NOT applied silently, operator told how" "[ -f $L/docker/resources.conf ] && ! grep -q '^# BEGIN resourcectl' $L/docker/.env && grep -q 'no resource sizing block' $T/o.txt"

echo "== I. REFUSALS (nothing may change)"
new_state "$T/sI.json"; exportv r1 --first-install || exit 1
B="$(unb r1)"; echo x >> "$B/files/docker/nginx.conf"; ( cd "$B" && ./import-on-offline.sh --skip-space-check --dir "$T/srvI" --yes ) > "$T/o.txt" 2>&1; rc=$?
ok "corrupt bundle rejected by its checksums, nothing installed" "[ $rc != 0 ] && grep -q 'checksum mismatch' $T/o.txt && [ ! -f $T/srvI/docker/docker-compose.yml ]"
exportv r2 || exit 1; new_state "$T/sI2.json"
imp r2 --dir "$T/srvI" --yes
ok "app-only bundle on a server without third-party images -> asks for --full-images, changes nothing" "[ $rc != 0 ] && grep -q 'full-images' $T/o.txt && [ ! -f $T/srvI/docker/docker-compose.yml ]"
new_state "$T/sI3.json"; python3 -I -c "import json;json.dump({'images':{},'volumes':['marketsim_postgres-data'],'containers':{},'users':3,'admins':1},open('$FAKE_STATE','w'))"
mkdir -p "$T/srvJ"; echo v9 > "$T/srvJ/.deployed-version"
imp r1 --dir "$T/srvJ" --yes
ok "existing data + missing docker/.env: refuses to invent a new ENCRYPTION_KEY" "[ $rc != 0 ] && grep -q 'ENCRYPTION_KEY' $T/o.txt && [ ! -f $T/srvJ/docker/.env ]"
new_state "$T/sI4.json"; mkdir -p "$T/srvK"
( exec 9> "$T/srvK/.import.lock"; flock -n 9; sleep 5 ) & sleep 0.5
imp r1 --dir "$T/srvK" --yes
ok "a second importer on the same folder is refused (lock)" "[ $rc != 0 ] && grep -q 'already running' $T/o.txt"
wait
mkdir -p "$T/shim"; printf '#!/bin/sh\necho Filesystem 1K-blocks Used Available Use%% Mounted\necho /dev/x 100 90 10 90%% /\n' > "$T/shim/df"; chmod +x "$T/shim/df"
B="$(unb r1)"; ( cd "$B" && PATH="$T/shim:$PATH" ./import-on-offline.sh --dir "$T/srvL" --yes --skip-preflight ) > "$T/o.txt" 2>&1; rc=$?
ok "not enough disk space is caught before anything is loaded" "[ $rc != 0 ] && grep -q 'not enough free space' $T/o.txt"
( cd "$B" && PATH="$T/shim:$PATH" ./import-on-offline.sh --dir "$T/srvL" --yes ) > "$T/o.txt" 2>&1; rc=$?
ok "preflight stops a server that is not ready (disk), before anything is touched" "[ $rc != 0 ] && grep -q 'FAIL' $T/o.txt && grep -q 'not ready' $T/o.txt && [ ! -d $T/srvL/docker ]"
new_state "$T/sI5.json"
imp r2 --dir "$T/srvM" --seed --yes
ok "--seed with a bundle that has no seed/ is refused" "[ $rc != 0 ] && grep -q 'no seed/' $T/o.txt"

echo "== J. hubd opt-in, compose profile, preflight installed, Redpanda core guard"
B="$(unb r1)"; ( cd "$B" && ./import-on-offline.sh --dir "$T/srvJ" --yes --skip-preflight --enable-hubd ) > "$T/o.txt" 2>&1; rc=$?
[ $rc = 0 ] || tail -8 "$T/o.txt"; ok "fresh install with --enable-hubd exits 0" "[ $rc = 0 ]"
ok "HUBD_URL written to docker/.env" "grep -qx 'HUBD_URL=http://hubd:9300' $T/srvJ/docker/.env"
ok "preflight-check.sh installed next to manage.sh" "[ -x $T/srvJ/preflight-check.sh ]"
sed -i '/^HUBD_URL=/d' "$T/srvJ/docker/.env"
B="$(unb r1)"; ( cd "$B" && ./import-on-offline.sh --dir "$T/srvJ" --yes --skip-preflight ) > "$T/o.txt" 2>&1
ok "without the flag HUBD_URL stays empty (hubd is the default) and the importer says how to turn it off" "! grep -q '^HUBD_URL=http' $T/srvJ/docker/.env && grep -q 'HUBD_URL=off' $T/o.txt"
( cd "$T/srvJ/docker" && printf 'REDPANDA_SMP=3\n' >> .env )
python3 -I - "$FAKE_STATE" <<'PY'
import json, sys
p = sys.argv[1]; S = json.load(open(p)); S["volumes"].append("marketsim_redpanda-data"); json.dump(S, open(p, "w"))
PY
( cd "$T/srvJ/docker" && HOST_CPUS=2 NO_RECREATE=1 ./resourcectl.sh plan ) > "$T/o.txt" 2>&1
ok "resourcectl keeps REDPANDA_SMP when Redpanda data exists (cannot shrink)" "grep -qx 'REDPANDA_SMP=3' $T/o.txt && grep -q 'keeping REDPANDA_SMP=3' $T/o.txt"

echo "== K. one-shot containers (spool-init) end 'exited'; exit 0 is success, non-zero is a failure"
new_state "$T/sK2.json"
B="$(unb r1)"; ( cd "$B" && MS_HEALTH_TIMEOUT=6 ./import-on-offline.sh --dir "$T/srvK2" --yes --skip-preflight ) > "$T/o.txt" 2>&1; rc=$?
[ $rc = 0 ] || tail -8 "$T/o.txt"
ok "an exited one-shot job with exit code 0 does not fail the install" "[ $rc = 0 ] && ! grep -q 'spool-init(exited' $T/o.txt"
new_state "$T/sK3.json"
B="$(unb r1)"; ( cd "$B" && FAKE_ONESHOT_EXIT=1 MS_HEALTH_TIMEOUT=4 ./import-on-offline.sh --dir "$T/srvK3" --yes --skip-preflight ) > "$T/o.txt" 2>&1; rc=$?
ok "a one-shot job that exited NON-zero still fails the install" "[ $rc != 0 ] && grep -q 'spool-init(exited-failed)' $T/o.txt"

echo "== L. update when backups/ belongs to another uid (chmod not permitted) must not abort"
mkdir -p "$T/shimc"; printf '#!/bin/sh\nfor a in "$@"; do case "$a" in */backups|*/backups/auto) echo "chmod: changing permissions of $a: Operation not permitted" >&2; exit 1;; esac; done\nexec /bin/chmod "$@"\n' > "$T/shimc/chmod"; chmod +x "$T/shimc/chmod"
new_state "$T/sL.json"
B="$(unb r1)"; ( cd "$B" && PATH="$T/shimc:$PATH" MS_HEALTH_TIMEOUT=6 ./import-on-offline.sh --dir "$T/srvL2" --yes --skip-preflight ) > "$T/o.txt" 2>&1; rc=$?
[ $rc = 0 ] || tail -6 "$T/o.txt"
ok "an update still succeeds when chmod on backups/ is refused" "[ $rc = 0 ] && ! grep -q 'Operation not permitted' $T/o.txt"

echo "== M. a slow start is waited for; the optional desktop gateway (guacd) only warns, never rolls back"
new_state "$T/sM1.json"
B="$(unb r1)"; ( cd "$B" && FAKE_SLOW=backend_1:3 MS_HEALTH_TIMEOUT=3 MS_HEALTH_GRACE=60 ./import-on-offline.sh --dir "$T/srvM1" --yes --skip-preflight ) > "$T/o.txt" 2>&1; rc=$?
[ $rc = 0 ] || tail -8 "$T/o.txt"
ok "a backend still 'starting' at the timeout gets the grace period and the install succeeds" "[ $rc = 0 ] && grep -q 'still starting after 3s' $T/o.txt && ! grep -qi 'roll back' $T/o.txt"
new_state "$T/sM2.json"
B="$(unb r1)"; ( cd "$B" && FAKE_GUACD_STATE=restarting MS_HEALTH_TIMEOUT=4 MS_HEALTH_GRACE=3 ./import-on-offline.sh --dir "$T/srvM2" --yes --skip-preflight ) > "$T/o.txt" 2>&1; rc=$?
[ $rc = 0 ] || tail -8 "$T/o.txt"
ok "guacd not up: the install still succeeds, with a warning naming it, and no rollback" "[ $rc = 0 ] && grep -q 'guacd(restarting)' $T/o.txt && grep -q 'works without it' $T/o.txt && ! grep -qi 'roll back' $T/o.txt"

echo; echo "passed=$PASS failed=$FAIL"; [ "$FAIL" = 0 ]
