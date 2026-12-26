# Security model


## Purpose, scope and how to use this guide

This guide describes what App Base does to protect itself and its data, so that a security team can assess it. Every control is tied to the place where it lives (file, setting or command) so it can be checked. Each section separates what the code does from what was tested and from what could not be verified in the development environment. It is a description of the application, not a certification.


### What the application is

A multi-user web platform that products are built on (Remote Gate, Scenario Lab and Database Comparison Studio are built from it). It is meant for an internal network. It stores user accounts, groups, team workspace content, configuration (including credentials of servers reached through Remote Access and the Infrastructure Center) and an audit log. It does not process payments or personal data beyond usernames, and it does not need internet access at run time.


### Assets and trust boundaries

| Asset | Where it lives | Protection |
|---|---|---|
| User accounts and password hashes | PostgreSQL | bcrypt hashes, no plaintext; password history of 5 |
| Server and service credentials entered in the UI | PostgreSQL | Fernet-encrypted with `ENCRYPTION_KEY`; masked when read back to the browser |
| Sessions, one-time tickets, lockout counters | Redis | Random opaque tokens, TTLs, bound to IP |
| Infrastructure secrets (DB, Redis, Grafana passwords, encryption key) | `docker/secrets/`, `.env` on the server | Generated on the server at install, never shipped by default, file mode restricted, `./manage.sh secrets-check` fails if a shipped default is still in use |
| Backups | `backups/` and any off-server copy | AES-256 encrypted, checksummed and signed; passphrase kept off the server |
| Browser to server | network | TLS 1.2/1.3 only, via nginx on 443 |


## Authentication and sessions

| Control | Behaviour | Where / setting |
|---|---|---|
| No default account | The installer asks you to create the first admin; there is no default password. Break-glass reset: `./manage.sh reset-admin` (works on the admin account only, types RESET, hidden prompt, audit entry `admin_password_reset_cli`). |
| Password policy | At least 10 and at most 24 characters; lowercase, uppercase, digit and symbol required; must not contain the username; common-password list rejected; last 5 passwords cannot be reused. One function serves signup, admin create/reset and self-service change. |
| Username rule | 3 to 16 characters, lowercase English letters and digits only. |
| Brute-force defence | Captcha after the first wrong password; 3 failures in 15 minutes lock the account/IP pair for an escalating time (10 s, 30 s, 90 s … up to 15 min); a second counter per IP (10 failures, 60 s) stops username spraying; nginx limits the auth routes to 120 requests/min per IP. |
| Session token | Opaque 256-bit random bearer token stored in Redis (`session:<token>`), 24 h sliding expiry, not a JWT: it can be revoked instantly. The browser keeps it in page memory/storage of the app origin. |
| IP binding | A session is tied to the IP it was created from; use from another IP is rejected (`SESSION_BIND_IP=0` switches it off, default on). |
| Several systems at once | Since this release a user (admins included) may be signed in from many systems. `SESSION_SINGLE=0` is the default; `SESSION_SINGLE=1` restores "a new sign-in ends the older ones". Every sign-in while another session is alive writes the audit event `login_other_system` with the new IP and the IPs already active, and the user sees it in their own Logs. |
| Role change takes effect at once | When an admin changes a user's role (promote or demote) the role inside every live session of that user is rewritten (keeping its TTL), the browser gets a `role_changed` WebSocket message and re-reads its permissions, and the audit event `user_role_changed` is written. A demoted admin loses admin API access on the next request (tested: 200 to 403). |
| Remember this device | Optional, only after a real password login: 256-bit token, only its SHA-256 is stored, rotates on every use, dies on password change/reset or user disable, at most 8 devices, 30 days. |
| WebSocket tickets | The browser asks for a one-time ticket (30 s, redeemed once with GETDEL) instead of putting the session token in the URL; a ticket found in a log is already dead and cannot call HTTP endpoints. `WS_REQUIRE_TICKET=1` also refuses the old `?token=` form. |

> **Note.** Not provided: single sign-on/LDAP and password expiry. Multi-factor sign-in is described in its own section below.


### Multi-factor sign-in (TOTP)

| Control | Behaviour | Where / setting |
|---|---|---|
| Second factor | RFC 6238 time-based codes (SHA-1, 6 digits, 30 s, one step of clock drift either way). Verified against the RFC test vectors. | `backend/app/mfa.py` |
| Two-step sign-in | A right password returns only a single-use token valid 5 minutes and bound to the IP; no session exists until the code is checked. Five wrong codes end the attempt and count toward the normal login lockout. | `/api/auth/login`, `/api/auth/mfa/verify` |
| Replay | A code is accepted once (Redis SET NX for the life of the code). | mfa.not_replayed |
| Secret storage | Fernet-encrypted with `ENCRYPTION_KEY`; the pending secret of a set-up lives 10 minutes in Redis; the QR code is drawn by the server (no third-party service sees the secret). | `users.mfa_secret`, `backend/app/qr.py` |
| Recovery codes | 10 single-use codes, stored as SHA-256 hashes, shown once; regenerating needs a valid code. | `users.mfa_recovery` |
| Policy | Administration › Users: required for nobody, administrators or everyone (`MFA_REQUIRED` = off \| admins \| all). A covered account without an app can only enrol: every other endpoint and the WebSocket answer 403 `mfa_enrollment_required`, also after a forced password change or a remembered-device sign-in. | `auth.get_current_user` |
| Reset | An administrator can remove a user's app (lost phone): the user's sessions and remembered devices end. Turning it on also ends remembered devices, so none skips the new factor. | `/api/admin/users/{id}/mfa/reset` |
| Audit | `login_mfa_challenge`, `mfa_enabled`, `mfa_disabled`, `mfa_recovery_regenerated`, `mfa_reset_by_admin`, `mfa_policy_changed`; a sign-in with a recovery code is a warning. | Logs tab |

> **Note.** Tested: unit tests (RFC vectors, recovery codes, QR decoding), the full HTTP flow against PostgreSQL and Redis (`backend/tests/test_mfa.py`) and 26 browser checks (`testkit/mfa_ui_check.py`). Not provided: SSO / LDAP, WebAuthn keys.

- Captcha: a picture of 5 characters drawn as distorted strokes and sent as a PNG made on the server (pixels only: no text and no shapes in the file for a script to parse; an off-the-shelf OCR engine read 1 code in 150 in our test), one-shot, bound to the requesting IP and stored only as a hash; at most 30 pictures per IP per minute. hCaptcha is used instead when both its keys are configured, and the login falls back to the picture captcha by itself while hCaptcha is unreachable.
- Failed logins answer the same "Invalid username or password" whatever was wrong; a lock answers 429 with Retry-After, and the sign-in page counts the seconds down. Password changes are limited to 5 wrong current passwords per minute, and each failure is audited.


## Authorisation

- Two roles: `user` and `admin`. The Monitoring, Admin Panel and system Configuration endpoints require admin; this is checked on the server in the route dependencies, the UI merely hides the tabs.
- A user only sees and controls their own sessions, files and workspace items; sharing in the Team workspace is explicit (groups, library publishing) and recorded.
- Users are placed on a backend slot; a slot can only act on sessions it owns.
- Admin actions on accounts (create, edit, role change, reset password, deactivate, delete) each write an audit event.
- Tab access (Admin Panel) decides which main tabs a person is offered; it is a visibility setting, not a permission: what a person may do stays governed by the role and per-feature rights (Remote Access grants, project roles). Changes are audited (user_tabs_changed); administrators cannot be restricted.


## Network, TLS and web protections

| Control | Detail (docker/nginx.conf) |
|---|---|
| TLS | Only TLS 1.2 and 1.3, ECDHE AEAD ciphers, session tickets off, `server_tokens` off. Self-signed certificate generated at install (`./manage.sh certs <ip-or-name>` regenerates it); replace with your own CA-issued certificate if you have one. |
| Headers | `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Permissions-Policy` (camera, microphone, geolocation, payment, USB off), COOP/CORP same-origin, and a Content-Security-Policy: `default-src 'self'`, no inline script except one hashed bootstrap, `object-src 'none'`, `frame-ancestors 'none'`. |
| HSTS | OFF by default (a self-signed certificate plus HSTS locks browsers out). Turn on with `./manage.sh hsts on` after the CA certificate is trusted on every client. |
| Methods and limits | Method allow-list (GET, HEAD, POST, PUT, PATCH, DELETE, OPTIONS); default request body 1 MB, raised only on the upload routes (3 MB, 4 MB, 256 MB, 1 GB) per route; per-IP rate limits on the auth routes. |
| CORS | In production no `Access-Control-Allow-Origin` header is sent at all (same-origin SPA). The permissive form exists only in development mode. |
| Exposed ports | Only 80 (redirect) and 443. Redis, PostgreSQL, guacd, the backends and monitoring are on the internal Docker network; Grafana is reachable only through nginx, for administrators. |
| Docker socket | Containers that need container status get a read-only docker-socket-proxy, not the raw socket. |


## Data protection and secrets

- At rest: passwords are bcrypt hashes; stored credentials are Fernet-encrypted with `ENCRYPTION_KEY`; backups are AES-256 encrypted (PBKDF2, 600,000 iterations) with a signed manifest. The database volume and Redis data are not encrypted by the application; use disk encryption on the host if the policy requires it.
- In transit: TLS to nginx. Traffic inside the Docker network (nginx to backends, backends to Redis/PostgreSQL) is not TLS-wrapped; it never leaves the host.
- Secrets handling: generated on the server (`bootstrap-secrets.sh`), kept as Docker secrets and `.env` with restricted mode, never in the release package unless `--with-state` was chosen explicitly (the bundle is then mode 600); `./manage.sh secrets-check` audits them; `docker/secretsctl.sh` backs up, restores and re-renders them.
- Losing `ENCRYPTION_KEY` makes every stored credential unrecoverable; losing `BACKUP_PASSPHRASE` makes backups unreadable. Keep both off the server (see the Backup guide).


## Audit logging and monitoring

Security-relevant events are written to the `audit_log` table in PostgreSQL with user, event type, detail, source IP, severity and time. Admins see all events of all users, including other admins; an ordinary user sees only their own events of a fixed list (for example successful sign-ins, sign-ins from another system, password changes) and never sees failed-login or lockout events, so a stolen token cannot be used to probe the lockout timing. Entries older than 90 days are removed by a cleanup job; export them elsewhere if your policy needs a longer history.

Besides these named events, every change request (POST, PUT, PATCH or DELETE under /api) by a signed-in person is recorded as `api_change` with the method, path, result code and duration, unless the endpoint already wrote its own, more detailed event. Refused requests are recorded too (severity warning). Left out (`SKIP` in `backend/app/edge.py`): ticket requests, token refresh, chat read markers and file-link requests; the sessions they open are audited themselves.

| Event | Written when | Visible to |
|---|---|---|
| `login_success` | Successful sign-in (with IP) | the user, admins |
| `login_other_system` | Sign-in while another session of the same user is alive | the user, admins |
| `login_failed`, `login_locked_out` | Wrong password, lockout | admins only |
| `password_changed`, `password_reset_by_admin`, `admin_password_reset_cli` | Password changes and resets | user (own change), admins |
| `user_created`, `user_updated`, `user_role_changed`, `user_deactivated`, `user_deleted` | Account administration | admins only |
| `config_changed` | System configuration | admins |
| `logout`, `remote_session_*` | Sign-out, Remote Access session open and close | the user, admins |

Every event also carries the request's **correlation id** (the `X-Request-ID` the browser or a proxy sent, or a new one; returned in every response), and optionally a category, target, outcome and session id, so related events can be found together.

**Durable writes.** An event is written to PostgreSQL, retried twice, and when the database still does not answer it is appended and fsync'ed to a spool file (`AUDIT_SPOOL_DIR`, the `audit-spool` volume shared by all backend slots) and moved into the database as soon as it answers again. Only when neither works is the event counted as lost (logged with its full content). Monitoring › Live shows the audit trail state, and `GET /api/admin/audit/health` gives the counts; Prometheus has `appbase_audit_spool_pending` and `appbase_audit_events`.

**Tamper evidence.** Every row carries a SHA-256 hash over its fields and the previous row's hash, written under a PostgreSQL advisory lock so that all slots extend one chain. `GET /api/admin/audit/verify` recomputes it and names the first edited, inserted or deleted row. This is tamper-*evident*, not tamper-proof: someone with write access to the database can rebuild the whole chain. Keep the `head` hash the verification returns somewhere outside the server (an off-server log, the release notes of a change) to be able to prove later that the history up to it was not changed. The user id is not part of the hash, because deleting a user sets it to NULL; the user name is. Rows written before this release have no hash and are reported as unchained.

Monitoring (optional profile): Prometheus, Alertmanager and Grafana with provisioned dashboards and alerts; crash, OOM and restart records under `logs/crash/`; `./manage.sh dr-status` summarises backup health.


## Input handling and application hardening

- Request bodies are validated with pydantic models; usernames and passwords have explicit minimum and maximum lengths (bcrypt silently ignores bytes beyond 72, so the cap is 24).
- SQL goes through SQLAlchemy with bound parameters; the static scan found only SQL text built from fixed fragments with allow-listed table names (see findings below).
- File uploads: per-route size limits in nginx; file names are sanitised (non-ASCII names in downloads were fixed in this review); uploaded files are stored and served back, never executed.
- API responses are sent with `Cache-Control: no-store`; the single-page app is built without inline scripts.
- Captcha: a self-hosted simple captcha by default; hCaptcha can be configured (its hosts are the only external ones in the CSP).


### Infrastructure Center (SSH monitoring)

- Administrators only, like the Monitoring tab. Reading never runs anything but fixed read-only commands; every argument of an on-demand command (pid, service name, log path) is validated, quoted and checked against an allow-list (log paths: those found on the server and those an administrator added).
- SSH host keys are pinned: nothing is sent to a server, not even a password, until an administrator approves its key fingerprint; a changed key stops collection until approved again.
- Weak algorithms (SHA-1 key exchange, ssh-rsa, CBC, hmac-sha1) are offered only to servers marked Legacy, for that connection alone, after the modern ones.
- Slow links: logging in has its own time limit (30 s; 60 s for Legacy servers) and a connection that gets no answer or is reset is tried again with more time (twice; a connection test once). A refusal (password, algorithm, host key, address) is never retried, and nothing about the modern algorithm set changes.
- Passwords and private keys are encrypted with ENCRYPTION_KEY, decrypted only in the backend at connect time, and never returned to the browser.
- Process signals, service actions and the terminal are off by default; when an administrator turns them on, each action and each terminal session (open and close) is audited. The terminal uses a one-time 30-second ticket over the WebSocket, and only for SSH servers.
- Only one backend process collects (a Redis lease); output per collection is capped at 8 MB and commands have timeouts.


### Remote Access (terminal, files, desktops)

- Who may open what is a per-person, per-server grant, checked when the ticket is issued and again when the WebSocket connects. One function (`_caps` / `_grant` in `backend/app/infra/remote.py`) decides every right, and every path asks it: Terminal (SSH), Desktop (RDP / VNC), Files (SFTP on SSH servers: browse, download, upload, copy between servers), **Drop files** (files into an RDP desktop's session drive) and **Clipboard** (copy and paste with a desktop), plus an optional end date. Drop files and Clipboard are off unless an administrator ticks them. Never offered to anybody: copying files out of a desktop, printing, microphone, SSH port forwarding, tunnels, agent or X11 forwarding. Remote sessions as a whole are off until an administrator turns them on.
- No free addressing: a session can only go to a server record an administrator created, with its stored credentials, which never reach the browser. There is no SSH port forwarding, agent forwarding or tunnel, so the application cannot be used to get around firewall rules.
- Network limits: a global list (allowed_networks, binding administrators too) and a per-person list. The server name is resolved **once** per connection; every address it resolves to must be inside both lists, and the connection is then made to that vetted address, never to the name again: SSH terminals, SFTP, the jump host (which must be inside the global list as well) and VNC / RDP desktops alike. A DNS answer that changes between the check and the connection (DNS rebinding) cannot redirect it. Host keys are still checked against the fingerprint pinned for the server, whatever address it is reached on. Exception: an RDP server with certificate checking switched on is passed to guacd by name, because the certificate must match the name; guacd then resolves it again (see Not verified). Kept-open SFTP connections are reused only for the same vetted address.
- Desktops go through guacd on the internal network. The browser never talks to guacd directly: the backend performs the handshake with values from the server record and the grant, and forwards only an allow-list of instructions (keys, mouse, size, sync, and the streams the grant allows). A dropped file (`file`) needs Drop files, a paste (`clipboard`) needs Clipboard, and the data of a stream (`blob`, `end`) is forwarded only for a stream that was itself allowed. guacd is also told explicitly: no session drive without Drop files, `disable-copy` / `disable-paste` without Clipboard, `disable-download`, no printing, no audio input, no VNC SFTP.
- Open sessions are re-checked: any administrator change to access (grant, networks, the master switch, the server) re-checks every live session on every worker at once, and a periodic check every 15 seconds covers end dates and DNS changes; a session that is no longer allowed is closed and the person is told why. A check that **cannot be made** (database, DNS or Redis not answering) is not taken as permission: the session is closed when that lasts longer than `revalidation_grace_s` (Infrastructure › Settings, default 30 s, 0 = at once), with the events `remote_session_check_failed`, `remote_session_ended_unverified` or `remote_session_check_recovered`. A name that now resolves to another allowed address is recorded (`remote_session_dns_changed`); the open session stays on the address it was checked against. Administrators see all live sessions and can end any of them (within about 2 seconds).
- Tickets are random, single-use (Redis GETDEL) and expire after 30 seconds. SSH host keys are pinned as for monitoring.
- Audit: session open and close (with duration and a session id), uploads, downloads, file operations, grant and network changes. The opening is written **before** the session starts, under `audit_policy` (Infrastructure › Settings): `durable` (default) opens a session only when its opening is in the database or the audit spool, `strict` only when it is in the database, `best_effort` always. Optional desktop session recording keeps a copy of every Windows / VNC session in the gateway volume. Terminal sessions are not recorded by the platform: what is recorded is session metadata, never keystrokes.


## Supply chain, build and deployment security

- Dependencies are pinned (`requirements.txt`, `package-lock.json`, image tags); CI runs `pip-audit`, `npm audit --omit=dev --audit-level=high` and a trivy filesystem scan (HIGH/CRITICAL, fail on findings); release builds scan the backend image.
- The release is one tarball with a `.sha256`; verify it before use. Nothing is downloaded on the server during installation.
- Containers: application images are built from `python:3.11-slim-bookworm` and `golang` build stages; third-party images are pinned to a version (see the Developer guide). Whether every container runs as non-root, read-only or with dropped capabilities was not audited in this review; check the compose file for your policy.
- Update safety: a verified backup is taken first, `down -v` is never used, rollback is `./manage.sh rollback`.


## Test evidence and review findings

- Automated: the backend test suite (`backend/tests`, pytest), including the session rules (many sessions by default, `SESSION_SINGLE=1` still works, role rewrite keeps the TTL), MFA, lockout and remote-access grants.
- End-to-end check in the development sandbox: two sign-ins of the same user both stay alive; a third writes the `login_other_system` row with the IPs; promoting and demoting a user changed the result of `/api/admin/users` at once (403, 200, 403).
- Frontend: TypeScript type-check and ESLint clean.

Performance measured earlier in the development sandbox (indicative only): 2 vCPU, 8 GB RAM, one backend process, PostgreSQL and Redis on the same machine, the load generator on the same machine. A production host with four backend replicas will be faster; treat these as lower bounds and as a way to compare releases.

| Test | Result |
|---|---|
| GET /health, 1 / 25 / 100 clients | ~800 / ~1,650 / ~1,300 requests per second; p95 2 / 22 / 95 ms |
| Database-backed list (groups), 25 clients | ~520-550 requests per second; p50 40-44 ms, p95 65-67 ms |
| Same, 100 clients | ~330-380 requests per second; p95 ~580-600 ms (single process saturated) |
| Database transactions per request (groups list) | 1.0 |
| Team share upload, 60 MB compressible file | 0.34 s up, 0.11 s down, stored 0.17 MB |
| Team share upload, 40 MB incompressible file | 1.19 s; /health during the upload: p50 2.3 ms, worst 42 ms (the server stays responsive) |


### Not verified and open items

| Item | Status |
|---|---|
| Penetration test by an independent party | Not done. Static scan and dependency audit only. |
| Behaviour with real Docker, nginx and TLS on a server | Config files were syntax-checked and tested by script; a real deployment was not available in the development environment. |
| SSH/SFTP and RDP against real servers | The protocol paths were tested against a stand-in gateway and the parsers by unit tests; real SSH servers and Windows machines were not available in the development environment. |
| SSO / LDAP, password expiry | Not implemented (multi-factor sign-in is: see Authentication). |
| Encryption of PostgreSQL/Redis data at rest | Not done by the application; use host disk encryption. |
| Tamper-proof audit log | The hash chain makes changes evident, not impossible; keep the head hash off the server, or forward events to a separate system. |
| RDP with certificate checking on | guacd resolves the server name itself (the certificate must match the name), so DNS rebinding between the access check and guacd's connection is not prevented for these servers. With certificate checking off, and for SSH, SFTP, jump hosts and VNC, the connection uses the vetted address. |
| HSTS | Off by default on purpose (self-signed certificate); enable with `./manage.sh hsts on` once the CA is trusted. |
| Container privileges (non-root, read-only filesystem, capabilities) | Not audited in this review. |
| Rate limits are per backend process for chat and share actions | Known limit noted in the review; the nginx auth limits are per IP across all backends. |


### Checklist for the security team

- Run `./manage.sh secrets-check` and confirm it passes.
- Check `curl -skI https://<host>/` shows the headers listed above, and `nmap` shows only 80 and 443.
- Create a test user and an admin, sign in twice, confirm `login_other_system` appears in the user's Logs and that failed logins appear only to admins.
- Change a test user to admin and back, and confirm access changes without signing out.
- Run `./manage.sh backup-now`, `backup-verify` and `dr-drill`; confirm `BACKUP_PASSPHRASE` is stored off the server.
- Decide on HSTS, disk encryption, off-server log forwarding and a trusted certificate.
