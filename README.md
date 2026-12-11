# Market Simulator Web

FastAPI + React/TypeScript + nginx + Docker. Orders go to an MMTP hub; Redis / PostgreSQL / Redpanda hold state; reference data and the
order book are read, read-only, from the exchange's Oracle database.

**Start here:** [ARCHITECTURE.md](ARCHITECTURE.md) · [DEVELOPMENT.md](DEVELOPMENT.md) · [CONTRIBUTING.md](CONTRIBUTING.md) ·
[CHANGELOG.md](CHANGELOG.md) · [docs/](docs/)

## Quick start (development)

| OS | |
|---|---|
| Windows 10/11 | `.\scripts\windows\dev-setup.ps1` (Docker Desktop with WSL 2) |
| macOS | `scripts/macos/dev-setup.sh` |
| Linux | `scripts/linux/dev-setup.sh` |

Then https://localhost. No Oracle at hand: `FAKE_ORACLE=1` in `backend/.env`. Platforms and CPU architectures:
[docs/PLATFORM_SUPPORT.md](docs/PLATFORM_SUPPORT.md).

## Where things are

| Path | What lives there |
|---|---|
| `backend/` | FastAPI application (`app/`), tests (`tests/`), SQL migrations (`scripts/migrations`), `Dockerfile`, pinned `requirements*` |
| `frontend-src/` | React + TypeScript + Vite sources (the built bundle is produced into `frontend-src/dist`, never committed) |
| `tools/` | Go services (`hubd`, `respd`, `genworker`, `dockerhealth`, `mockhub`) and benchmark helpers |
| `docker/` | `docker-compose.yml`, `nginx.conf`, monitoring/backup/akhq configs and the host-side helper scripts (secrets, resources, DR, slots, certs) |
| `docs/` | platform support, development setup, Docker guide, dependency matrix, repository structure, Git workflow, project timeline, Visual Query Builder, build artifacts; server guides and the generated Word/PDF books (`scripts/docs`) |
| `scripts/` | developer setup per OS (`windows/`, `macos/`, `linux/`), test runner (`testing/`), CI helpers, benchmarks, the documentation generator (`scripts/docs`) |
| `ci/` | scripts the Jenkins / GitLab pipelines call (`env-report.sh`, `test-backend.sh`, `test-frontend.sh`, `verify-release.sh`) |
| `tests/` | shell test suites for the installer/export/backup tooling (simulated Docker daemon) |

## Entry points at the project root (kept here on purpose: they are packaged and installed as siblings of `docker/`)

| Script | Runs on | Purpose |
|---|---|---|
| `make-release.sh` | build machine (Jenkins) | **one** `build/marketsim-release_<version>.tar.gz` for every server scenario |
| `release-install.sh` → `install.sh` | server | detects raw server / Docker only / existing install and does the right thing (`--plan` shows it) |
| `make-transfer-package.sh`, `export-for-offline.sh`, `export-prereqs.sh`, `export-native.sh` | build machine | the building blocks used by `make-release.sh` |
| `INSTALL.sh`, `import-on-offline.sh`, `install-prereqs.sh`, `install-native.sh`, `preflight-check.sh` | server | the building blocks used by `install.sh` |
| `manage.sh` | server (installed into the deployment dir) | day-to-day operations, backups, restore, rollback, certificates |

`make help` lists the developer commands (`make ci`, `make test`, `make release`, `make clean`). Generated output (`build/`, bundles,
`performance/`, `*.rdb`) is git-ignored; `make clean` removes it.

## Guides in `docs/`

| Guide | |
|---|---|
| [PLATFORM_SUPPORT.md](docs/PLATFORM_SUPPORT.md) | operating systems, CPU architectures, Oracle client, limitations |
| [DEVELOPMENT_SETUP.md](docs/DEVELOPMENT_SETUP.md) | setting up Windows, macOS and Linux workstations |
| [DOCKER_GUIDE.md](docs/DOCKER_GUIDE.md) | compose files, images, build arguments, offline builds |
| [DEPENDENCY_MATRIX.md](docs/DEPENDENCY_MATRIX.md) | runtime / development / test / host / server dependencies |
| [REPOSITORY_STRUCTURE.md](docs/REPOSITORY_STRUCTURE.md) | folders and their boundaries |
| [GIT_WORKFLOW.md](docs/GIT_WORKFLOW.md) | branches, commits, releases, selective checkout |
| [QUERY_BUILDER.md](docs/QUERY_BUILDER.md) | the Visual Oracle Query Builder: safety, API, using it in a module |
| [BUILD_ARTIFACTS.md](docs/BUILD_ARTIFACTS.md) | where release packages and downloaded dependencies belong (not in Git) |
| [PROJECT_TIMELINE.md](docs/PROJECT_TIMELINE.md) | how the project evolved |
