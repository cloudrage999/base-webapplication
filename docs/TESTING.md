# Testing

Every layer has its own suite. CI runs the backend, frontend and infrastructure jobs on each push (`.gitlab-ci.yml`, `Jenkinsfile`, scripts in `ci/`). Run them locally before you open a merge request.

## Backend (pytest)

Needs PostgreSQL and Redis. The test stack provides both:

```bash
bash testkit/stack.sh up                       # PostgreSQL, Redis on 6379 and 6391, the backend, Vite
cd backend
source ../testkit/env.sh; unset REDIS_URL CONTROL_REDIS_URL SESSION_BIND_IP
python -m pytest -q tests
```

The suite covers the password policy, lockout and captcha, sessions (IP binding, several sessions, role change), multi-factor sign-in (RFC 6238 vectors, recovery codes, the full HTTP flow), remembered devices, tab access, admin user management, runtime settings validation, the audit edge, slot placement and failover, the WebSocket manager, Grafana access, the Team Workspace (groups, library, quotas, chat), the Infrastructure Center parsers and transport, and Remote Access grants, network limits and tickets.

`test_audit_durable.py` checks the hash chain (an edited, inserted or deleted row is found), the spool when the database is down and its replay, and correlation ids. `test_remote_security.py` checks that connections go to the vetted address (DNS rebinding, jump hosts, IPv4 and IPv6), that a failing access check closes a session after the grace period, the audit policy, and that files into a desktop and the clipboard need their own rights.

Unit tests that need a second Redis use the one on port 6391 (`stack.sh` starts it); some use 6390 (`redis-server --port 6390 --save '' --daemonize yes`, or let `conftest.py` start one).

## Frontend

```bash
cd frontend-src
npm ci
npx tsc -b && npx eslint src && npx vite build
node scripts/check-terminal.mjs    # the terminal's VT screen model
node scripts/contrast.mjs          # WCAG contrast of the colour pairs used by the UI
python3 ../scripts/check-bundle-budget.py   # first-load JavaScript budget
```

## Browser end-to-end (Playwright)

```bash
bash testkit/stack.sh up
bash testkit/e2e/run_all.sh        # one line per suite, logs in /tmp/e2e/logs
```

`e2e/crawl.py` opens every tab and sub-tab and fails on console errors, failed requests or layout wider than the window. `e2e/flows.py` does what people do in the platform tabs. `mfa_ui_check.py`, `remote_access_check.py` and `sim_ssh_check.py` exercise two-step sign-in and Remote Access against the simulated SSH server and the guacd stand-in (`testkit/sim/fakeguacd.py`). See [`testkit/README.md`](../testkit/README.md).

## Install, update, backup and recovery

The shell suites run the real scripts against a simulated Docker daemon (`tests/fakedocker/docker`) and the real `docker compose config`:

```bash
bash tests/test_export_flow.sh      # bundle contents, no secret leakage
bash tests/test_deploy_flow.sh      # fresh install, update, seeded install, refusals, rollback, manage.sh guards
bash tests/test_transfer_flow.sh    # damaged packages refused
bash tests/test_backup_layout.sh    # retention by age and size, the newest set always kept
```

With PostgreSQL server binaries on `PATH`, run as a non-root user: `tests/test_pitr_drill.sh`, `tests/test_replica.sh`, `tests/test_replica_failover.sh`. Details in [`tests/README.md`](../tests/README.md).

## Other checks

| Check | Command |
|---|---|
| Go health exporter | `cd tools/dockerhealth && go test ./...` |
| Python 3.11 compatibility of the backend | `bash tools/check_py311.sh` |
| Lint | `ruff check backend` |
| Everything CI runs, locally | `make ci` or `bash scripts/ci-local.sh` |

## What the tests do not cover

- A real Docker or Podman host. The install, update and backup scripts are tested against a simulated daemon; do the first real run on a test server.
- Real Windows desktops and real SSH servers of every distribution. Remote Access is tested against a simulated SSH server and a guacd stand-in.
- Load on production hardware. `tools/loadtest` exists; the figures in [SECURITY-MODEL.md](SECURITY-MODEL.md) come from a 2-vCPU sandbox.
