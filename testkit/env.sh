# Environment of the simulated test stack (sourced by stack.sh). Everything is local; nothing here is for production.
# Several products can run side by side: give each its own ports, database and Redis numbers, e.g.
#   API_PORT=8100 UI_PORT=5180 KIT_DB=remotegate_db REDIS_DB=4 bash testkit/stack.sh up
KIT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; REPO="$(cd "$KIT/.." && pwd)"
export API_PORT=${API_PORT:-8000} UI_PORT=${UI_PORT:-5173}
export KIT_DB=${KIT_DB:-app_db} REDIS_DB=${REDIS_DB:-0}
export ENVIRONMENT=development
export KIT_PG_USER=${KIT_PG_USER:-app} KIT_PG_PASSWORD=${KIT_PG_PASSWORD:-app}   # a local test role (testkit/README.md)
export DATABASE_URL=${DATABASE_URL:-postgresql+asyncpg://$KIT_PG_USER:$KIT_PG_PASSWORD@127.0.0.1:5432/$KIT_DB}
export REDIS_URL=${REDIS_URL:-redis://127.0.0.1:6379/$REDIS_DB}
export CONTROL_REDIS_URL=${CONTROL_REDIS_URL:-redis://127.0.0.1:6379/$((REDIS_DB + 1))}
export REMOTE_SIM=1                          # simulated Linux servers (sandbox folder + real bash), see backend/app/infra/sim.py
export REMOTE_SIM_ROOT=${REMOTE_SIM_ROOT:-/tmp/appbase-remote-sim}
export REMOTE_RECORDINGS=${REMOTE_RECORDINGS:-/tmp/appbase-recordings}
export GUACD_ADDR=127.0.0.1:${FAKEGUACD_PORT:-4822}   # Windows / VNC desktops: testkit/sim/fakeguacd.py
export ENCRYPTION_KEY=${ENCRYPTION_KEY:-a2tra2tra2tra2tra2tra2tra2tra2tra2tra2tra2s=}
export JWT_SECRET=${JWT_SECRET:-devsecretdevsecretdevsecret}
export SESSION_BIND_IP=0
export PYTHONPATH="$REPO/backend/app"
export APPBASE_STATIC_DIR="$REPO/frontend-src/dist"
# what the browser and API checks use (testkit/ui.py, testkit/lib.py)
export KIT_API=${KIT_API:-http://127.0.0.1:$API_PORT} KIT_UI=${KIT_UI:-http://127.0.0.1:$UI_PORT/static/}
export KIT_USER=${KIT_USER:-admin} KIT_PW=${KIT_PW:-Test#Admin2026x} KIT_DANA_PW=${KIT_DANA_PW:-Dana#Pass2026}
PY=${PY:-python3}                            # the Python with backend/requirements*.txt installed (set PY to a virtualenv's python)
