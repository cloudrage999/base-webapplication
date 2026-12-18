# App Base

The platform the products are built on: FastAPI + React/TypeScript + nginx + Docker, with PostgreSQL and Redis.
It has no business features of its own. It brings everything a product needs around them:

- **Sign-in and security:** passwords with policy and history, two-step sign-in, CAPTCHA, sessions bound to one device,
  roles, per-user tab access, a full audit log.
- **Team Workspace:** groups, chat, a shared library, discussions, notifications, per-user storage and backups.
- **Monitoring:** the backend's own health, Prometheus and Grafana, plus the Infrastructure Center (servers over SSH,
  processes, services, logs, alerts) and Remote Access (terminal, files, Windows / VNC desktops through guacd).
- **Admin Panel, Configuration, Logs, Personalise** (themes, pointer effects, layout).
- **Operations:** offline export / import, native install, updates with rollback, backups and disaster recovery,
  secrets and resource sizing, all covered by tests that run against a simulated Docker daemon.

## Making a product

```bash
git clone app-base my-product && cd my-product
python3 scripts/new-product.py --slug my-product --name "My" --accent "Product" --tagline "What it is for" --icon Rocket
```

`new-product.py` renames every identity token (containers, volumes, systemd units, metrics, dashboards, the database,
browser storage keys, the page title) and sets the brand. The product then adds its own tabs in
`frontend-src/src/app/product.tsx` (`PRODUCT_TABS`, `PRODUCT_HOME`, `PRODUCT_SETTINGS`, `PRODUCT_TOURS`), teaches
Team Workspace about its own items in `frontend-src/src/app/registry.ts`, and lists its tab ids in
`backend/app/tab_access.py` (`PRODUCT_TABS`) so administrators can hide them per user.

## Quick start (development)

| OS | |
|---|---|
| Windows 10/11 | `.\scripts\windows\dev-setup.ps1` (Docker Desktop with WSL 2) |
| macOS | `scripts/macos/dev-setup.sh` |
| Linux | `scripts/linux/dev-setup.sh` |

Then https://localhost. Without real servers, `REMOTE_SIM=1` in `backend/.env` simulates SSH servers on the backend
machine (never in production: refused when `ENVIRONMENT=production`).

## Where things are

| Path | What lives there |
|---|---|
| `backend/` | FastAPI application (`app/`), tests (`tests/`), SQL migrations (`scripts/migrations`), `schema.sql`, `Dockerfile`, pinned `requirements*` |
| `frontend-src/` | React + TypeScript + Vite sources (the built bundle goes to `frontend-src/dist`, never committed) |
| `docker/` | `docker-compose.yml`, `nginx.conf`, monitoring and backup configs, and the host-side helper scripts (secrets, resources, DR, slots, certificates) |
| `tools/` | `dockerhealth` (container health exporter, Go), load-test helpers |
| `testkit/` | the browser and live-stack test kit (Playwright; desktop gateway stand-in) |
| `tests/` | shell test suites for the installer / export / backup tooling (simulated Docker daemon) |
| `scripts/` | developer setup per OS, the test runner, CI helpers, `new-product.py`, the documentation generator (`scripts/docs`) |
| `ci/` | scripts the Jenkins / GitLab pipelines call |
| `docs/en/` | the generated guides (Word and PDF): installation, user manual, developer, security, backup and recovery, complete |

## Entry points at the project root (packaged and installed next to `docker/`)

| Script | Runs on | Purpose |
|---|---|---|
| `make-release.sh` | build machine | **one** `build/appbase-release_<version>.tar.gz` for every server scenario |
| `release-install.sh` → `install.sh` | server | detects raw server / Docker only / existing install and does the right thing (`--plan` shows it) |
| `make-transfer-package.sh`, `export-for-offline.sh`, `export-prereqs.sh`, `export-native.sh` | build machine | the building blocks used by `make-release.sh` |
| `INSTALL.sh`, `import-on-offline.sh`, `install-prereqs.sh`, `install-native.sh`, `preflight-check.sh` | server | the building blocks used by `install.sh` |
| `manage.sh` | server (installed into the deployment folder) | day-to-day operations: status, logs, backups, restore, rollback, certificates |

`make help` lists the developer commands (`make ci`, `make test`, `make release`, `make clean`).

## Tests

| | |
|---|---|
| Backend | `cd backend && python -m pytest tests` (needs PostgreSQL and Redis; see `testkit/README.md`) |
| Frontend | `cd frontend-src && npm run build` (eslint, TypeScript, Vite), `node scripts/check-terminal.mjs`, `node scripts/contrast.mjs` |
| Install / update / backup | `bash tests/test_export_flow.sh`, `tests/test_deploy_flow.sh`, `tests/test_transfer_flow.sh`, `tests/test_backup_layout.sh` |
| Browser | `testkit/` (`KIT_API`, `KIT_UI`, `KIT_USER`, `KIT_PW` point it at a running stack) |
