# Environment of the simulated test stack (sourced by stack.sh). Everything is local; nothing here is for production.
KIT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; REPO="$(cd "$KIT/.." && pwd)"
export ENVIRONMENT=development
export DATABASE_URL=${DATABASE_URL:-postgresql+asyncpg://trading:trading@127.0.0.1:5432/trading_db}
export REDIS_URL=${REDIS_URL:-redis://127.0.0.1:6379/0}
export CONTROL_REDIS_URL=${CONTROL_REDIS_URL:-redis://127.0.0.1:6379/1}
export FAKE_ORACLE=1                         # Oracle reference data / order generator answer from the built-in simulation
export REMOTE_SIM=1                          # Remote Access: simulated Linux servers (sandbox folder + real bash), see infra/sim.py
export REMOTE_SIM_ROOT=${REMOTE_SIM_ROOT:-/tmp/marketsim-remote-sim}
export GUACD_ADDR=127.0.0.1:4822             # Windows / VNC desktops: testkit/sim/fakeguacd.py
export ENCRYPTION_KEY=${ENCRYPTION_KEY:-a2tra2tra2tra2tra2tra2tra2tra2tra2tra2tra2s=}
export JWT_SECRET=${JWT_SECRET:-devsecretdevsecretdevsecret}
export SESSION_BIND_IP=0
export PYTHONPATH="$REPO/backend/app"
export MARKETSIM_STATIC_DIR="$REPO/frontend-src/dist"
PY=${PY:-$(command -v /home/claude/venv311/bin/python || command -v python3)}
