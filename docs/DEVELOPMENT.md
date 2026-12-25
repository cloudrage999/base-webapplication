# Development

How to run App Base on your machine, how the code is organised, and how to build a product from it. Read [ARCHITECTURE.md](ARCHITECTURE.md) first for the big picture.

## Run it locally

### With Docker (closest to production)

| OS | Command |
|---|---|
| Linux | `scripts/linux/dev-setup.sh` |
| macOS | `scripts/macos/dev-setup.sh` |
| Windows 10/11 | `.\scripts\windows\dev-setup.ps1` (Docker Desktop with WSL 2) |

Then open https://localhost and accept the self-signed certificate.

### Without Docker (the test stack)

Needs PostgreSQL server binaries, Redis, Python 3.11 with `backend/requirements.txt` and `backend/requirements-dev.txt`, and Node 22.

```bash
# once: a local PostgreSQL role for the stack (the defaults are app / app; override with KIT_PG_USER / KIT_PG_PASSWORD)
sudo -u postgres psql -c "CREATE ROLE app LOGIN SUPERUSER PASSWORD 'app'"

PY=/path/to/venv/bin/python bash testkit/stack.sh up    # PostgreSQL, Redis, guacd stand-in, backend :8000, Vite :5173
bash testkit/stack.sh status | logs | restart-backend | down
```

Open http://127.0.0.1:5173/static/ and sign in as `admin` with the password in `testkit/env.sh` (`KIT_PW`). These are local test values; the stack sets `ENVIRONMENT=development` and the backend refuses them anywhere else.

`REMOTE_SIM=1` (set by the stack) makes the Infrastructure Center and Remote Access talk to simulated Linux servers on the backend machine, so you need no real servers. It is refused when `ENVIRONMENT=production`.

## Code map

| Path | What lives there |
|---|---|
| `backend/app/` | the FastAPI application ([module catalog](ARCHITECTURE.md#module-catalog)) |
| `backend/schema.sql` | the baseline schema of a brand-new database |
| `backend/scripts/migrations/` | forward-only migrations, `NNNN_what.sql` (rules in its README) |
| `backend/tests/` | pytest suite |
| `frontend-src/src/` | React + TypeScript; `app/product.tsx` is where a product plugs in |
| `docker/` | compose, nginx, secrets, backup, DR and monitoring configuration |
| `tests/` | shell suites for the installer and backup tooling |
| `testkit/` | local stack and browser checks |
| `tools/` | `dockerhealth` (Go), load-test helpers |
| `ci/`, `.gitlab-ci.yml`, `Jenkinsfile` | CI |

## Conventions

- **Server decides.** Every permission is checked in a route dependency (`auth.get_current_user`, `deps.require_admin`, or a product's own). Hiding a button is never the protection.
- **Bound parameters only.** No SQL built from user input. Table and column names, when dynamic, come from an allow-list.
- **Secrets never reach the browser.** Store them encrypted (`settings.encrypt_password` / `settings.decrypt_password` in `config.py`, Fernet with `ENCRYPTION_KEY`) and return a mask.
- **Audit what matters.** Change requests are recorded automatically; write a named event (`audit_log.write_audit`) for security-relevant actions so the entry says what happened, not only which URL was called.
- **Migrations move forward.** Never edit a shipped migration; add a new one. Keep changes backward compatible so a rollback still runs.
- **Text in the UI** follows the platform's tone: short, concrete, says what happened and what to do.
- **Accessibility**: real buttons and links, labels on controls, visible focus, contrast checked by `scripts/contrast.mjs`.

## Making a new product

```bash
git clone <app-base repository> my-product && cd my-product
python3 scripts/new-product.py --slug my-product --name "My" --accent "Product" \
    --tagline "What it is for" --icon Rocket
git status        # review, then commit
```

`new-product.py` renames every identity token in tracked text files (container, volume and unit names, metrics, Grafana dashboards, the database name, browser storage keys, the page title), renames files that carry the identity, sets the brand in `frontend-src/src/app/product.tsx` and updates the CSP hash of the one inline script in `docker/nginx.conf`. It refuses to run twice.

Then add the product:

1. **Backend.** Put the product's package next to the platform's (for example `backend/app/myproduct/`), with its routers, and include them in `main.py`. Protect every route with `get_current_user` or a stricter dependency.
2. **Tables.** Add a migration `backend/scripts/migrations/0001_myproduct.sql` and the same tables to `backend/schema.sql` for new installs.
3. **Tabs.** Add entries to `PRODUCT_TABS` in `frontend-src/src/app/product.tsx` (lazy-loaded), and list the same ids in `PRODUCT_TABS` in `backend/app/tab_access.py` so administrators can hide them per person.
4. **Team Workspace.** Register the product's library kinds and share types in `frontend-src/src/app/register.ts`, and the matching backend kinds with `workspace.library.register_kind` / `workspace.api.register_shareable`.
5. **Optional.** A Home block (`PRODUCT_HOME`), settings sections (`PRODUCT_SETTINGS`) and tour steps (`PRODUCT_TOURS`).
6. **Tests.** Backend tests under `backend/tests/`, browser checks in `testkit/e2e/product_suites.sh` (sourced by `run_all.sh`).
7. **Docs.** Replace the README's product section and add the product's own pages under `docs/`.

### Keeping a product up to date with the platform

Platform files are kept identical across products. A platform fix is made in App Base first, then applied to each product as a patch (`git format-patch` in App Base, `git am -3` in the product). Keep product changes out of platform files where you can, so the patches apply cleanly.

## Building a release

```bash
./make-release.sh                  # one build/appbase-release_<version>.tar.gz for every server scenario
./export-for-offline.sh            # the smaller update bundle on its own
```

What the package contains, and how it installs, is in [INSTALL.md](INSTALL.md). CI builds the same package (`.gitlab-ci.yml` job `release`, `Jenkinsfile`).

## Tests

See [TESTING.md](TESTING.md). Before opening a merge request run at least the backend suite, the frontend build and the shell suite for anything you touched under `docker/` or the root scripts.
