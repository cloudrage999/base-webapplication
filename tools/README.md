# tools/ -- measure before you rewrite

* `loadtest/http_load.py` -- one backend slot over real HTTP + WebSocket: thousands of signed-in users doing what the
  browser does (sign-in, live connection, the polls of the busiest screens).
  `python tools/loadtest/http_load.py --users 1000 --accounts 200 --seconds 60 --base http://127.0.0.1:8000`
* `loadtest/goload/` -- the same user model in Go, for when the Python generator becomes the bottleneck.
  `cd tools/loadtest/goload && go build -o /tmp/goload . && /tmp/goload -users 3000 -accounts 200 -seconds 60`
* `loadtest/workspace_load.py` -- Team Workspace (chat, library, discussions) against the real routers on a
  throw-away PostgreSQL, with the production pool sizes.
* `dockerhealth/` -- Go exporter of container up / health / restarts for Prometheus (`appbase_container_*`).
* `scorecard.py` -- measured quality gates; writes docs/SCORECARD.md.
* `check_py311.sh` -- compiles every backend file with Python 3.11 (the image's version).

A product adds the requests of its own busiest screens to the request mix at the top of `http_load.py` and
`goload/main.go`.
