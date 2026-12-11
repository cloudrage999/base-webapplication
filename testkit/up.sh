#!/bin/bash
# Brings the whole test environment up (idempotent): Postgres, Redis, fake hub, backend (FAKE_ORACLE=1), Vite dev server.
service postgresql start >/dev/null 2>&1
redis-cli ping >/dev/null 2>&1 || redis-server --port 6379 --daemonize yes >/dev/null
pgrep -f "[f]akehub.py" >/dev/null || (setsid nohup /home/claude/venv/bin/python /home/claude/proj/tools/fakehub/fakehub.py --sender-port 20010 --receiver-port 20020 >/tmp/fakehub.log 2>&1 </dev/null &)
curl -s -m2 localhost:8000/health | grep -q healthy || (setsid nohup /home/claude/start-backend.sh >/tmp/backend.log 2>&1 </dev/null &)
pgrep -f "[v]ite --host" >/dev/null || (cd /home/claude/proj/frontend-src && setsid nohup npx vite --host 127.0.0.1 --port 5173 >/tmp/vite.log 2>&1 </dev/null &)
for i in $(seq 1 30); do curl -s -m2 localhost:8000/health | grep -q healthy && break; sleep 1; done
python3 /home/claude/testkit/setup_env.py >/dev/null 2>&1
curl -s -m2 localhost:8000/health; echo
