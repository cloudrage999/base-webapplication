# frontend-src/Dockerfile
# ============================================================================
# Builder-only image: produces the static dist/ bundle the backend serves.
# There is no runtime stage here on purpose -- this app's existing
# architecture has the FastAPI backend itself serve the built frontend
# (app.mount("/static", ...) + the "/" route in main.py), via nginx's
# existing catch-all proxy to backend:8000. That means NEITHER nginx.conf
# NOR main.py need to change for this migration -- only WHERE the static
# files backend serves come from.
#
# Two ways to use this:
#
#   A) Standalone (CI, or a manual build on a machine WITH internet access,
#      ahead of an air-gapped deploy -- matches your existing
#      export-for-offline.sh / import-on-offline.sh workflow):
#         docker build -t marketsim-frontend-build .
#         docker create --name tmp marketsim-frontend-build
#         docker cp tmp:/app/dist ./dist
#         docker rm tmp
#      (or just `npm ci && npm run build` directly on that machine --
#      simpler if Node is already available there)
#
#   B) As a build STAGE inside backend/Dockerfile (recommended for a
#      single `docker compose build`), e.g.:
#         FROM node:22-alpine AS frontend-build
#         WORKDIR /frontend
#         COPY frontend-src/package.json frontend-src/package-lock.json* ./
#         RUN npm ci
#         COPY frontend-src/ .
#         RUN npm run build
#         # ... later, in your existing Python stage:
#         COPY --from=frontend-build /frontend/dist /app/static
#      This replaces whatever line currently does `COPY frontend /app/static`
#      (or similar) in your existing backend/Dockerfile. Share that file and
#      this can be wired in exactly rather than guessed at.
# ============================================================================
FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json* ./
RUN npm ci
COPY . .
RUN npm run build
# dist/ is the final artifact -- see usage options above.
