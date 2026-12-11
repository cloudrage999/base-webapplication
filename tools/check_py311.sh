#!/usr/bin/env bash
# Compile every backend .py with the SAME Python the image uses (3.11): catches 3.12-only syntax before it reaches a server.
set -e
PY=${PYTHON311:-python3.11}
command -v "$PY" >/dev/null || { echo "need $PY (or set PYTHON311)"; exit 2; }
cd "$(dirname "$0")/.."
find backend tools -name '*.py' -not -path '*/wheels/*' -print0 | xargs -0 "$PY" -m py_compile && echo "py3.11 compile: OK"
