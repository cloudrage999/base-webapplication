# Test kit (sandbox)
Real Postgres + Redis + backend (FAKE_ORACLE=1) + tools/fakehub + Vite + headless Chromium (Playwright, /opt/pw-browsers).
- env.sh / start-backend.sh / seed-admin.py / up.sh / restart-backend.sh : bring the stack up (admin / Test#Admin2026x)
- setup_env.py : creates hub "fakehub1" (127.0.0.1:20010/20020) and DB "fakeora", activates, connects
- ui.py : Playwright session (login, console + HTTP error capture, screenshots); UI_URL selects dev (5173) or production preview (5174)
- perf.py : tab-switch times and long tasks with charts live
Backend tests need a second Redis on 6391 and `pip install fakeredis pytest pytest-asyncio`.
