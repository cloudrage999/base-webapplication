# Changelog

All notable changes to App Base. Dates are release dates on `develop`. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## Unreleased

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
