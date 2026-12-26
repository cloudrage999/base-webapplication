# Backup and disaster recovery


## What is protected and how

App Base keeps its state in five places. Only some of them are authoritative; the others rebuild themselves. The backup service (container `appbase-backup`) writes encrypted, checksummed, signed sets of the first four and can mirror them off the server.

| Data | File in each backup set | Authoritative? | If lost without a backup |
|---|---|---|---|
| PostgreSQL (users, groups, configuration, team workspace data, Infrastructure and Remote Access servers, alert rules, audit log, and the tables of the product built on the platform) | `pg-HHMMSS.dump.enc` (pg_dump -Fc, checked with pg_restore -l) | Yes | Everything configured by people is gone |
| Secrets and configuration (`.env`, `docker/secrets/` incl. ENCRYPTION_KEY, certificates, nginx and monitoring config) | `config-HHMMSS.tgz.enc` (the backup passphrase itself is NOT inside) | Yes | Stored credentials in the database cannot be decrypted without ENCRYPTION_KEY |
| Redis data (sessions, lockout counters, cached settings, short-lived state) | `redis-HHMMSS.rdb.gz.enc` | Partly | Everything in it is rebuildable; without it users sign in again |
| Grafana (dashboards and users created in the UI) | `grafana-HHMMSS.tgz.enc` | No | Hand-made dashboards; the provisioned ones return |
| Prometheus history, live remote sessions | not backed up | No (rebuildable) | Metrics history starts again; remote terminals and desktops are reopened |
| Audit spool (`audit-spool` volume) | not backed up | Normally empty | Holds audit events only while PostgreSQL does not answer; they move into the database (and so into the next backup) as soon as it answers. `GET /api/admin/audit/health` shows how many are waiting |
| Every set also holds | `MANIFEST` (size and sha256 of each file) and `MANIFEST.hmac` (signed with the passphrase) |  | Detects corruption and tampering |


### Encryption

Every data file is compressed and then encrypted with AES-256-CBC (PBKDF2, 600,000 iterations). Without a passphrase the backup refuses to run rather than leave a plain file ("NO PASSPHRASE: refusing to leave an unencrypted backup"). `BACKUP_PASSPHRASE` is generated on first start and is deliberately not inside the config archive: store it off the server (password manager or safe). If it is lost, the backups are unreadable. `RESTORE.txt` next to the backups explains how to open any file with plain `openssl` on any machine.


### Schedule, folders and rotation

| Folder (`backups/auto/`) | Made | Kept |
|---|---|---|
| `recent/<date>` | Every BACKUP_INTERVAL_HOURS (default 6) | Newest BACKUP_RECENT_KEEP (8) |
| `daily/<date>` | The first good set of each day | BACKUP_RETENTION_DAYS (30) |
| `manual/<date>` | `./manage.sh backup-now` | BACKUP_RETENTION_DAYS |
| `pre-update/<date>` | Before an update | Newest BACKUP_PRE_UPDATE_KEEP (5) |

When the total exceeds BACKUP_MAX_TOTAL_GB (50) the oldest sets go first; the newest complete set of every kind is never removed, so the limit cannot leave you without a backup. All five BACKUP_* limits are keys in Configuration > System and are read before every run. The update importer also writes `backups/pre-<version>_*.dump` (a verified database dump) and `backups/state-*.tar.gz`.

> **Note.** A backup that sits on the same disk as the data is not a disaster-recovery copy. Set up at least one of the three off-server routes below the same day you install.


## Operations: every command

| Command | What it does |
|---|---|
| `./manage.sh backup-now [tag]` | Runs one backup now (into `manual/`). |
| `./manage.sh backups` | Lists the sets with size and age. |
| `./manage.sh backup-verify [folder]` | Checks hashes, the signature and really decrypts every file. |
| `./manage.sh restore-test [dump]` | Restores into a scratch database and counts rows; live data untouched. |
| `./manage.sh restore <dump>` | Restores the database only (stops the backends, asks you to type RESTORE). |
| `./manage.sh restore-all <folder>` | Full recovery: verifies the set, restores `.env`/secrets/certs, loads PostgreSQL and Redis, restores Grafana, starts everything and waits until healthy. |
| `./manage.sh backup-export [file]` / `backup-bundle` | Packs the backup folder into one tar you own (for another machine). |
| `./manage.sh dr-status` | One screen: last backup, off-site copy, last restore drill, WAL stream, your recovery point. |
| `./manage.sh dr-drill` | Really restores the newest backup into a scratch database (schedule it weekly). |
| `./manage.sh offsite-push` / `offsite-status` | Copies backups to OFFSITE_DEST (`user@host:/path` or a mounted path) and compares checksums on the far side. |
| `./manage.sh pitr-enable \| pitr-disable \| pitr-status` | Continuous WAL streaming: recovery point in seconds instead of up to 6 hours. |
| `./manage.sh pitr-restore "<time>"` / `pitr-rollback` | Rebuilds PostgreSQL as of that time into a NEW volume and keeps the old one; `pitr-rollback` returns to it. |
| `./manage.sh schedule-install` (root) | Installs the cron entries: `crash-sweep` every minute, log archive, weekly drill, off-site push. |
| `./manage.sh crash-sweep \| crashes [N] \| crash-show [n]` | Crash, OOM and restart records under `logs/crash/` (exit code, OOM flag, last 4,000 log lines, host memory and disk), kept 60 days; they survive container re-creation. |
| `docker/secretsctl.sh backup <file>` / `restore <file>` / `render` | Backs up, restores and re-renders `docker/secrets/` (encrypted archive). |


### Getting copies off the server

- `./manage.sh backup-export` writes one tar; copy it with `scp`.
- Set `BACKUP_MIRROR=1` and `BACKUP_MIRROR_DIR` (a second disk, NFS share or USB drive): the same layout is mirrored after every run, complete files only.
- Set `OFFSITE_DEST` (and optionally `OFFSITE_SSH_OPTS="-i /root/.ssh/id_ed25519"`) and run `offsite-push`; or `sudo rsync -a backups/auto/ user@other:/safe/auto/`.
- Always keep, off the server: `BACKUP_PASSPHRASE`, `ENCRYPTION_KEY` and an encrypted secrets archive (`secretsctl.sh backup`).


### Recovery objectives

|  | Without PITR | With PITR (`pitr-enable`) | With a hot standby (`replica-enable`) |
|---|---|---|---|
| RPO (data you can lose) | Up to BACKUP_INTERVAL_HOURS (default 6 h, minimum 1 h) | Seconds (continuous WAL) | Seconds: what the standby had replayed (`replica-status` shows how far behind it is) |
| RTO (time to be back) | Dump size plus image start: minutes for a small database | Base backup plus WAL replay: longer for a large database | About a minute: `replica-promote` (no restore step) |

> **Note.** A hot standby protects against losing the database disk or volume, not against mistakes: a wrong delete is copied to the standby within seconds. Keep backups and PITR for those. The standby runs on the same Docker host, so for the loss of the whole server you still need the off-site copies (scenario 2).


### PostgreSQL hot standby

- `./manage.sh replica-enable`: adds one replication line to pg_hba (reload, no restart), creates the slot `appbase_standby` with the WAL the primary may keep for it capped at REPLICA_MAX_WAL_GB (default 20 GB, so a dead standby can never fill the disk), adds `replica` to COMPOSE_PROFILES and starts `postgres-replica`. The first start copies the database with pg_basebackup; after that it streams. Running it again is harmless.
- `./manage.sh replica-status`: role (standby, read-only), stream state, bytes and seconds behind, last replayed commit; exit code 0 only when streaming, so it can feed your own monitoring. `dr-status` shows the same in one line.
- `./manage.sh replica-promote`: stops the primary (if it still runs), promotes the standby, makes its volume POSTGRES_VOLUME, starts the application on it and starts a new WAL chain for PITR. The old primary volume is kept (its name is in docker/.replica-previous-volume). Afterwards run `replica-enable` again to build a fresh standby.
- `./manage.sh replica-disable`: stops the standby, releases its slot and removes the profile; its volume is kept until you remove it with `docker volume rm`.
- The password is kept in a private passfile inside the standby volume, never in postgresql.auto.conf. Same postgres image as the primary: nothing new goes into the offline bundle.


## Scenarios: what to do when …

Each scenario lists the situation, what is still safe, the steps and how to check the result. `<dep>` is the deployment folder (for example `/opt/appbase`).


### 1. Routine: set it up on day one

- Copy `docker/secrets` off the server: `docker/secretsctl.sh backup /safe/appbase-secrets.enc`.
- Write `BACKUP_PASSPHRASE` and `ENCRYPTION_KEY` into your password manager.
- Set `BACKUP_MIRROR=1` + `BACKUP_MIRROR_DIR` and/or `OFFSITE_DEST`.
- Run `./manage.sh schedule-install` (root), then `backup-now`, `backup-verify`, `restore-test`, `dr-status`.
- Optionally `./manage.sh pitr-enable` and `./manage.sh replica-enable`.

Check: `dr-status` shows a recent backup, an off-site copy and a successful drill.


### 2. The whole server is gone (fire, dead disk, lost VM)

- New Ubuntu 24.04 server: install with the same release (the release package installs Docker too).
- Copy the exported backups (the `backups/auto` tree or a `backup-export` tar) to the new server.
- `export BACKUP_PASSPHRASE='…'` (from your safe).
- `./manage.sh restore-all backups/auto/daily/<date>` (or the folder of the set you want).
- Point DNS or the virtual IP at the new host; import the CA certificate if the address changed (`./manage.sh certs <new-ip>`).

Check: Users sign in again with their old passwords. Open every tab once. Recovery point = the set you restored (or the PITR time).


### 3. Someone deleted or corrupted data (a bad import, a wrong delete)

- Stop the damage: tell people to stop working; do not restart anything.
- With PITR on: `./manage.sh pitr-restore "2026-11-10 14:05:00"` (a moment before the mistake). It builds a NEW volume and keeps the old one.
- Without PITR: pick the newest set before the mistake (`./manage.sh backups`), `backup-verify` it, then `./manage.sh restore <pg dump>` (database only).
- Check the data; if the result is worse, `pitr-rollback` returns to the previous volume.

Check: Rows count and the affected items are back; Logs show who did what.


### 4. An update went wrong

- Code problem only (containers restarting, a tab broken): `./manage.sh rollback` (restores the previous release files and image tags).
- The new release changed the schema and the old code cannot use it: `./manage.sh rollback`, then `./manage.sh restore backups/pre-<version>_*.dump`.
- Your own pre-update copies (`docker/.env.bak`, the manual dump) are the last resort.

Check: `status` all healthy; `versions` shows the active release.


### 5. `BACKUP_PASSPHRASE` is lost

- Existing backups are unreadable by design: AES-256 with PBKDF2 has no back door. The live system still works.
- Do now: generate a new passphrase (`./bootstrap-secrets.sh` fills only missing values; to replace it, edit the secret through `secretsctl.sh` and `render`), recreate the backup container, and take a new full set at once.
- Look for the old passphrase in password managers, old notes, the person who installed the server.

Check: `backup-now` then `backup-verify` succeed with the new passphrase.


### 6. `ENCRYPTION_KEY` is lost (but the database is fine)

- Stored credentials (Remote Access and Infrastructure server passwords and keys) cannot be decrypted. Users, groups and workspace data are intact.
- Restore the key from the encrypted secrets archive (`secretsctl.sh restore`) or from a config archive in a backup set.
- If no copy exists: generate a new key, then have administrators re-enter the server passwords and keys. Never "fix" this by deleting rows.

Check: a connection test on a stored server succeeds again.


### 7. `docker/.env` or `docker/secrets` is lost or damaged

- Restore from `backups/state-*.tar.gz` (written at every update), from `docker/.env.bak`, from the secrets archive, or from the `config-*.tgz.enc` of a backup set (`restore-all` does it as part of full recovery).
- `./manage.sh secrets-check` must print `secrets-check OK`; `docker/secretsctl.sh render` re-creates the files the containers read.
- Do NOT start with new random secrets on a server that holds data: a new database password or key would not match the data.

Check: `secrets-check OK`, `status` healthy, sign-in works.


### 8. A PostgreSQL volume is corrupt or the disk is full

- Disk full: free space first (old images `./manage.sh prune`, old bundles, logs). Docker writes fail but deletes still work; the backup keeps the newest set of every kind even above BACKUP_MAX_TOTAL_GB.
- Corrupt volume: stop the backends, then `./manage.sh restore <newest good dump>`; with PITR use `pitr-restore` to a time before the damage.
- Never copy the files of a running database as a "backup".

Check: `status` healthy; `restore-test` passes; `dr-status` clean.


### 9. Redis lost or restarted with data loss

- Everyone is signed out (sessions live in Redis): users sign in again.
- The rest of the Redis content is rebuildable; `restore-all` brings back the newest `redis-*.rdb.gz.enc` if you want it anyway.
- If Redis is evicting keys, the memory cap is too low: raise REDIS_MAXMEMORY (default 4 GB) and size the host.

Check: `./manage.sh health` answers ok.


### 10. Grafana lost

- Grafana: provisioned dashboards return; hand-made ones come from `grafana-*.tgz.enc` through `restore-all`.

Check: Prometheus targets are up; dashboards load.


### 11. Seed a new server with the current data (migration, not disaster)

- Option 1: build the package with `--with-data` and install with `--seed` (only the database and ENCRYPTION_KEY travel; passwords and tokens are new).
- Option 2: `backup-export` on the old server, then `restore-all` on the new one (also carries secrets and certificates).
- Switch DNS when the new server is verified; keep the old one read-only until then.

Check: Compare user counts and open the Team workspace on both.


### 12. The backup container fails or is unhealthy

- "NO PASSPHRASE: refusing to leave an unencrypted backup": run `./bootstrap-secrets.sh`, then `docker/secretsctl.sh render`, then `docker compose up -d backup`.
- "gzip: Operation not permitted": the backup folder is on a volume that refuses chown/chmod (NTFS, exFAT, some NFS). The script now compresses with `gzip -c` into a new file; move the folder to a Linux file system if it still fails.
- The alert `ContainerHealRestartFailing appbase-backup` follows from this: the container stays unhealthy until one backup succeeds. Rebuild after an update: `docker compose build backup`.

Check: `docker ps` shows `appbase-backup` healthy; `backup-now` succeeds.


### 13. The TLS certificate is lost, expired or must be replaced

- Self-signed: `./manage.sh certs <ip-or-dns>` re-creates it with the right permissions; give the new `docker/certs/ca.crt` to browsers.
- Company certificate: `./manage.sh install-cert` (see the certificate chapter); nginx reloads without losing sessions.
- The certificate and key are in every `config-*.tgz.enc`, so `restore-all` restores them too.

Check: The browser shows the lock without a warning.


### 14. Rotating secrets (planned, or after a leak)

- Database password: `docker/rotate-db-password.sh` (backends restart, users sign in again).
- Other secrets: `docker/secretsctl.sh` (rotate / render), then restart what uses them. After EVERY rotation take a fresh backup, because every config archive holds the old values.
- A leaked ENCRYPTION_KEY needs re-encryption of stored credentials; plan it as a change, not a quick fix.

Check: `secrets-check OK`; new backup verified.


### 15. A container stays unhealthy or keeps crashing

- Docker restarts exited containers but never an unhealthy one; the dockerhealth exporter restarts one that stays unhealthy for HEAL_AFTER (90 s), at most HEAL_MAX (3) times per HEAL_WINDOW (1 h), then gives up and raises the critical alert `ContainerHealGaveUp` (a restart loop would hide the fault). `HEAL=0` switches it off.
- Look at `./manage.sh crashes` and `crash-show <n>` (exit code, OOM flag, last log lines). Out-of-memory kills point to Redis or backend memory sizing.
- Never delete volumes as a first troubleshooting step; `./manage.sh down` does not.

Check: `status` shows the container healthy; `crashes` stops growing.


### 16. The database disk or volume failed, and a hot standby runs

- `./manage.sh replica-status`: note how far behind it was (when the primary is dead, the last replayed commit is what you get).
- `./manage.sh replica-promote` and type PROMOTE. The application restarts on the standby's copy within about a minute.
- Fix or replace the disk, then `./manage.sh replica-enable` to build a new standby from the promoted database.
- Remove the old primary volume (docker/.replica-previous-volume) only once you are sure you do not need anything from it.

Check: `./manage.sh status` is healthy, users sign in, the newest changes are there; `dr-status` shows the new standby streaming.


## Rehearsals and what was and was not verified

| Verified by automated tests | NOT verified: rehearse before relying on it |
|---|---|
| `backup.sh` against a real PostgreSQL and Redis: every file encrypted, passphrase absent from the config archive, tamper and wrong passphrase detected, dump restores with identical row counts, the RDB loads into a fresh Redis, rotation keeps the newest sets (tests/test_backup_drill.py) | The Docker backup container and `restore-all` end to end on a live Docker host; `pitr-restore` and the PITR Docker packaging (the core was tested on PostgreSQL 16 with a real server, the shipped image is PostgreSQL 15) |
| Hot standby with real PostgreSQL 16: copy, stream, restart, password kept out of the config, a missing slot refused; the real `replica-enable`, `-status`, `-promote` (primary crashed, volume swap) and `-disable` with a stand-in Docker (tests/test_replica.sh, tests/test_replica_failover.sh) | The standby container on a live Docker host with the shipped PostgreSQL 15 image |
| WAL stream, seal and base backup with a real PostgreSQL; crash records; log archive; local-folder off-site push and WAL-gap detection with a stand-in Docker; self-heal decision logic and circuit breaker (Go unit tests); dockerproxy rules against a real haproxy | rsync/ssh off-site push to a real remote host; a real restart of an unhealthy container through the proxy; the guarded Redpanda switch with a real non-default build |

Rehearse once, on a spare machine: `backup-now`, `backup-verify`, `restore-test`, then a full `restore-all`. Repeat after every major release and put `dr-drill` on the weekly schedule. A backup you have never restored is a hope, not a backup.
