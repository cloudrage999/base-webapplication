# Test kit

The live stack on one machine, without Docker, and the browser checks that run against it.

    bash testkit/stack.sh up          PostgreSQL (database created from backend/schema.sql when missing), Redis,
                                      the desktop gateway stand-in, the backend (REMOTE_SIM=1), Vite, test users
    bash testkit/e2e/run_all.sh       every suite, one line each, logs in /tmp/e2e/logs
    bash testkit/stack.sh down | status | restart-backend | logs

Several products can run side by side; give each its own ports, database and Redis numbers:

    API_PORT=8100 UI_PORT=5180 KIT_DB=remotegate_db REDIS_DB=4 bash testkit/stack.sh up
    API_PORT=8100 UI_PORT=5180 KIT_DB=remotegate_db REDIS_DB=4 bash testkit/e2e/run_all.sh

| File | |
|---|---|
| `env.sh` | the stack's environment; `KIT_API`, `KIT_UI`, `KIT_USER`, `KIT_PW`, `KIT_DANA_PW` are what the checks use |
| `stack.sh`, `up.sh`, `restart-backend.sh` | bring the stack up / restart the backend |
| `seed_users.py` | the administrator and a plain user `dana` (idempotent) |
| `lib.py`, `ui.py` | API client; Playwright session (sign-in, console and HTTP error capture, screenshots) |
| `sim/fakeguacd.py` | a stand-in for guacd: a simulated Windows desktop, clipboard, drive uploads, recordings |
| `sim_ssh_check.py`, `remote_access_check.py` | simulated SSH server end to end; remote access grants, limits, tickets, desktops |
| `mfa_ui_check.py` | two-step sign-in in the browser |
| `e2e/crawl.py` | every tab and sub-tab (read from the page): console errors, failed requests, layout wider than the window |
| `e2e/flows.py` | what people do in the platform's tabs (team chat, logs export, configuration, monitoring, admin) |
| `e2e/tab_access_check.py` | tabs hidden per person, applied at once |
| `e2e/motion.py` | every tab's sub-tab bar starts at the same place (no jump when switching tabs) |
| `e2e/product_suites.sh` | optional: a product's own suites, sourced by `run_all.sh` |
| `perf.py` | tab switch times and long tasks |

Backend unit tests need a second Redis on 6391 (started by `stack.sh`) and `pip install fakeredis pytest pytest-asyncio`.
