# Troubleshooting

Start with `./manage.sh status`, `./manage.sh health` and `./manage.sh logs <service>`. `./manage.sh diag` writes one diagnostics file you can send for support (it contains no secrets).

## Installation and server problems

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

## Problems users report

| Symptom | What to try |
|---|---|
| "Invalid credentials" at sign-in | Check caps lock and the user name. After several failures a captcha appears and the address can be locked for a while. Ask an administrator to run `./manage.sh login-check <user>` to see why. |
| "A required service is restarting" (HTTP 503) | Wait 5–10 seconds; the application recovers by itself. If it stays, tell an administrator. |
| A tab shows an error box | Hard-refresh (Ctrl+Shift+R). If it persists, send the administrator the tab name and what you clicked. |

## Remote Access and Infrastructure Center

| Symptom | Cause and fix |
|---|---|
| A server stops with "the server's host key changed" | The server's SSH key is not the one an administrator approved. If the change is expected (server rebuilt), approve the new fingerprint in Infrastructure; otherwise investigate before approving. |
| A connection test says "no SSH algorithm in common" | An old server. Mark it Legacy in its settings; weak algorithms are then offered to that server only. |
| Desktop button greyed out | Remote sessions are switched off (Infrastructure › Settings), or guacd is not answering: `./manage.sh logs guacd`. |
| A session closes with "Access removed" or "Ended by an administrator" | An administrator changed the grant, the networks, or the server; or the grant's end date passed. This is intended. |
| "… is outside the networks remote sessions may reach" (or "allowed for your account") | Every address the server name resolves to must be inside the global and the per-person network lists. |

## Backups

See the recovery scenarios in [BACKUP-RECOVERY.md](BACKUP-RECOVERY.md#scenarios-what-to-do-when-).
