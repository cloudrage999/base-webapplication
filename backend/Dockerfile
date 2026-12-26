# backend/Dockerfile
# ============================================================================
# RESTRUCTURING NOTE (2026-08): this project moved from a single flat
# `backend/` folder (app code + frontend `static/` + Dockerfile all mixed
# together) to a proper backend/frontend/docker split at the repo root.
#
# Build context is the REPO ROOT, not this `backend/` folder -- because
# this Dockerfile needs to COPY from the sibling `frontend/` folder too
# (see docker/docker-compose.yml's `context: .. / dockerfile:
# backend/Dockerfile`). All COPY paths below are written relative to that
# root context accordingly.
#
# 2026-10: the image is now SELF-CONTAINED -- backend code and the built
# frontend are baked in, and docker-compose.yml no longer bind-mounts either
# from the host (dev-only mounts live in docker/docker-compose.override.yml).
#
# `backend/app/`'s Python files use FLAT imports (`from config import
# settings`, not `from app.config import settings`) -- this Dockerfile
# preserves that exactly by COPYing app/'s contents directly into
# /app (the container's WORKDIR), so ZERO import statements needed to
# change as part of this restructuring. `frontend/` gets copied into
# /app/static, matching main.py's existing
# `StaticFiles(directory="static")` mount and `static/index.html` lookup
# -- also zero application-code changes needed. (static/ is filled from the
# BUILT frontend-src/dist/, see the COPY below.)
# ============================================================================
# HARDENING (2026-10): slim base instead of the full bookworm image (~800 MB smaller, far fewer
# OS packages to patch). Every pinned wheel in requirements.txt ships a manylinux cp311 build, so
# no compiler is needed in the image (gcc/g++/libpq-dev removed; asyncpg does not use libpq).
FROM python:3.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/app
ENV PIP_DISABLE_PIP_VERSION_CHECK=1
LABEL org.opencontainers.image.title="appbase-backend"

WORKDIR /app

# OS packages. Three ways, in this order, so a network that blocks plain-HTTP apt does not stop the build:
#   1. backend/debs/*.deb present (filled by docker/fetch-debs.py, which export-for-offline.sh runs when the build network is
#      bad): installed with dpkg, NO network needed.
#   2. APT_MIRROR set (e.g. APT_MIRROR=https://mirror.example/debian in docker/.env or the shell): apt uses that mirror.
#      NOTE: the slim image has no ca-certificates yet, so an https:// mirror needs a plain-http one or route 1.
#   3. default deb.debian.org, but failing FAST (15 s timeouts, 2 retries) instead of hanging for twelve minutes.
ARG APT_MIRROR=
ARG APT_SECURITY_MIRROR=
COPY backend/debs/ /tmp/debs/
RUN set -e; \
    if ls /tmp/debs/*.deb >/dev/null 2>&1; then \
        echo "installing OS packages from backend/debs (offline)"; \
        dpkg -i /tmp/debs/*.deb || { echo "HINT: backend/debs does not fit this base image. Run: python3 docker/fetch-debs.py (it reads the package list of the base image) and rebuild." >&2; exit 1; }; \
    else \
        if [ -n "$APT_MIRROR" ]; then \
            sec="${APT_SECURITY_MIRROR:-${APT_MIRROR%/}-security}"; \
            for f in /etc/apt/sources.list /etc/apt/sources.list.d/*; do [ -f "$f" ] && sed -i "s#http://deb.debian.org/debian-security#${sec}#g; s#http://deb.debian.org/debian#${APT_MIRROR%/}#g" "$f"; done; \
        fi; \
        printf 'Acquire::http::Timeout "15";\nAcquire::https::Timeout "15";\nAcquire::Retries "2";\n' > /etc/apt/apt.conf.d/99fast-fail; \
        apt-get update \
        && apt-get install -y --no-install-recommends ca-certificates curl \
        || { echo "HINT: apt cannot reach its mirror from inside the build. Run: python3 docker/fetch-debs.py (the host downloads the packages), or set APT_MIRROR, then rebuild." >&2; exit 1; }; \
    fi; \
    rm -rf /var/lib/apt/lists/* /tmp/debs

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

# Extra trust roots for TLS-inspecting networks (docker/ca/*.crt, see docker/ca/README.md): ADDED to the bundle, verification stays on.
COPY --from=ca / /tmp/extra-ca/
RUN for f in /tmp/extra-ca/*.crt /tmp/extra-ca/*.pem; do [ -f "$f" ] && { cat "$f"; echo; } >> /etc/ssl/certs/ca-certificates.crt; done; rm -rf /tmp/extra-ca; true
ENV SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt PIP_CERT=/etc/ssl/certs/ca-certificates.crt REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt

# ── Python dependencies ──────────────────────────────────────────────────────
COPY backend/requirements.lock .
# backend/wheels/ is filled by docker/fetch-wheels.py (export-for-offline.sh does it automatically when the network
# cannot serve pip from inside a build). With wheels present the build needs NO internet; without them pip downloads.
# Either way every file is checked against the sha256 in requirements.lock.
COPY backend/wheels/ /tmp/wheels/
ARG PIP_EXTRA_ARGS=""
# BUG FIXED (2026-10): the old form ended in "fi; rm -rf /tmp/wheels", so the RUN's exit status was rm's -- a failed pip
# (timeout, hash mismatch, missing wheel) did NOT fail the build and produced an image without its packages
# ("No module named asyncpg" at migrate time on the server). Now pip must succeed, and every locked package is import-checked.
RUN set -e; \
    if ls /tmp/wheels/*.whl >/dev/null 2>&1; then \
        echo "pip: installing from the local wheelhouse (no network)"; \
        pip install --no-cache-dir --no-index --find-links /tmp/wheels --only-binary=:all: --require-hashes -r requirements.lock \
          || { echo "HINT: backend/wheels is out of date for backend/requirements.lock. Run: python3 docker/fetch-wheels.py (or copy the missing wheel into backend/wheels/), then rebuild. The stack keeps running the OLD image until the build succeeds."; exit 1; }; \
    else \
        pip install --no-cache-dir --retries 10 --timeout 60 --only-binary=:all: --require-hashes -r requirements.lock $PIP_EXTRA_ARGS; \
    fi; \
    rm -rf /tmp/wheels; \
    python -c "import asyncpg, fastapi, uvicorn, redis, sqlalchemy, asyncssh, cryptography, numpy, orjson, httpx, passlib, bcrypt, prometheus_client, yaml, pydantic, pydantic_settings, multipart; print('python deps import OK')"

# ── Application code ─────────────────────────────────────────────────────────
# Flattened into WORKDIR on purpose -- see the note at the top of this file.
COPY backend/app/ .

# Frontend, served by FastAPI's own StaticFiles mount (main.py:
# app.mount("/static", StaticFiles(directory="static"))). If you later put
# nginx in front (see docker/nginx.conf), nginx can serve these directly
# instead and this copy becomes redundant but harmless.
#
# CHANGED (2026-10, offline-deploy slimming): this used to copy the whole
# frontend-src/ SOURCE tree into static/ and rely on docker-compose.yml
# bind-mounting ../frontend-src/dist over it at run time -- which forced the
# built frontend (and via the other mount, the backend source) to exist on
# the host. Now the BUILT bundle is copied into the image itself, so nothing
# frontend-related is needed on the server.
#
# Requires frontend-src/dist/ to exist when the image is built
# (`cd frontend-src && npm ci && npm run build`); export-for-offline.sh checks
# that, and rebuilds it when it is missing or older than the sources.
COPY frontend-src/dist/ ./static/

# One-off scripts -- NOT imported by the running app, kept in the image
# only so `docker exec`/`docker cp` workflows keep working without a
# separate copy step. Placed OUTSIDE /app's Python import path
# (PYTHONPATH=/app only) so they can never accidentally get imported as
# application modules.
#
# item 18-1 (2026-08): migrations/ is no longer copied here -- that folder
# was removed from the project entirely (see backend/schema.sql's header
# comment). schema.sql itself doesn't need to be IN this image at all --
# it's only ever used by docker-compose.yml's postgres service via a
# direct bind mount at container-creation time, never read by the running
# backend application.
COPY backend/scripts/ /opt/scripts/

RUN groupadd -r -g 10002 appuser && useradd -r -u 10002 -g appuser appuser
RUN mkdir -p /audit-spool && chown -R appuser:appuser /app /opt/scripts /audit-spool
USER appuser

HEALTHCHECK --interval=30s --timeout=10s --start-period=20s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/health || exit 1

EXPOSE 8000

# ONE uvicorn worker per container, on purpose: each person's live state (WebSocket, open terminals and remote
# desktops, in-memory work) lives in this process. Several workers would split one person's connections across
# processes that cannot see each other. Scale out with more backend containers instead (nginx routes every user to
# the slot chosen at sign-in; see placement.py and ./manage.sh slots).
# WebSocket keepalive: 30 s ping, 120 s timeout, so a busy event loop is not mistaken for a dead connection.
# --no-access-log: nginx already logs every request. --timeout-graceful-shutdown: live connections are closed cleanly
# before the process exits (compose gives it stop_grace_period 40s).
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", \
     "--ws-ping-interval", "30", "--ws-ping-timeout", "120", \
     "--no-access-log", "--no-server-header", "--timeout-graceful-shutdown", "30"]
