#!/usr/bin/env bash
# Backend tests inside a throw-away python:3.11 container (same Python as the production image). Works with docker or podman.
set -Eeuo pipefail
ENGINE="$(command -v podman || command -v docker)"; [ -n "$ENGINE" ] || { echo "no container engine"; exit 1; }
"$ENGINE" run --rm -v "$PWD:/src:Z" -w /src docker.io/library/python:3.11-bookworm bash -ec '
  apt-get update -qq && apt-get install -y -qq redis-server >/dev/null
  redis-server --port 6390 --save "" --daemonize yes
  pip install -q -r backend/requirements-dev.txt
  ruff check backend
  cd backend/app && ENVIRONMENT=development python -m pytest ../tests -q -W ignore'
