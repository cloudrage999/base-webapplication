#!/usr/bin/env bash
# scripts/ci-local.sh -- run the same gates as the CI pipeline on any machine (no CI server needed).
#   scripts/ci-local.sh            everything that is available on this machine
#   scripts/ci-local.sh backend    one stage: backend | frontend | infra | security
# Missing tools are reported and SKIPPED (never silently passed); the exit code is non-zero if any
# check that did run failed.
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
STAGE="${1:-all}"; FAIL=0; SKIPPED=()
ok()   { printf '  \033[32mPASS\033[0m %s\n' "$*"; }
bad()  { printf '  \033[31mFAIL\033[0m %s\n' "$*"; FAIL=1; }
skip() { printf '  \033[33mSKIP\033[0m %s (%s not installed)\n' "$1" "$2"; SKIPPED+=("$1"); }
run()  { local name="$1"; shift; if "$@" >/tmp/ci-step.log 2>&1; then ok "$name"; else bad "$name"; sed 's/^/        /' /tmp/ci-step.log | tail -n 25; fi; }
have() { command -v "$1" >/dev/null 2>&1; }
want() { [ "$STAGE" = all ] || [ "$STAGE" = "$1" ]; }

if want backend; then
    echo "== backend"
    if have python3 && python3 -c "import pytest, fakeredis, yaml" 2>/dev/null; then
        # tests marked "needs Redis" expect one on 127.0.0.1:6390 (CI starts it; locally: redis-server --port 6390 --save "")
        if have redis-cli && redis-cli -p 6390 ping >/dev/null 2>&1; then
            run "pytest (full suite incl. Redis integration)" bash -c "cd backend/app && ENVIRONMENT=development python3 -m pytest ../tests -q -p no:cacheprovider -W ignore"
        else
            echo "  note: no Redis on :6390 -> running only the tests that need none"
            run "pytest (no-Redis subset)" bash -c "cd backend/app && ENVIRONMENT=development python3 -m pytest ../tests/test_login_gate.py ../tests/test_ws_multi_connection.py ../tests/test_placement.py ../tests/test_infra_consistency.py -q -p no:cacheprovider -W ignore"
        fi
    else skip "pytest" "pytest/fakeredis/pyyaml"; fi
    have ruff      && run "ruff (real bugs only)" ruff check backend                         || skip "ruff" ruff
    have pip-audit && run "pip-audit requirements.txt" bash -c "sed 's/#.*//' backend/requirements.txt | grep -v '^[[:space:]]*\$' > /tmp/req-audit.txt && pip-audit -r /tmp/req-audit.txt --no-deps --disable-pip" || skip "pip-audit" pip-audit
fi

if want frontend; then
    echo "== frontend"
    if have npm && [ -d frontend-src/node_modules ]; then
        run "tsc -b"            bash -c "cd frontend-src && npx tsc -b"
        run "vite build"        bash -c "cd frontend-src && npx vite build"
        run "bundle budget"     python3 scripts/check-bundle-budget.py
        run "contrast script"   bash -c "cd frontend-src && node scripts/contrast.mjs"
        run "Persian coverage"  bash -c "cd frontend-src && node scripts/check-i18n.mjs"
        run "npm audit (prod)"  bash -c "cd frontend-src && npm audit --omit=dev --audit-level=high"
    else skip "frontend checks" "npm / node_modules (run: cd frontend-src && npm ci)"; fi
fi

if want infra; then
    echo "== infra"
    have shellcheck && run "shellcheck" bash -c "shellcheck -S warning manage.sh export-for-offline.sh import-on-offline.sh docker/*.sh scripts/*.sh" || skip "shellcheck" shellcheck
    have hadolint   && run "hadolint Dockerfile" hadolint backend/Dockerfile || skip "hadolint" hadolint
    have yamllint   && run "yamllint" yamllint docker .github .gitlab-ci.yml renovate.json 2>/dev/null || skip "yamllint" yamllint
    if have docker && docker compose version >/dev/null 2>&1; then
        export POSTGRES_PASSWORD=x REDIS_PASSWORD=x ENCRYPTION_KEY=x GRAFANA_ADMIN_PASSWORD=x AKHQ_CLAIMS_TOKEN=x
        run "compose config (core)"       docker compose -f docker/docker-compose.yml config -q
        run "compose config (monitoring)" env COMPOSE_PROFILES=monitoring docker compose -f docker/docker-compose.yml config -q
    else skip "compose config" docker; fi
    if have nginx; then
        T="$(mktemp -d)"; mkdir -p "$T/certs" "$T/auth" "$T/logs" "$T/conf.d"
        openssl req -x509 -newkey rsa:2048 -nodes -keyout "$T/certs/server.key" -out "$T/certs/server.crt" -days 1 -subj "/CN=ci" 2>/dev/null
        
        sed "s#/etc/nginx/certs#$T/certs#; s#/etc/nginx/auth#$T/auth#; s#/var/log/nginx/access.log#$T/logs/a.log#" docker/nginx.conf > "$T/conf.d/default.conf"
        printf 'worker_processes 1; pid %s/n.pid; error_log %s/logs/e.log;\nevents{worker_connections 8;}\nhttp{ include /etc/nginx/mime.types; include %s/conf.d/*.conf; }\n' "$T" "$T" "$T" > "$T/main.conf"
        # nginx resolves upstream host names at load time: map the compose service names to loopback
        if grep -q backend_1 /etc/hosts || [ "$(id -u)" -eq 0 ]; then
            for h in backend_1 backend_2 backend_3 backend_4 akhq grafana; do grep -qE "[[:space:]]$h\$" /etc/hosts || echo "127.0.0.1 $h" >> /etc/hosts 2>/dev/null; done
        fi
        run "nginx -t" nginx -t -c "$T/main.conf"
    else skip "nginx -t" nginx; fi
    if have promtool; then
        run "promtool rules"  promtool check rules docker/monitoring/prometheus/alerts.yml
    else skip "promtool" promtool; fi
fi

if want security; then
    echo "== security"
    have trivy    && run "trivy fs (vuln+secret+misconfig, HIGH/CRITICAL)" trivy fs --quiet --scanners vuln,secret,misconfig --severity HIGH,CRITICAL --exit-code 1 --skip-dirs frontend-src/node_modules --skip-dirs old . || skip "trivy" trivy
    have gitleaks && run "gitleaks" gitleaks detect --no-banner --redact --source . || skip "gitleaks" gitleaks
fi

echo
[ "${#SKIPPED[@]}" -gt 0 ] && echo "skipped: ${SKIPPED[*]}"
[ "$FAIL" -eq 0 ] && { echo "ALL RUN CHECKS PASSED"; exit 0; } || { echo "SOME CHECKS FAILED"; exit 1; }
