#!/bin/bash
# Restarts the backend of the simulated test stack. Same as: bash testkit/stack.sh restart-backend
exec bash "$(dirname "$0")/stack.sh" restart-backend
