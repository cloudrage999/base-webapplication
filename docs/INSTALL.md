# Installation, update and configuration


## How installation works: the big picture

App Base is installed from an offline package. There are two machines. The online machine holds the project folder, Docker and internet access; it builds one package. The server is an Ubuntu 24.04 machine that runs the application and may have no internet at all; it imports the package. The same import command performs a first install and every later update. It never deletes data volumes, never runs `docker compose down -v`, and never replaces the server's own passwords, encryption key or TLS certificate.

> **Note.** Honesty note: the scripts described here were read and exercised against a simulated Docker daemon by the project's own shell test suites (tests/test_deploy_flow.sh, test_export_flow.sh, test_transfer_flow.sh). They were not run against a real Docker daemon during the preparation of this document. Your first real installation is therefore the real test: keep the safety copies described below.


### Which path are you on?

| Your server | Path | Run on the online machine | Run on the server |
|---|---|---|---|
| Raw Ubuntu 24.04, no Docker, nothing installed | A: fresh install | `./make-transfer-package.sh` (Docker packages + all images + app files in one folder) | `./INSTALL.sh --dir /opt/appbase --host <ip>` |
| Ubuntu 24.04 that already has Docker and Compose, no previous App Base | A: fresh install | `./export-for-offline.sh --first-install` | `./import-on-offline.sh --dir /opt/appbase --host <ip>` |
| Server with a previous App Base, data in Docker volumes | B: update | `./export-for-offline.sh` (small bundle) | `./import-on-offline.sh` (it finds the old deployment itself) |
| Same, but a third-party image version changed (postgres, redis, nginx, grafana …) | B: update with images | `./export-for-offline.sh --full-images` | `./import-on-offline.sh` |
| No Docker at all and you do not want Docker | Native (no containers) | `./export-native.sh --ubuntu 24.04` | `sudo ./install-native.sh` |

If you are unsure whether the server counts as A or B, the importer decides for you: it treats the server as an update when it finds an existing `appbase_postgres-data` volume or a deployment folder, and prints `mode: update` or `mode: fresh` in its plan before it asks you to proceed.


### What each package contains

| Item | In the package | Notes |
|---|---|---|
| Application images (backend, backup, dockerhealth) | Always | Built from your code |
| Third-party images (postgres, redis, nginx, guacd, prometheus, grafana, exporters) | Only with `--first-install` or `--full-images` | Needed on a fresh server |
| Release files (compose, nginx.conf, monitoring configs, helper scripts, docs) | Always | Replaced on every update; the old copies are kept for rollback |
| Docker Engine + Compose packages for Ubuntu 24.04 | Only in the transfer folder (`make-transfer-package.sh`) | Installed offline by `INSTALL.sh` |
| Passwords, tokens, encryption key | Never by default | The server generates its own on first install |
| Database dump + ENCRYPTION_KEY | Only with `--with-data` | Seeds a brand-new server with your current users and settings |
| TLS key and backend/.env | Only with `--with-state` | The bundle is then mode 600; delete it after use |


## The single release package (Jenkins / GitLab output)

The CI pipeline produces ONE file, `appbase-release_<version>.tar.gz` (plus a `.sha256`). It is the only thing you carry to a server. On the server the same two commands are used in every situation; the script `install.sh` inside the package looks at the server, prints what it found and what it will do, and then does it.

```bash
sha256sum -c appbase-release_<version>.tar.gz.sha256
tar xzf appbase-release_<version>.tar.gz && cd appbase-release_<version>
./install.sh --plan                       # only prints the plan, changes nothing
sudo ./install.sh --dir /opt/appbase --host <ip-or-dns>
```

| What install.sh finds on the server | What it does |
|---|---|
| A: no Docker (raw Ubuntu 24.04) | Installs Docker Engine + Compose from the packages carried in the release, then performs a FIRST install (new secrets, certificate for `--host`, you create the first admin). |
| B: Docker and Compose present, no App Base | FIRST install: loads all images from the package, generates secrets, certificate, creates the admin interactively. |
| C: App Base already installed | UPDATE: verified backup first, database migrations, only changed containers are recreated. `.env`, secrets, certificate and all data volumes are kept; `down -v` is never used. |
| Same version again | Asks before redeploying. |
| Older version than the installed one | Refuses unless `--allow-downgrade`; use `./manage.sh rollback` instead (it restores the pre-update backup). |
| Interrupted run | Safe to run again; it re-detects the state and continues. |
| Target is not Ubuntu 24.04 and has no Docker | Cannot install Docker from the package. Install Docker yourself (or use the native route), then run the same command: it becomes scenario B or C. |


### Full or lite package

- FULL (default): all application and third-party images plus the Docker packages for Ubuntu 24.04. Works for A, B and C, and also when a third-party image version changed. Large (several GB).
- LITE (`--lite` / Jenkins parameter PACKAGE=lite): application images and release files only. Small. For updates of servers that already have Docker and the third-party images.

> **Note.** Not verified: the A and C branches of `install.sh` and `make-release.sh` itself were never run against a real Docker or Podman daemon in the development environment; scenario B was exercised with `--plan`, and the older importer/exporter scripts they call were exercised by the shell test suites against a simulated Docker daemon. Do the first real run on a test server.


## Backend slots, sizing and capacity

Each `appbase-backend-N` container is one "slot": one copy of the application with its own event loop. A user's long-lived connections (WebSockets, remote terminals and desktops) live inside one slot, so every request of that user must reach the same slot. At login the backend picks the least-loaded live slot and writes it into the session token (`<slot>.<user_id>.<random>`); nginx reads the slot from the token and routes without any lookup. Heartbeats in Redis (every 5 s, 15 s TTL) tell the placement which slots are alive. All slots share Redis and PostgreSQL. Adding users does not add containers; it spreads more users over the slots that exist.


### Who decides the number

- Install and update size it for the server: `min(max(cores - 2, 4), (RAM - 6.8 GB) / 1.5 GB)`, limited to 2..32. Two cores and about 6.8 GB stay for PostgreSQL, Redis, nginx, guacd and monitoring; one slot needs about one core and 1.5 GB. The 4 is the shipped count: a small server is never reduced below it by CPU alone (RAM still limits).
- Policy in `docker/.env`: `SLOTS=auto` (default), `SLOTS=8` (pin a number) or `SLOTS=keep` (do not touch the shipped files).
- An update always applies the policy again; without that an update would put back the shipped 4. The line "backend slots: A -> B" is printed in the update output.
- After adding cores or RAM to a running server: `./manage.sh slots sync --apply` (slots that go away are drained first). `./manage.sh slots status` shows the count, the recommendation and the policy.
- The Monitoring tab (Live) shows slots running against slots that fit the server and turns amber when there is room for more.
- The live autoscaler (`./manage.sh slots autoscale --apply`) still exists but is off by default: the count is set once per server and changed when the hardware changes.

| Server | Slots (auto) | Limited by |
|---|---|---|
| 2 cores, 8 GB | 2 | RAM (and the 2-slot minimum) |
| 4 cores, 16 GB | 4 | the shipped count |
| 8 cores, 32 GB | 6 | cores (cores - 2) |
| 16 cores, 16 GB | 6 | RAM |
| 16 cores, 64 GB | 14 | cores |


## Requirements


### Server

- Ubuntu 24.04 (the documented and tested target). Docker Engine and the Compose v2 plugin (the scripts call `docker compose`); the transfer folder can install both offline.
- Disk: at least twice the bundle size plus a few GB for data; the importer checks free space under `/var/lib/docker` before loading images.
- CPU and RAM: sized by `docker/resourcectl.sh` for the machine at install time. A rule of thumb used by the slot planner is `min(cores − 2, (RAM_MB − 6800) / 1536)` backends (2–32). Redis defaults to a 4 GB cap (`REDIS_MAXMEMORY`).
- Correct clock (NTP or chrony from an internal source): TLS validity, MFA codes and log timestamps depend on it.
- Kernel settings Redis wants are applied by `INSTALL.sh --tune` (needs sudo); `./preflight-check.sh` reports them.


### Network

| Direction | Detail |
|---|---|
| Inbound | Port 443 (and 80, which only redirects to 443) from your users. Nothing else is published: PostgreSQL, Redis, guacd and the exporters are reachable only on the internal Docker network. |
| Outbound | Only what your products use: for example the servers reached through Remote Access and the Infrastructure Center (SSH 22, RDP 3389, VNC 5900 by default). The platform itself needs no outbound access. |
| Browsers | A current Chrome, Edge or Firefox. Import `docker/certs/ca.crt` into the browsers to remove the certificate warning, or install the company certificate (chapter on certificates). |

> **Note.** Not verified: minimum CPU/RAM/disk figures were never benchmarked on production hardware; size them from your own load test. Exact minimum Docker/Compose versions are not pinned by the repository.


## Scenario A: fresh install on Ubuntu 24.04


### On the online machine

Run from the project root (the folder that contains `docker/`, `backend/` and `frontend-src/`). The machine needs Docker with its daemon running, internet access, `python3`, and `npm` if the frontend must be rebuilt (the export rebuilds a stale frontend automatically).

```bash
chmod +x *.sh docker/*.sh
./make-transfer-package.sh                 # server has NO Docker: carries Docker + Compose, all images, app files
./make-transfer-package.sh --with-data      # same, plus this machine's database and its ENCRYPTION_KEY
./make-transfer-package.sh --prereqs-source ubuntu   # if download.docker.com is blocked: Ubuntu's own docker.io packages
./make-transfer-package.sh --skip-prereqs   # the server already has Docker and Compose
```

The result is one folder, `appbase-transfer_<version>/`, holding the Docker packages, `offline-bundle_<version>.tar.gz`, `INSTALL.sh`, `preflight-check.sh`, a `README.txt` and `SHA256SUMS`. The Docker packages are downloaded inside an `ubuntu:24.04` container, so they match the server even if your build machine runs another Ubuntu version. The default build targets amd64.

Copy the whole folder to the server (USB disk or `scp -r`). Do not copy only part of it: `INSTALL.sh` checks every file against `SHA256SUMS`.


### On the server

Step 1 (optional, read-only): the preflight check reports the OS, Docker, tools, free disk, ports, clock and kernel settings and marks problems as FAIL or WARN.

```bash
cd appbase-transfer_<version>
./preflight-check.sh
```

Step 2: install. Run it as your normal admin user; it calls sudo where needed.

```bash
./INSTALL.sh --dir /opt/appbase --host <server-ip-or-dns> --tune
```

| Option | Meaning |
|---|---|
| `--dir /opt/appbase` | Where the application lives. Default `$HOME/appbase`. |
| `--host` | The address written into the TLS certificate. Use what your users type in the browser. |
| `--tune` | Applies the kernel settings Redis wants (needs sudo). |
| `--seed` | Loads the database from a `--with-data` package. Allowed only on a server that has never run the application. |
| `--yes` | Skip the questions. |

In order, `INSTALL.sh`: checks the checksums; installs Docker and Compose from the carried packages if they are missing; applies kernel settings; runs the preflight; unpacks the bundle; and runs `import-on-offline.sh`. The importer then loads all images, lays down the release files, creates `docker/.env` with new random passwords and a new encryption key, renders `docker/secrets/`, generates the certificate, sizes the containers for this machine, starts PostgreSQL and Redis, applies the database migrations, starts everything, waits until all containers are healthy and offers to create the admin login. If it stops, fix the cause and run the same command again: it is safe to repeat.

If Docker was installed in this run and your user is not yet in the `docker` group, the script continues inside the group. If it cannot, log out and in again (or run `newgrp docker`) and re-run `./INSTALL.sh`.


### Do these straight after the install

```bash
/opt/appbase/docker/secretsctl.sh backup /safe/place/appbase-secrets.enc   # keep this file OFF the server
/opt/appbase/manage.sh secrets-check      # must print: secrets-check OK
/opt/appbase/manage.sh status
/opt/appbase/manage.sh health             # or: curl -k https://127.0.0.1/health
```

- The admin login. The current importer asks "Create the 'admin' account now?" and you type its password at the terminal; there is no default password. With `--yes` (unattended) no admin is created: run `/opt/appbase/manage.sh reset-admin` and type the password. An older guide mentioned `admin / admin123`: that no longer applies, and `admin123` is on the blocked common-password list.
- Open `https://<server>/` and log in as `admin`. The password policy (10–24 characters, upper, lower, digit and symbol) applies from the first login.
- Import `docker/certs/ca.crt` into the browsers of your users (or install the company certificate) so that no certificate warning appears.
- Copy the secrets archive off the server, and write down `BACKUP_PASSPHRASE` and `ENCRYPTION_KEY` somewhere other than this server (see the Backup and DR guide).

> **Note.** Multi-factor sign-in: after the install, decide whether to require it (Administration › Users › "Multi-factor sign-in required for", or `MFA_REQUIRED` in Configuration › System). Set it up for your own admin account first. The database columns are part of the baseline schema (`backend/schema.sql`).


### Seeding a new server with your current data

Build with `--with-data` and install with `--seed`. Only the database dump and the `ENCRYPTION_KEY` travel; passwords and tokens are still generated fresh. Users log in with their existing passwords and stored credentials (for example Remote Access server passwords) work immediately. The package then holds secrets: it is written with mode 600, so treat it like a password file and delete it after the install.


### Docker already present: the shorter route

```bash
# online machine
./export-for-offline.sh --first-install        # app images + third-party images + release files
# server
sha256sum -c offline-bundle_<version>.tar.gz.sha256
tar xzf offline-bundle_<version>.tar.gz && cd offline-bundle_<version>
./import-on-offline.sh --dir /opt/appbase --host <ip>
```


### No Docker at all: the native route

`./export-native.sh --ubuntu 24.04` builds one tarball with PostgreSQL, Redis, nginx, a Python environment holding every wheel and systemd units. On the server run `sudo ./install-native.sh`. It is the less exercised route; the Docker route is the primary, supported path.


## Scenario B: updating a server that already runs an older build

The server has Docker and a database in Docker volumes from earlier builds. You want the new code without losing users, team data, certificates or passwords. The update never runs `down -v`, never removes volumes and never overwrites the server's `docker/.env`, `docker/secrets/` or certificate.


### Before you touch anything (server)

```bash
docker ps --format '{{.Names}}\t{{.Status}}' | grep appbase          # is it running?
docker volume ls | grep -E 'postgres-data|redis-data'                  # expect appbase_postgres-data
docker inspect appbase-nginx --format '{{ index .Config.Labels "com.docker.compose.project.working_dir" }}'
df -h /var/lib/docker                                                  # free space for the new images
```

| What you see | What it means |
|---|---|
| The working directory ends in `/docker` | The importer finds it by itself and updates that deployment; its parent folder becomes the deployment directory. |
| The working directory has another name | The importer will not use it automatically and warns. Re-run with `--dir <parent folder>` only after you are sure it is the same stack. |
| The volume `appbase_postgres-data` exists but you plan a different `--dir` | Both folders would share the same volumes. The importer warns and asks. Almost always you want the existing folder. |
| No `appbase_postgres-data` volume and no deployment folder | The importer treats the server as fresh. If you expected an update, stop and find your data first. |

Take your own safety copy before the first update, even though the importer makes a verified dump too, and copy both files off the server:

```bash
cp -a <deployment>/docker/.env <deployment>/docker/.env.bak     # passwords, tokens, ENCRYPTION_KEY: irreplaceable
docker exec appbase-postgres pg_dump -U postgres -d app_db -Fc > ~/app_db_before_update.dump
```


### On the online machine

```bash
./export-for-offline.sh                    # normal update: the application images + release files (small)
./export-for-offline.sh --full-images      # when postgres, redis, nginx, guacd, grafana … versions changed
./export-for-offline.sh --version 2026.12-1    # optional: your own release name instead of date-time
```

The result is `offline-bundle_<version>.tar.gz` and a `.sha256` file. Do not use `--with-data` for an update: `--seed` is refused on a server that already holds data.


### On the server

```bash
sha256sum -c offline-bundle_<version>.tar.gz.sha256
tar xzf offline-bundle_<version>.tar.gz
cd offline-bundle_<version>
./import-on-offline.sh
```

No options are needed: the deployment is found from the running containers. The importer first prints a Plan (mode, folder, old version to new version, what the bundle holds). Check that it says `mode: update` and the folder you expect, then answer yes. Add `--yes` for an unattended run.

| Step | What happens | If it fails |
|---|---|---|
| 1 | Verifies bundle checksums, finds the deployment, checks free disk space, takes a lock | Nothing is changed |
| 2 | Loads the images; remembers the image the running app uses so it can be restored | Existing images stay; the old app image gets a rollback tag |
| 3 | Checks that every image the release needs exists on the server | Stops. Export again with `--full-images` |
| 4 | Replaces release files (compose, nginx.conf, monitoring, scripts); old copies go to `releases/<old-version>/files` | Re-run is safe |
| 5 | Creates server files only where missing (`docker/.env`, secrets, certificate); starts PostgreSQL and Redis | Existing secrets are never overwritten |
| 6 | Takes a verified database backup (`backups/pre-<version>_*.dump`) | Stops before migrations |
| 7 | Applies pending database migrations with the new image (forward only, each in a transaction) | Stops; running services are untouched |
| 8 | Points `APP_VERSION` at the new release, recreates only what changed, waits until the application's containers are healthy (240 s, `APP_HEALTH_TIMEOUT`; services still starting then get 180 s more, `APP_HEALTH_GRACE`), printing what it still waits for. The desktop gateway guacd is optional (`APP_OPTIONAL_SERVICES`): if it is not up yet the update still succeeds, with a warning | Offers a rollback only when a service failed |
| 9 | Prunes old application images (keeps 3 versions; volumes are never pruned) | Harmless |

> **Note.** Plan the update for a quiet moment. The backends restart together: open WebSockets, remote terminals and desktops are cut and users reconnect.


### Situations that need a decision

| Situation | What to do |
|---|---|
| The importer asks about a changed postgres or redis image tag | Say no unless you intend it. A postgres major-version change can make the existing volume unreadable. Use `--allow-image-change` only after checking. |
| `docker/.env` is missing but the server has data (or `docker/.env` has no `POSTGRES_PASSWORD`) | The importer refuses to continue. Restore your `.env` from `backups/state-*.tar.gz` or your secrets backup. A new key would make every stored credential unreadable. |
| Version already deployed | The importer asks before redeploying the same version. |
| New CPU/RAM sizing wanted | Updates keep the server's sizing. Use `docker/resourcectl.sh plan` then `apply`, or `--apply-resources`. |


## After either path: check it, roll back, fix problems


### Check that it worked

```bash
./manage.sh status          # every container Up and healthy; the backends must not say Restarting
./manage.sh health          # prints the health answer from https://127.0.0.1/health
./manage.sh secrets-check   # secrets present, no default passwords, no data store publishing a host port
./manage.sh versions        # the release you just installed and the previous ones kept for rollback
./manage.sh backup-now && ./manage.sh restore-test   # a fresh backup that restores into a scratch database
```

Then log in in a browser, open every tab once (especially Team and Monitoring) and check the connection indicator in the top bar.


### Going back

| Need | Command | Notes |
|---|---|---|
| Previous release (code and files) | `./manage.sh rollback` or `./manage.sh rollback <version>` | Restores the old release files and image tags. It does not undo database changes. |
| Database as it was before the update | `./manage.sh restore backups/pre-<version>_*.dump` | Needed only if the new release changed the schema. Stops the backends and asks you to type RESTORE. |
| Your own copies | `docker/.env.bak` and the manual dump | Keep them until the new release has run for a day. |

Migrations only move forward, so after a rollback the old code must work with the migrated schema. If it does not, restore the pre-update dump as well.


### Common problems

| Symptom | Cause and fix |
|---|---|
| Backends show `Restarting`; `docker logs appbase-backend-1` ends in a SyntaxError or ImportError | The code does not start on the image's Python 3.11. Fix the code, rebuild the bundle and update again. |
| A tab shows "hit an error" with a minified React error | A front-end bug in the built files. Fix the source, rebuild (the export rebuilds a stale frontend), update, then hard-refresh the browser (Ctrl+Shift+R). |
| "images this release needs are not on the server" | You sent an update bundle to a server that lacks the third-party images. Export with `--full-images` and import that first. |
| "not enough free space" | Free space under `/var/lib/docker` (`docker image prune`, old bundles). `--skip-space-check` only if you are sure. |
| "docker compose not found" | Compose v2 is missing. Install the carried packages (`install-prereqs.sh`) or run `INSTALL.sh`. |
| Your user cannot use Docker after the install | Log out and in, or run `newgrp docker`, then re-run the command. |
| nginx restarts with "permission denied" on `server.key` | Run `./manage.sh certs <ip>` to rebuild the certificate with the right permissions. |
| Backends exit: "DATABASE_URL has no real password" | `POSTGRES_PASSWORD` is missing from `docker/.env`. Restore it from your secrets backup (`docker/secretsctl.sh restore`); `docker/bootstrap-secrets.sh` creates one only on a brand-new server. |
| Backends exit: "Refusing to start with an insecure configuration" | `ENCRYPTION_KEY` missing. Run `./manage.sh secrets-check`, then `docker/secretsctl.sh render`. |
| Build fails with `CERTIFICATE_VERIFY_FAILED` (online machine behind a TLS-inspecting proxy) | Put `PIP_EXTRA_ARGS="--trusted-host pypi.org --trusted-host files.pythonhosted.org"` in `docker/.env` on the build machine, or run `docker/net-doctor.sh`. Better: place the proxy CA in `docker/ca/`. |
| Infrastructure says "SSH support is not installed on this backend" | The image was built from an older requirements file. Rebuild the bundle (it installs `asyncssh` from `backend/requirements.lock`) and update; "This server" works without it. |
| Locked out of the admin login | `./manage.sh reset-admin` (type RESET); it touches only the admin account. `./manage.sh login-check <user>` explains why a login fails. |


### Infrastructure secrets (status only, by design)

- Configuration › Infrastructure secrets shows, for each secret (database password, Redis password, `ENCRYPTION_KEY`, backup passphrase, Grafana admin password), who uses it, where the backend reads it from, its length, a short fingerprint and a status: ok, WEAK (shorter than 16 characters, a known default or a common password) or "n/a here" when the backend cannot see it.
- They cannot be edited in the web page on purpose: the application needs them before it can reach its own database, and a page that could rewrite its own database and Redis passwords would also need control over the other containers. They are changed on the server.
- Changing them: `docker/secretsctl.sh list` (length and fingerprint), `docker/secretsctl.sh check` (missing, default, weak or unreadable), `docker/secretsctl.sh rotate redis_password|grafana_admin_password` (writes a new value to `docker/.env`, renders `docker/secrets/` and recreates only the containers that use it), `docker/rotate-db-password.sh` for the database password. `ENCRYPTION_KEY` is never rotated by these scripts: changing it would make stored credentials unreadable.

## Installation problems, certificates and optional services


### If the installation fails

- Both installers stop at the first error and print the phase that failed. Before the switch to the new version nothing running was changed and your data is untouched: fix the cause and run the same command again (it is safe to re-run). After the switch, it points to `./manage.sh rollback` and to the pre-update backup.
- Before anything is installed the package checksums are verified (SHA256SUMS) and `preflight-check.sh` reports disk space, memory, ports and kernel settings (`sudo ./preflight-check.sh --fix` applies the two kernel settings).
- Logs of an installation: `<install dir>/releases/import.log` (everything the importer did) and `releases/history.log` (one line per release). At run time: `./manage.sh logs <service>`; for the no-Docker install `journalctl -u "appbase-*"`. User and audit events are in the Logs tab.


### Raw server install (nothing installed yet)

- Docker route: `./export-for-offline.sh --first-install` on the online machine builds one transfer folder that also carries Docker Engine and the Compose plugin for Ubuntu 24.04. On the server run `./INSTALL.sh --host <ip-or-name>`: it verifies the package, installs Docker offline if it is missing, runs the preflight check and then the importer.
- No-Docker route: `./export-native.sh --ubuntu 24.04` builds one tarball (PostgreSQL, Redis, nginx, a Python environment with every wheel and systemd units); on the server `sudo ./install-native.sh --host <ip>` installs it. Use `--backends N` for more backend processes.
- Prerequisites only: `./export-prereqs.sh` / `sudo ./install-prereqs.sh` install Docker Engine and Compose alone.


### Using the company certificate

- Ask the security team for a PEM certificate (server certificate, optionally followed by the intermediates) and its private key without a passphrase. A .pfx file is converted with `openssl pkcs12 -in x.pfx -nodes -out all.pem`. The certificate must list the address people use (DNS name or IP) in its Subject Alternative Names.
- Run `./manage.sh install-cert fullchain.pem private.key [intermediates.pem]`. It checks that the key matches the certificate, that it has not expired and shows the names it covers; it keeps the old files in `docker/certs/backup-<time>/`, tests the nginx configuration, restarts nginx and puts the old files back automatically if nginx refuses the new ones.
- Clients must trust the company CA (normally already true on company machines). Afterwards `./manage.sh hsts on` can be switched on. `./manage.sh certs <ip>` still creates the self-generated certificate again.


### Optional services: centralised logs (Loki)

Add `logs` to COMPOSE_PROFILES in docker/.env (for example `COMPOSE_PROFILES=monitoring,logs`) and run `./manage.sh up`: Loki keeps 14 days of the logs of every container, Promtail collects them through the read-only Docker proxy, and Grafana gets a Loki data source and the "logs" dashboard (search, level filter, per-service rate). Nothing else changes when the profile is off.


### Remote Access gateway (guacd)

Windows (RDP) and VNC desktops go through guacd (image guacamole/guacd:1.6.0), started with the rest of the stack on the internal network; its port 4822 is not published. Terminals and files (SSH/SFTP) do not need it. Include the image in the offline bundle (`./export-for-offline.sh --full-images`, or check `images.required`). The server must reach the target machines: SSH (22), RDP (3389) or VNC (5900) as configured per server. Uploads through the browser are limited to 2 GB per file by nginx and the backend. The Remote Access tab says when guacd is not answering; `./manage.sh logs guacd` shows why.


### Optional services: PostgreSQL hot standby

`./manage.sh replica-enable` starts a read-only copy of the database (compose profile `replica`, same postgres image, nothing new to ship) that follows every commit within seconds; it stays on across updates and reboots. Details and failover are in the Backup and Disaster Recovery guide.


## Checklist

| When | Do |
|---|---|
| Before | Code fixes applied. Online machine builds without errors. Bundle and `.sha256` copied, checksum matches. Server has 443 open, outbound to the machines your products reach, correct clock, free disk. |
| Fresh install | `INSTALL.sh --dir /opt/appbase --host <ip>`; secrets archive copied off the server; `secrets-check` OK; admin created with a strong password; CA imported in browsers. |
| Update | `.env` and database copied before; `mode: update` in the plan; a quiet moment chosen; `status`, `health` and every tab checked afterwards. |
| Within a week | `backup-now` and `restore-test`; copy `backups/auto` to another disk or share; set `BACKUP_MIRROR=1` with `BACKUP_MIRROR_DIR`; keep `BACKUP_PASSPHRASE` and `ENCRYPTION_KEY` somewhere other than this server. |

> **Note.** `restore-test` only proves that the users table has rows after a restore into a scratch database. For a stronger check, rehearse a full `restore-all` on a spare machine (see the Backup and DR guide).


## Configuration layers and selected variables

Configuration is layered; each layer has one owner.

| Layer | Holds | Where | Changed by |
|---|---|---|---|
| 1 Release | image version, compose profiles, slot policy | docker/.env | operator on the host |
| 2 Infrastructure secrets | Postgres/Redis passwords, ENCRYPTION_KEY, tokens, Grafana admin, backup passphrase | docker/.env (mode 600) → docker/secrets/* (Docker secrets) | secretsctl.sh, rotate-db-password.sh |
| 3 Sizing | memory/CPU limits per container | managed block in docker/.env | resourcectl.sh apply |
| 4 Build / network | proxy CA, package mirror | docker/ca/*.crt, PIP_INDEX_URL | operator, build host only |
| 5 Application settings | captcha, MFA policy, session rules, polling, retention | PostgreSQL table app_config (secrets Fernet-encrypted) | web UI → Configuration → System |
| 6 Stored credentials | Remote Access and Infrastructure server logins | PostgreSQL, Fernet-encrypted | administrators, in the web UI |


### Selected environment variables

| Variable | Purpose | Default | Security note |
|---|---|---|---|
| APP_VERSION | which application image tag runs | latest | set to a real tag in production so rollback works |
| REDIS_MAXMEMORY | memory cap of Redis (sessions, tickets, counters) | 4gb | policy noeviction: when full, writes fail loudly instead of losing data |
| SLOTS | number of backend slots | auto | `auto`, a number, or `keep` |
| COMPOSE_PROFILES | optional services | (none) | `monitoring`, `logs`, `replica` |


## manage.sh command reference

| Command | Purpose |
|---|---|
| `status \| up \| down \| restart [svc]` | Containers and health. `down` never removes volumes. |
| `logs [svc] [-f]` | Recent logs. |
| `health \| placement \| drain N \| undrain N \| slots [...]` | Pipeline health, which backend slot each user is on, rolling restarts, backend count. |
| `backup \| backup-now \| backups \| backup-verify \| backup-export \| backup-bundle \| restore \| restore-all \| restore-test` | Backups and recovery (see the Backup and DR guide). |
| `dr-status \| dr-drill \| offsite-push \| offsite-status \| pitr-* \| replica-* \| schedule-install` | Disaster-recovery tooling, point-in-time recovery, the hot standby (enable, status, promote, disable), cron entries. |
| `crash-sweep \| crashes \| crash-show \| logs-archive \| diag` | Crash/OOM records that survive container re-creation, log archive, one diagnostics file for support. |
| `rollback [version] \| versions \| prune [--keep N]` | Release management; prune removes old images, never volumes. |
| `reset-admin \| login-check <user> \| secrets-check` | Accounts and secrets. |
| `psql \| migrate [--status] \| certs <ip> \| install-cert \| hsts [on\|off]` | Database shell, migrations, TLS certificate and HSTS. |
