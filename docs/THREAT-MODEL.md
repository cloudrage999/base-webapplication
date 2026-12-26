# Threat model

Scope: the App Base platform as deployed by its installer on one Linux host inside an organisation's network. Products built on it add their own threats on top (for example Remote Gate's remote sessions); they keep this model and extend it.

The controls named here are described in detail, with their file and setting, in [SECURITY-MODEL.md](SECURITY-MODEL.md).

## Assets

| Asset | Why it matters |
|---|---|
| User accounts, password hashes, MFA secrets | sign-in as someone else |
| Session tokens and one-time tickets | act as a signed-in user without the password |
| Stored server credentials (Remote Access, Infrastructure Center) | reach other machines in the network |
| `ENCRYPTION_KEY`, database and Redis passwords, backup passphrase | read everything above |
| Team Workspace content | internal documents and conversations |
| Audit log | evidence of who did what |
| Backups | a full copy of all of the above |

## Actors

| Actor | Starting position |
|---|---|
| Outsider on the network | can reach port 443, has no account |
| Ordinary user | has an account with role `user` |
| Malicious or compromised administrator | role `admin` in the web UI, no shell on the server |
| Operator with shell access | root or the `docker` group on the server |
| Someone who obtains a backup file | the encrypted backup set, not the passphrase |

An operator with shell access on the server can read every secret and change the database. The platform does not defend against them; it only makes their changes visible where it can (audit of CLI resets, `secrets-check`).

## Trust boundaries

1. Browser ↔ nginx (TLS on 443).
2. nginx ↔ backends (internal Docker network).
3. Backends ↔ PostgreSQL, Redis, guacd (internal `data` network, no route to the outside).
4. Backends ↔ monitored and remote servers (SSH, RDP, VNC; leaves the host).
5. Server ↔ backup destinations (off-server copies).

## Threats and mitigations (STRIDE)

| # | Threat | Boundary | Mitigation | Residual risk |
|---|---|---|---|---|
| S1 | Password guessing and spraying | 1 | captcha after the first failure, escalating lockout per account and IP, a second per-IP counter, nginx rate limit on auth routes, common-password list, policy 10–24 characters with classes | weak but policy-compliant passwords |
| S2 | Stolen password | 1 | optional TOTP (`MFA_REQUIRED`), sign-in from another system written to the user's own Logs | MFA is off by default; no WebAuthn |
| S3 | Stolen session token | 1 | opaque random token in Redis, bound to the client IP, 24 h sliding expiry, revoked on password change and deactivation; WebSockets use single-use 30 s tickets instead of the token | a thief on the same IP (shared NAT) |
| S4 | Session fixation and CSRF | 1 | tokens are sent as a bearer header, not a cookie, so a cross-site request carries no credentials; CORS is not enabled in production | the one cookie (`appbase_grafana`, Grafana for admins) is HttpOnly, Secure, `SameSite=Strict`, scoped to `/grafana/` and expires after 8 hours |
| T1 | Changing data through injection | 2–3 | pydantic validation; SQLAlchemy bound parameters; SQL text only from fixed fragments with allow-listed names | product code must follow the same rule |
| T2 | Script injection in the UI | 1 | React escaping, Content-Security-Policy without inline script (one hashed bootstrap), `object-src 'none'`, `frame-ancestors 'none'` | a future `dangerouslySetInnerHTML` |
| T3 | Tampering with the audit log | 3 | only the backend writes it; ordinary users cannot read others' entries; a SHA-256 hash chain over all rows, checked by `GET /api/admin/audit/verify` | evident, not prevented: someone with database write access can rebuild the chain. Keep the head hash off the server or forward events elsewhere |
| R1 | A user denies an action | 2 | every change request is recorded (`api_change`) with user, IP, path, result, duration and correlation id; named events for security actions; events survive a database outage in the audit spool | see T3; an event is lost only when both the database and the spool fail (counted and logged) |
| I1 | Reading stored credentials | 3 | Fernet encryption with `ENCRYPTION_KEY`, never returned to the browser (masked) | the key sits on the same host |
| I2 | Reading backups | 5 | AES-256 with a passphrase kept off the server, PBKDF2 600,000 iterations, signed manifest | a passphrase stored next to the backups |
| I3 | Listening on the wire | 1 | TLS 1.2/1.3 only; HSTS available once a trusted certificate is installed | traffic inside the Docker network is not encrypted (it does not leave the host) |
| I4 | An ordinary user reading admin data | 2 | admin routes refused server-side (`deps.require_admin`); hidden tabs are visibility only | product routes must use the same dependency |
| D1 | Flooding the server | 1 | nginx body limits per route, rate limits, Redis `noeviction` with a memory cap, per-user library quota | no protection against a determined network-level flood |
| D2 | One heavy user slowing others | 2 | several backend slots; long-lived work in background tasks | users are not rebalanced between slots after sign-in |
| E1 | An ordinary user becoming admin | 2 | role is read from the server session, rewritten in every live session when an admin changes it; no client-side role trust | — |
| E2 | Using Remote Access to pivot | 4 | per-person, per-server grants; servers only from administrator records; global and per-person network allow-lists checked on every resolved address; every connection (SSH, SFTP, jump host, desktops) made to the vetted address, so DNS rebinding cannot redirect it; no SSH tunnels or port forwarding | RDP servers with certificate checking on are reached by name (guacd resolves again) |
| E4 | Moving data through a desktop session | 4 | files into a desktop and the clipboard need their own grant rights, enforced in guacd's parameters and in what the backend forwards from the browser; downloads, printing and audio input never offered | screen content can always be seen (and photographed) by the person using the session |
| E5 | Keeping access while checks fail | 2 | an open session whose access cannot be checked (database, DNS, Redis) is closed after a bounded grace period (`revalidation_grace_s`, default 30 s) | during the grace period a just-removed grant may not be noticed |
| E3 | Abusing the Infrastructure Center | 4 | administrators only; read-only commands; arguments validated and quoted; host keys pinned before any secret is sent; actions and terminal off by default and audited | an administrator who turns the terminal on has a shell on that server by design |

## Out of scope

- Physical access to the server, and the host operating system's own hardening.
- Supply-chain compromise of pinned base images beyond what `pip-audit`, `npm audit` and trivy detect in CI.
- An operator with shell access (see Actors).

## Review

Revisit this model when a product adds a route that reaches outside the host, stores a new kind of secret, or changes who may see what.
