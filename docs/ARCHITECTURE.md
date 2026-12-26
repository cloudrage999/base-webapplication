# Architecture

App Base is a platform, not a finished product. It provides what every internal web application needs (accounts, sign-in, permissions, a team workspace, server monitoring and remote access, configuration, audit, backups, offline install and update) so that a product only adds its own tabs and tables. Remote Gate, Scenario Lab and Database Comparison Studio are built from it.

This page describes what the code does today. Where something is planned or only partly built, it says so.

## Runtime view

One Linux host runs a Docker Compose stack (`docker/docker-compose.yml`). Only nginx publishes ports (80 and 443).

```
browser ──TLS──▶ nginx ──▶ backend-1 … backend-N   (FastAPI, one "slot" each)
                   │            │      │
                   │            │      ├──▶ PostgreSQL  (users, groups, settings, workspace, audit, product tables)
                   │            │      ├──▶ Redis       (data plane: caches, counters, short-lived state)
                   │            │      ├──▶ redis-ctl   (control plane: sessions, tickets, slot placement)
                   │            │      └──▶ guacd       (RDP / VNC desktops for Remote Access)
                   │            └──SSH──▶ monitored and remote servers (Infrastructure Center, Remote Access)
                   └──▶ Grafana (admins only, through an nginx auth check)
```

| Service | Image / technology | Job |
|---|---|---|
| nginx | nginx | TLS 1.2/1.3, security headers, CSP, per-route body limits, rate limits on sign-in routes, routing to the user's slot |
| backend-1…N | Python 3.11, FastAPI, SQLAlchemy (asyncpg) | HTTP API and WebSockets; one event loop per container |
| postgres | PostgreSQL 15 | durable data |
| postgres-replica | PostgreSQL 15 (profile `replica`) | optional hot standby |
| redis | Redis 7, `noeviction` | data-plane state; everything carries a TTL |
| redis-ctl | Redis 7 | control plane: sessions, one-time tickets, slot heartbeats. Kept separate so a full data Redis cannot sign everybody out |
| guacd | guacamole/guacd | desktop protocol gateway on the internal network; port 4822 is not published |
| backup | shell (`docker/backup/backup.sh`) | scheduled, encrypted, checksummed and signed backups |
| dockerproxy, dockerhealth | socket proxy + Go (`tools/dockerhealth`) | read-only container status for Monitoring; restarts a container that stays unhealthy (bounded) |
| prometheus, alertmanager, grafana, exporters | profile `monitoring` | metrics, alerts, dashboards |
| loki, promtail | profile `logs` | optional central logs |

### Backend slots

Each backend container is a *slot*. Long-lived connections (WebSockets, terminals, desktops) live inside one slot, so all requests of one user must reach the same slot. At sign-in the backend picks the least-loaded live slot (`backend/app/placement.py`) and writes it into the session token (`<slot>.<user_id>.<random>`); nginx reads the slot from the token and routes without a lookup. Slots send heartbeats to redis-ctl every 5 s (15 s TTL). If a slot dies (its heartbeat expired), `slot_failover.py` moves a user's session to a live slot on the next GET request; open WebSockets, terminals and desktops of the dead slot have to be reopened. The number of slots is sized for the host at install time (`SLOTS=auto`, see [INSTALL.md](INSTALL.md#backend-slots-sizing-and-capacity)).

### Request path

1. nginx terminates TLS, applies the method allow-list, body limit and rate limit, and proxies to the slot.
2. `ApiEdge` (`backend/app/edge.py`) gives the request a correlation id (`X-Request-ID`), adds `Cache-Control: no-store` and records every change request (POST, PUT, PATCH, DELETE) as an `api_change` audit event unless the endpoint wrote its own. Audit events are written durably (`audit_log.py`: database, else the spool) and hash-chained.
3. The route dependency (`auth.get_current_user`, `deps.require_admin`) checks the bearer token in redis-ctl, the IP binding and the MFA enrolment rule. Admin routes are refused server-side; the UI only hides them.
4. The handler validates the body with pydantic and talks to PostgreSQL with bound parameters.

### Real-time

`/ws/{user_id}` carries notifications to the browser (role change, chat, workspace events, job progress). A browser asks for a one-time 30-second ticket first (`ws_ticket.py`) so the session token never appears in a URL. `ws_manager.py` keeps several connections per user (one per open tab) and applies backpressure; a product can register message types to be batched (`BATCHABLE_TYPES`), nothing is batched by default.

`/ws/remote/{sid}` and `/ws/infra/{sid}` carry remote desktops and terminals. They use their own one-time tickets and re-check the grant when connecting.

## Module catalog

### Backend (`backend/app`)

| Module | Responsibility |
|---|---|
| `main.py` | app assembly: middleware, routers, `/health`, `/metrics`, the notification WebSocket, startup (migrations, background jobs) |
| `config.py` | environment settings; refuses to start outside development with a default database password or no `ENCRYPTION_KEY` |
| `app_config.py` | runtime settings stored in PostgreSQL (`app_config`), validated, audited, synced across slots |
| `auth.py`, `routers/auth.py` | sessions, sign-in, lockout, captcha, password policy, remembered devices, MFA flow |
| `mfa.py`, `qr.py`, `captcha_image.py`, `remember_device.py`, `common_passwords.py`, `security_utils.py` | the building blocks behind sign-in |
| `routers/admin.py` | user administration, tab access, MFA policy and reset, placement |
| `tab_access.py` | which main tabs a person is offered (visibility only, not a permission) |
| `audit_log.py`, `admin_events.py`, `edge.py`, `request_context.py` | durable, hash-chained audit events with correlation ids, admin notifications, change-request recording |
| `placement.py`, `slot_failover.py` | slot choice and failover |
| `ws_manager.py`, `ws_ticket.py` | WebSocket connections and tickets |
| `monitoring_api.py`, `ops_metrics.py`, `grafana_access.py` | Monitoring tab data, Prometheus metrics, Grafana sign-in for admins |
| `infra/` | Infrastructure Center (SSH monitoring of Linux servers: `engine`, `transport`, `parse`, `script`, `store`, `api`) and Remote Access (`remote.py`: terminals, SFTP, desktops through guacd, grants, network limits) |
| `workspace/` | Team Workspace: groups and roles, library with quotas, chat, discussions, notifications, profile |
| `routers/home.py` | the Home tab's data |
| `bg.py`, `cache.py`, `routecache.py` | background tasks, small caches |
| `auto_migrate.py` + `backend/scripts/migrate.py` | forward-only SQL migrations applied at start-up |

### Frontend (`frontend-src/src`)

React 18, TypeScript, Vite, Tailwind, TanStack Query, Zustand.

| Path | Responsibility |
|---|---|
| `app/product.tsx` | the one file a product edits: its name, icon, tabs, Home block, settings sections and tour steps |
| `components/layout/AppShell.tsx` | the shell: side rail, top bar, tab routing, lazy loading |
| `features/home`, `features/workspace`, `features/monitoring`, `features/infra`, `features/remote`, `features/configuration`, `features/admin`, `features/logs` | the platform tabs |
| `components/ui`, `components/team`, `components/personalize`, `components/auth` | shared UI, sharing dialogs, Personalise, sign-in |
| `lib/api.ts`, `lib/websocket.ts` | HTTP client (token, 401/403 handling), notification socket |
| `store/` | client state (auth, theme, tabs, tour) |

### Operations

| Path | Responsibility |
|---|---|
| `export-for-offline.sh`, `import-on-offline.sh`, `make-release.sh`, `release-install.sh`, `INSTALL.sh`, `make-transfer-package.sh` | offline build, install and update |
| `manage.sh` | day-to-day operations on the server (status, backups, restore, rollback, certificates, slots) |
| `docker/` | compose file, nginx, secrets bootstrap and rotation, backup, DR tools, monitoring config |
| `tests/` | shell suites for the deploy, export, transfer, backup, PITR and replica flows (run against a fake Docker) |
| `testkit/` | a local stack and the browser end-to-end checks |

## How a product extends the platform

A product is a copy of App Base renamed with `scripts/new-product.py` ([DEVELOPMENT.md](DEVELOPMENT.md#making-a-new-product)). It then adds:

- backend routers in its own package, included in `main.py`;
- tables in a migration under `backend/scripts/migrations/`;
- tabs, Home block, settings sections and tour steps in `frontend-src/src/app/product.tsx`.

Platform fixes flow between repositories as patches; the platform files are kept identical where possible so they apply cleanly.

## Decisions

Architecture decisions are recorded in [adr/](adr/).

## Known limits

- Single host. There is no multi-host clustering; the hot standby is on the same Docker host.
- Users are not moved between slots after sign-in (except on slot failure).
- No single sign-on (OIDC, SAML) or LDAP; no WebAuthn keys. Local accounts with TOTP only.
- Roles are `user` and `admin`, plus the per-group roles of the Team Workspace and per-server Remote Access grants. There is no general permission matrix.
- The audit log is tamper-evident (hash chain), not tamper-proof: someone with database write access can rebuild the chain.
