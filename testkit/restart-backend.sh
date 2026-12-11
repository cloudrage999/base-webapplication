#!/bin/bash
pkill -f "[u]vicorn main:app"; sleep 2
(setsid nohup /home/claude/start-backend.sh >/tmp/backend.log 2>&1 </dev/null &)
for i in $(seq 1 30); do curl -s -m2 localhost:8000/health | grep -q healthy && break; sleep 1; done
python3 /home/claude/testkit/setup_env.py >/dev/null 2>&1
echo backend restarted
