#!/bin/bash
# Brings the simulated test stack up (idempotent). Same as: bash testkit/stack.sh up
exec bash "$(dirname "$0")/stack.sh" up
