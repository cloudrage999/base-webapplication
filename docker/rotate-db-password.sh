#!/usr/bin/env bash
# rotate-db-password.sh -- replace the Postgres password (default 'trading123') on a RUNNING deployment.
#
#   ./rotate-db-password.sh [--yes]
#
# 1. ALTER USER inside the running container (local socket = no old password needed)
# 2. write the new password to docker/.env and re-render docker/secrets/
# 3. recreate the backends (and exporters, if running) so their DATABASE_URL picks it up
# Backends are briefly restarted: users must log in again and hub sessions are re-created.
set -Eeuo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
[ -f .env ] || { echo "!! docker/.env not found" >&2; exit 1; }
if [ "${1:-}" != "--yes" ]; then
    echo "This changes the Postgres password and RESTARTS the backends (all users must log in again)."
    read -r -p "Type ROTATE to continue: " a; [ "$a" = ROTATE ] || { echo "aborted"; exit 1; }
fi
new="$(openssl rand -hex 32)"
docker compose -f docker-compose.yml exec -T postgres \
    psql -U postgres -d trading_db -v ON_ERROR_STOP=1 -c "ALTER USER postgres PASSWORD '$new'" >/dev/null
if grep -qE '^POSTGRES_PASSWORD=' .env; then sed -i "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=$new|" .env
else echo "POSTGRES_PASSWORD=$new" >> .env; fi
chmod 600 .env
./secretsctl.sh render
echo "==> password rotated in the database and docker/.env; restarting backends"
mapfile -t svcs < <(docker compose -f docker-compose.yml config --services | grep -E '^(backend|postgres-exporter)')
docker compose -f docker-compose.yml up -d --no-build --pull never --force-recreate "${svcs[@]}"
echo "==> done"
