# App Base

The platform the products are built on. It provides everything an internal web application needs around its own features: accounts and secure sign-in, a team workspace, server monitoring and remote access, configuration, an audit log, backups, and an offline installer with updates and rollback. A product adds its own tabs and tables on top.

Built with FastAPI, React and TypeScript, PostgreSQL, Redis and nginx, and deployed as one Docker Compose stack on a Linux server. Remote Gate, Scenario Lab and Database Comparison Studio are built from it.

![Home](docs/images/home.png)

## What it includes

| Area | What you get |
|---|---|
| Sign-in and security | password policy and history, captcha and escalating lockout, sessions bound to the client IP, optional TOTP two-step sign-in with recovery codes, "remember this device", role changes applied to live sessions |
| Users and permissions | roles `user` and `admin`, enforced on the server; per-person tab visibility; Team Workspace groups with their own roles (Admin, Maintainer, Tester, Analyst, Viewer) |
| Team Workspace | groups, chat, a shared library with quotas, discussions, notifications |
| Monitoring | the backend's own health checks; Prometheus, Alertmanager and Grafana as an optional profile |
| Infrastructure Center | Linux servers watched over SSH with nothing installed on them: CPU, memory, disk, processes, services, logs, alerts |
| Remote Access | terminals and files (SSH/SFTP) and Windows or VNC desktops in the browser; per-person, per-server grants with separate rights for files, files into a desktop and the clipboard; network allow-lists enforced on the address actually connected to; sessions closed when access is removed or can no longer be checked |
| Audit | every change request and every security event recorded with user, IP, time and correlation id; kept on disk when the database does not answer and moved in later; hash-chained so changes are evident; visible per user and to administrators |
| Operations | offline install and update from one package, rollback, encrypted and verified backups, point-in-time recovery, hot standby, secrets and resource sizing |

<table>
<tr>
<td><img src="docs/images/infra.png" alt="Infrastructure Center: servers with CPU, memory and disk"></td>
<td><img src="docs/images/ra_access.png" alt="Remote Access: who can reach which server"></td>
</tr>
<tr>
<td><img src="docs/images/team_library.png" alt="Team Workspace library"></td>
<td><img src="docs/images/logs.png" alt="Audit log"></td>
</tr>
<tr>
<td><img src="docs/images/cfg_secrets.png" alt="Configuration: infrastructure secrets, status only"></td>
<td><img src="docs/images/login.png" alt="Sign-in page"></td>
</tr>
</table>

## What it does not include

- Single sign-on (OIDC, SAML) or LDAP. Accounts are local; two-step sign-in is TOTP only.
- A general permission matrix beyond the roles, group roles and Remote Access grants above.
- A tamper-proof audit log. The hash chain shows that a row was changed, inserted or deleted, but someone with write access to the database could rebuild the chain; keep its head hash elsewhere or forward events to a separate log system.
- Multi-host clustering. One host runs the stack; the optional hot standby runs on the same host.

## Quick start (development)

| OS | |
|---|---|
| Linux | `scripts/linux/dev-setup.sh` |
| macOS | `scripts/macos/dev-setup.sh` |
| Windows 10/11 | `.\scripts\windows\dev-setup.ps1` (Docker Desktop with WSL 2) |

Then open https://localhost. Without Docker, `bash testkit/stack.sh up` runs PostgreSQL, Redis, the backend and the Vite dev server on one machine, with simulated SSH servers and a desktop gateway stand-in ([docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)).

## Installing on a server

On a machine with internet access build one package; carry it to the server; run one command. The same command installs and updates, never deletes data volumes and never replaces the server's own secrets.

```bash
./make-release.sh                                   # build machine
sha256sum -c appbase-release_<version>.tar.gz.sha256 # server
tar xzf appbase-release_<version>.tar.gz && cd appbase-release_<version>
./install.sh --plan                                 # shows what it will do
sudo ./install.sh --dir /opt/appbase --host <server-name-or-ip>
```

Everything else (requirements, updates, rollback, certificates, sizing) is in [docs/INSTALL.md](docs/INSTALL.md).

## Making a product

```bash
git clone <app-base repository> my-product && cd my-product
python3 scripts/new-product.py --slug my-product --name "My" --accent "Product" --tagline "What it is for" --icon Rocket
```

`new-product.py` renames every identity token (containers, volumes, units, metrics, dashboards, the database, browser storage keys, the page title) and sets the brand. The product then adds its routers, a migration, and its tabs in `frontend-src/src/app/product.tsx`. Step by step in [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md#making-a-new-product).

## Documentation

| | |
|---|---|
| [User guide](docs/USER-GUIDE.md) | every platform tab, with screenshots |
| [Installation](docs/INSTALL.md) | install, update, rollback, certificates, sizing |
| [Configuration](docs/CONFIGURATION.md) | settings, secrets, environment variables |
| [Architecture](docs/ARCHITECTURE.md) | services, request path, module catalog, [decision records](docs/adr/) |
| [API](docs/API.md) | conventions and every route |
| [Security model](docs/SECURITY-MODEL.md) | controls, where they live, what was verified |
| [Threat model](docs/THREAT-MODEL.md) | assets, actors, threats and residual risk |
| [Backup and recovery](docs/BACKUP-RECOVERY.md) | what is backed up, recovery scenarios, drills |
| [Testing](docs/TESTING.md) | every suite and how to run it |
| [Development](docs/DEVELOPMENT.md) | local setup, conventions, making a product |
| [Troubleshooting](docs/TROUBLESHOOTING.md) | common problems and fixes |
| [Contributing](CONTRIBUTING.md) · [Security policy](SECURITY.md) · [Changelog](CHANGELOG.md) | |

## Repository layout

| Path | What lives there |
|---|---|
| `backend/` | FastAPI application (`app/`), tests, migrations, `schema.sql`, Dockerfile, pinned requirements |
| `frontend-src/` | React + TypeScript + Vite sources |
| `docker/` | compose file, nginx, monitoring and backup configuration, server-side helper scripts |
| `tests/` | shell suites for the installer, export, backup and recovery tooling (simulated Docker daemon) |
| `testkit/` | local stack, browser end-to-end checks, screenshot script |
| `tools/` | `dockerhealth` (Go), load-test helpers |
| `scripts/` | developer setup per OS, CI helpers, `new-product.py` |
| `ci/`, `.gitlab-ci.yml`, `Jenkinsfile` | CI pipelines |
| `docs/` | the documentation above |

## Status

Tested in this repository: backend unit and integration tests against PostgreSQL and Redis, the browser end-to-end suite against the local stack, and the install, update and backup scripts against a simulated Docker daemon. Not yet verified: a full install on a real Docker or Podman host, Remote Access against real Windows machines, and load on production hardware. See [docs/TESTING.md](docs/TESTING.md).
