# Configuration

Configuration is layered. Each layer has one owner, and a value lives in exactly one place.

| Layer | Holds | Where | Changed by |
|---|---|---|---|
| Release | image version, compose profiles, slot policy | `docker/.env` | the operator on the server |
| Infrastructure secrets | PostgreSQL and Redis passwords, `ENCRYPTION_KEY`, Grafana admin password, backup passphrase | `docker/.env` (mode 600), rendered to `docker/secrets/*` | `docker/bootstrap-secrets.sh` (first install), `docker/secretsctl.sh`, `docker/rotate-db-password.sh` |
| Sizing | memory and CPU limits per container | managed block in `docker/.env` | `docker/resourcectl.sh plan` / `apply` |
| Build and network | proxy CA, package mirror | `docker/ca/*.crt`, `PIP_INDEX_URL` | the build machine only |
| Runtime settings | captcha, MFA policy, quotas, backup and audit retention | PostgreSQL table `app_config` (secret values Fernet-encrypted) | Configuration › System in the web UI (administrators) |
| Stored credentials | Remote Access and Infrastructure server passwords and keys | PostgreSQL, Fernet-encrypted with `ENCRYPTION_KEY` | administrators, in the web UI |

## Secrets

`docker/bootstrap-secrets.sh` generates every secret on the server at the first install. Nothing secret ships in a release package unless the operator asks for `--with-state` or `--with-data`. When a database volume already exists but `docker/.env` has no `POSTGRES_PASSWORD`, the installer refuses to continue rather than guess; restore the file from your secrets backup.

The backend refuses to start outside `ENVIRONMENT=development` when:

- `DATABASE_URL` still has the development placeholder password (`change-me`);
- `ENCRYPTION_KEY` is missing.

`./manage.sh secrets-check` reports missing, default and weak secrets.

## Runtime settings (Configuration › System)

Validated on the server (type and range), stored in `app_config`, audited as `config_changed`, and applied on every backend slot. The page shows the effective value and where it came from (default, environment or database).

| Key | Default | Meaning |
|---|---|---|
| `MFA_REQUIRED` | `off` | multi-factor sign-in required for `off`, `admins` or `all` |
| `CAPTCHA_SITE_KEY` / `CAPTCHA_SECRET_KEY` | empty | hCaptcha instead of the built-in picture captcha (secret stored encrypted) |
| `WS_USER_QUOTA_MB` | 10240 | Team library storage per user |
| `WS_ITEM_MAX_MB` | 64 | largest single shared item |
| `BACKUP_INTERVAL_HOURS` | 6 | hours between automatic backups |
| `BACKUP_RETENTION_DAYS` | 30 | daily and manual backups kept |
| `BACKUP_RECENT_KEEP` | 8 | frequent backup sets kept |
| `BACKUP_PRE_UPDATE_KEEP` | 5 | pre-update backups kept |
| `BACKUP_MAX_TOTAL_GB` | 50 | size cap of the backup folder |
| `AUDIT_LOG_RETENTION_DAYS` | 90 | audit entries older than this are removed |
| `REDIS_URL` | `redis://redis:6379/0` | data-plane Redis |

## Remote Access settings (Monitoring › Infrastructure › Settings)

Stored in the `infra_settings` table, changed by administrators, every change audited (`infra_settings`).

| Setting | Default | Meaning |
|---|---|---|
| `allow_terminal` | off | remote sessions (terminals, files, desktops) as a whole |
| `allowed_networks` | empty | networks every remote-session target must resolve into (empty = no limit) |
| `record_sessions` | off | keep a recording of desktop sessions |
| `revalidation_grace_s` | 30 | an open session whose access cannot be checked (database, DNS or Redis not answering) is closed after this many seconds; 0 = at once |
| `audit_policy` | `durable` | when a session may open: `strict` (its opening is in the database), `durable` (in the database or the audit spool), `best_effort` (always) |
| `allow_process_control`, `allow_service_control` | off | actions on monitored servers |

## Environment variables of the backend

Set in `docker/docker-compose.yml` (from `docker/.env`) or, for local development, in your shell.

| Variable | Default | Meaning |
|---|---|---|
| `ENVIRONMENT` | `development` | anything else enables the production checks above |
| `DATABASE_URL` | `postgresql+asyncpg://postgres@postgres:5432/app_db` | the password is injected from the Docker secret |
| `REDIS_URL`, `CONTROL_REDIS_URL` | `redis://redis:6379/0`, `redis://redis-ctl:6379/0` | data and control plane |
| `ENCRYPTION_KEY` | – | Fernet key for stored credentials (from the Docker secret) |
| `SESSION_BIND_IP` | `1` | a session only works from the IP it was created from |
| `SESSION_SINGLE` | `0` | `1`: a new sign-in ends the older sessions of that user |
| `WS_REQUIRE_TICKET` | `0` | `1`: refuse the older `?token=` WebSocket form |
| `REMEMBER_DAYS`, `REMEMBER_MAX_DEVICES` | `30`, `8` | "Remember this device" |
| `REMOTE_MAX_UPLOAD_MB` | `2048` | largest Remote Access upload |
| `GUACD_ADDR` | `guacd:4822` | desktop gateway |
| `INFRA_MAX_PARALLEL` | `32` | parallel SSH collections |
| `PLACEMENT_MODE`, `PLACEMENT_SLOTS` | `slot`, `1,2,3,4` | slot placement (written by the installer) |
| `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_STATEMENT_TIMEOUT_MS` | `20`, `40`, `60000` | database pool |
| `AUTO_MIGRATE` | `1` | apply pending migrations at start-up |
| `ENABLE_API_DOCS` | `0` | serve `/docs` and `/openapi.json` (nginx blocks them anyway) |
| `LOG_LEVEL` | `INFO` | |
| `AUDIT_SPOOL_DIR` | `/audit-spool` | where audit events wait while PostgreSQL does not answer (the `audit-spool` volume, shared by all slots) |

## Server-side variables (`docker/.env`)

| Variable | Default | Meaning |
|---|---|---|
| `APP_VERSION` | `latest` | application image tag; the installer sets a real tag so rollback works |
| `COMPOSE_PROFILES` | empty | optional services: `monitoring`, `logs`, `replica` |
| `SLOTS` | `auto` | backend slots: `auto`, a number, or `keep` |
| `REDIS_MAXMEMORY` | `4gb` | Redis memory cap (`noeviction`) |
| `BACKUP_MIRROR`, `BACKUP_MIRROR_DIR` | off | copy every backup set to a second folder |
| `OFFSITE_DEST` | – | target for `./manage.sh offsite-push` |

The full list with comments is in `docker/.env.example`.
