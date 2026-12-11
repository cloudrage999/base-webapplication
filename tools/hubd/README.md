# hubd — Go owner of the MMTP hub connections

`hubd` opens and keeps the sender/receiver MMTP sockets (framing, window, SYNC-REQ/ACK, heartbeat, START/DCNX
handshakes) so the Python backends no longer pay for the wire protocol on their event loops and a user's hub
session is no longer welded to one backend process.

* `mmtp/` – the protocol (stdlib only). `proto.go` is the wire format; `golden_test.go` asserts byte-for-byte
  equality with the Python implementation (`scripts/gen_golden.py` regenerates `testdata/golden.json` from the
  real Python code). `session.go` is the client state machine (both roles).
* `internal/hubsim`, `cmd/hubsim` – an MMTP hub simulator for tests / demos.
* `main.go api.go registry.go ring.go` – the daemon and its HTTP API (bearer token; loopback only without one).

## Enabling it
On by default: the backends use `http://hubd:9300` unless `docker/.env` says `HUBD_URL=off`. Each new hub session checks
that hubd answers (cached for a few seconds); while it does not, the session opens in-process (the Python sessions), so a
deployment whose hubd is down or not built still works, only slower. `./secretsctl.sh render` creates `HUBD_TOKEN`.
`HUBD_URL=off` (and recreating the backends) keeps every session in-process — nothing else changes.

## API
| | |
|-|-|
| `POST /v1/sessions` | `{id, owner, role: sender\|receiver, addr, username, password, window, start_with_next}` – returns once the START handshake is done (502 if the hub refuses / is unreachable, 409 if the id is live) |
| `POST /v1/sessions/{id}/orders` | `{orders:[{order_id, app_data, size}], timeout_ms}` – window-aware; `results[i] = {ok, broker}` |
| `GET /v1/sessions/{id}/responses?after=&max=&wait=` | cursor long-poll of received DATA-MSGs; `dropped` says how many the ring overwrote |
| `GET/DELETE /v1/sessions[/{id}]`, `DELETE /v1/owners/{owner}/sessions` | inspect / graceful DCNX-REQ |
| `GET /metrics`, `GET /healthz` | Prometheus text (`hubd_*`), liveness |

## Behaviour differences from the Python session (deliberate)
* SYNC-REQ is sent when `unacked >= window/2` and none is outstanding (Python: only when it is exactly `== window/2`,
  which a batch can step over, leaving it to the 3 s timer). The 3 s safety timer and the "never twice for the same
  last sequence" guard are kept.
* A sender never exceeds `last_synced + window` (Python's single-message path could).
* An optional read-idle timeout exists in the library (`IdleTimeout`), off by default like Python.

## Tests
`go test -race ./...` (protocol golden tests, window/flow-control, parser fragmentation, gap → START-REQ, API
long-poll/overflow). `backend/tests/test_hubd_e2e.py` drives the real binary from the Python client
(build `hubd` and `hubsim` first; skipped otherwise). `go test ./mmtp -bench Send`: ~0.6–0.7 M orders/s through
the whole stack against the in-process hub on 2 shared cores (the Python sender manages ~15–20 k/s).

## Backend failover: the hub session survives
Because hubd owns the sockets, a backend that crashes or restarts does not take its users' hub sessions with it:
* every backend's placement heartbeat carries its host name, so the others can see that a session's owner is gone;
* the backend that serves the user next (slot failover moves them, or the restarted backend itself) ATTACHES to the live
  hubd session instead of opening a new one — no new START handshake, the sequence numbers and the session's backlog
  cut-off stay as they were, and only one backend at a time can take a session over (Redis lease `hubd:adopt:<user>_<hub>`);
* receivers checkpoint their response cursor in Redis (`hubd:cursor:<session id>`) after every batch, so the new owner
  resumes exactly where the old one stopped: responses that arrived while no backend was reading are delivered, none is
  skipped (at worst one the dead backend had read but not yet processed is handled again, which is harmless);
* a takeover that fails never closes the live session; it is marked ended and the user reconnects, as without hubd.
`backend/tests/test_hubd_takeover.py` checks this against the real binaries (kill without logout, attach, compare).

## Not done yet (next phases)
Order generation + the live order book / Oracle loading in Go, and `hubd` pushing responses straight to `respd`
instead of being polled by the backend. The Oracle part needs a Go Oracle driver (`go-ora`), which could not be
fetched or tested in the build sandbox (no Go module proxy).
