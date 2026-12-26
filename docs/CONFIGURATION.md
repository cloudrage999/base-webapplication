# Configuration

Configuration is layered. Each layer has one owner, and a value lives in exactly one place.

| Layer | Holds | Where | Changed by |
|---|---|---|---|
| Release | image version, compose profiles, slot policy | `docker/.env` | the operator on the server |
| Secrets of the stack | PostgreSQL and Redis passwords, `ENCRYPTION_KEY`, Grafana admin password, backup passphrase | `docker/.env` (mode 600), rendered to `docker/secrets/*` | `docker/bootstrap-secrets.sh` (first install), `docker/secretsctl.sh`, `docker/rotate-db-password.sh` |
| Sizing | memory and CPU limits per container | managed block in `docker/.env` | `docker/resourcectl.sh plan` / `apply` |
| Build and network | proxy CA, package mirror | `docker/ca/*.crt`, `PIP_INDEX_URL` | the build machine only |
| Runtime settings | captcha, MFA policy, quotas, backup and audit retention | PostgreSQL table `app_config` (secret values Fernet-encrypted) | Configuration › Settings in the web UI (administrators) |
| Install settings | database and Redis addresses, host name, TLS, slots | `docker/.env`, `docker/docker-compose.yml` | the operator on the server; never the web UI, because the application needs them to start |

## Secrets

`docker/bootstrap-secrets.sh` generates every secret on the server at the first install. Nothing secret ships in a release package unless the operator asks for `--with-state` or `--with-data`. When a database volume already exists but `docker/.env` has no `POSTGRES_PASSWORD`, the installer refuses to continue rather than guess; restore the file from your secrets backup.

The backend refuses to start outside `ENVIRONMENT=development` when:

- `DATABASE_URL` still has the development placeholder password (`change-me`);
- `ENCRYPTION_KEY` is missing.

`./manage.sh secrets-check` reports missing, default and weak secrets.

## Runtime settings (Configuration › Settings)

The page shows each setting in plain words, in groups, with its value, its default and when a change takes effect. Values are validated on the server by kind (a choice, a whole number in its range, one line of text, a secret), stored in `app_config`, audited as `config_changed`, and applied on every backend slot within about a second. A value saved on the page wins over the environment variable of the same name; without one the environment, then the default, applies. A product adds its own settings with `app_config.register()`.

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

## Environment variables of the backend

Set in `docker/docker-compose.yml` (from `docker/.env`) or, for local development, in your shell.

| Variable | Default | Meaning |
|---|---|---|
| `ENVIRONMENT` | `development` | anything else enables the production checks above |
| `DATABASE_URL` | `postgresql+asyncpg://postgres@postgres:5432/app_db` | the password is injected from the Docker secret |
| `REDIS_URL`, `CONTROL_REDIS_URL` | `redis://redis:6379/0`, `redis://redis-ctl:6379/0` | data and control plane |
| `ENCRYPTION_KEY` | – | Fernet key for two-step sign-in secrets and secret settings (from the Docker secret) |
| `SESSION_BIND_IP` | `1` | a session only works from the IP it was created from |
| `SESSION_SINGLE` | `0` | `1`: a new sign-in ends the older sessions of that user |
| `WS_REQUIRE_TICKET` | `0` | `1`: refuse the older `?token=` WebSocket form |
| `REMEMBER_DAYS`, `REMEMBER_MAX_DEVICES` | `30`, `8` | "Remember this device" |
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
