# Changelog

All notable changes to App Base. Dates are release dates on `develop`. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## Unreleased

### Removed
- Monitoring › Infrastructure (watching servers over SSH) and Remote Access (terminals, files and desktops of other machines), with the desktop gateway container (guacd), its nginx routes, sizing and install steps, the SSH library, the Grafana dashboard and their tests. Reaching and watching other servers is what Remote Gate, built on this platform, is for; the base keeps only what every web application needs.
- `REDIS_URL` from the Configuration page: it is an install setting (`docker/.env`); a wrong value saved in the page would have stopped the next start and could not be fixed from there.

### Changed
- Admin Panel: the separate Tab access grid is replaced by a **Tabs** button in each person's row of User Management (and in its right-click menu), opening one switch per tab.
- Configuration › System is now **Settings**: every setting in plain words, in groups (Sign-in, Team Workspace storage, Backups, Audit log), with its value and unit, whether it is the default, and a dialog made for its kind (a choice, a number with its range, text, a secret) with "Use the default". Values are checked on the server by kind (`MFA_REQUIRED` now refuses anything but off, admins, all). Products add their own settings with `app_config.register()`.
- Configuration › Infrastructure secrets is now **Secrets**, listing each secret by name.

### Added
- The server refuses the API of a tab an administrator turned off for a person (403 `tab_off`, `TabGuard` in `tab_access.py`); before, the tab was only hidden. Shared parts (own profile, pictures, finding a colleague) stay available. The chat bubble is not shown to a person whose Team Workspace is off.

### Security
- Remote Access connects to the address the access check vetted, never to the name again: SSH terminals, SFTP, jump hosts and VNC / RDP desktops (RDP with certificate checking on excepted, documented). A DNS answer that changes between check and connection can no longer redirect a session. Kept-open SFTP connections are reused only for the same vetted address.
- An open remote session whose access cannot be checked (database, DNS or Redis not answering) is no longer treated as allowed: it is closed after `revalidation_grace_s` (default 30 s), with audit events for the failure, the recovery or the closing.
- Files into a desktop and the clipboard are separate grant rights, enforced in guacd's parameters and in what the backend forwards from the browser. Before, every desktop grant could drop files into the session drive. Existing grants keep their clipboard; files into the desktop must now be granted explicitly. Downloads, printing and audio input are refused explicitly.
- Audit events are written durably (retried, then spooled to disk and replayed) and hash-chained; `GET /api/admin/audit/verify` finds changed, inserted or deleted rows. Every request has a correlation id (`X-Request-ID`) recorded with its events. A remote session opens only when its opening is recorded (`audit_policy`).

### Added
- Monitoring shows the audit trail state; `GET /api/admin/audit/health`; Prometheus `appbase_audit_spool_pending`, `appbase_audit_events`.
- Migration `0001_audit_chain`. Platform migrations use 0001-0499, products 0500 and up.

### Changed
- Documentation is now Markdown in `docs/` (installation, user guide, architecture, API, configuration, security model, threat model, backup and recovery, testing, development, troubleshooting, ADRs), shipped with every release package. The Word/PDF generator and the PDFs are removed.
- README rewritten with screenshots of the current UI.
- The WebSocket manager batches nothing by default; a product registers the message types it wants batched (`BATCHABLE_TYPES`).
- Browser storage keys and the Grafana cookie use the platform prefix (`appbase.*`, `appbase_grafana`), which `new-product.py` renames per product.
- Install and update scripts use the `APP_` prefix for their tuning variables (`APP_HEALTH_TIMEOUT`, `APP_KEEP_IMAGES`, …).
- The local test stack uses its own database role (`app`/`app` by default, `KIT_PG_USER`/`KIT_PG_PASSWORD`).

### Removed
- Leftovers from the application App Base was extracted from: message-type names, sample data, styles, password-list entries, wheel checksums of unused clients, a test for a chart module that is not in the platform.
- The shipped default database password and its rotation path. Development uses the placeholder `change-me`, which the backend refuses outside `ENVIRONMENT=development`.

### Fixed
- An existing database volume with no `POSTGRES_PASSWORD` in `docker/.env` now stops the install with instructions, instead of continuing with a password that cannot match.
- `ci/test-frontend.sh` called two scripts that do not exist in the platform; it now runs the terminal model check and the contrast check.

## 2026-12-19

### Changed
- Installer, updater, native installer, preflight, secrets, resource sizing, backup, DR and CI reduced to the platform's own services (backends, PostgreSQL, Redis, guacd, nginx, monitoring).
- Test kit: ports, database and Redis from the environment; database created from `schema.sql`; tabs read from the page.
- The first administrator joins the Administrators team group at sign-in.

## 2026-12-18

### Added
- `scripts/new-product.py`: turns a copy of App Base into a new product (identity, brand, CSP hash).

### Changed
- Identity: App Base everywhere (containers, volumes, metrics, units, Grafana dashboards, `app_db`).
- Terminal: full screen, font size, scrollback, block cursor; keeps drawing after a remount.
- Team Workspace: group scope at the end of the section bar.

## 2026-12-11 – 2026-12-12

### Added
- Initial platform, extracted from an earlier internal application: accounts and sign-in (password policy, lockout, captcha, TOTP), Team Workspace, Monitoring with the Infrastructure Center and Remote Access, Configuration, Admin Panel, Logs, Personalise, offline install and update, backups and disaster recovery.
