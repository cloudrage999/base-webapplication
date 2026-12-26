# HTTP and WebSocket API

The backend is a FastAPI application. Its machine-readable description is served by every running backend at `/openapi.json` (interactive pages at `/docs` and `/redoc` in development; in production nginx does not route them). The tables below list every route of the platform as generated from that description for this release. A product adds its own routes on top.

## Conventions

- **Base path**: `/api/...` for the API, `/ws/...` for WebSockets, `/health` and `/metrics` for operations.
- **Authentication**: `Authorization: Bearer <token>`. The token comes from `POST /api/auth/login` (and `POST /api/auth/mfa/verify` when multi-factor sign-in is on). It is an opaque random value stored in Redis, not a JWT, so it can be revoked at once. It is bound to the IP it was created from.
- **Authorisation**: enforced on the server in the route dependencies (`auth.get_current_user`, `deps.require_admin`). Every route is closed unless it declares otherwise; the only open routes are sign-in, captcha, `/health` and the static front end.
- **Errors**: FastAPI's shape, `{"detail": "..."}`, with the usual codes: 400 invalid input, 401 not signed in, 403 not allowed (or `{"detail": "mfa_enrollment_required"}`), 404, 409 conflict, 413 too large, 422 validation, 429 rate limited (with `Retry-After`), 503 a dependency is restarting (`{"code": "slot_down"}` when the user's slot died; the client retries).
- **Caching**: every API answer carries `Cache-Control: no-store`.
- **Correlation id**: every response carries `X-Request-ID`. Send your own (8–64 characters of letters, digits and `._:-`) to find your request's audit events later; anything else is replaced by a new id.
- **Audit**: every POST, PUT, PATCH and DELETE by a signed-in person is recorded (see [SECURITY-MODEL.md](SECURITY-MODEL.md#audit-logging-and-monitoring)).
- **Body size**: 1 MB by default in nginx, raised per upload route.
- **WebSockets**: a browser first asks `POST /api/auth/ws-ticket` (or the remote and terminal ticket routes) for a single-use ticket valid 30 seconds and passes it as `?ticket=`.

## WebSockets

| Path | Purpose |
|---|---|
| `/ws/{user_id}` | notifications: role changes, chat, workspace events, job progress |
| `/ws/remote/{sid}` | a Remote Access desktop (RDP / VNC through guacd) or terminal |
| `/ws/infra/{sid}` | an Infrastructure Center terminal |

## Routes

### `/`

| Method | Path |
|---|---|
| GET | `/` |

### `/api/admin`

| Method | Path |
|---|---|
| GET, PUT | `/api/admin/config` |
| GET | `/api/admin/config/verify` |
| GET | `/api/admin/audit/health` |
| GET | `/api/admin/audit/verify` |
| GET | `/api/admin/health` |
| GET, PUT | `/api/admin/mfa-policy` |
| GET | `/api/admin/placement` |
| GET | `/api/admin/secrets-status` |
| GET | `/api/admin/tab-access` |
| PUT | `/api/admin/tab-access/{user_id}` |
| GET, POST | `/api/admin/users` |
| PUT, DELETE | `/api/admin/users/{user_id}` |
| POST | `/api/admin/users/{user_id}/mfa/reset` |
| POST | `/api/admin/users/{user_id}/reset-password` |

### `/api/auth`

| Method | Path |
|---|---|
| GET | `/api/auth/captcha-config` |
| POST | `/api/auth/change-password` |
| POST | `/api/auth/device-login` |
| POST | `/api/auth/forget-device` |
| POST | `/api/auth/login` |
| GET | `/api/auth/login-state` |
| POST | `/api/auth/logout` |
| GET | `/api/auth/me` |
| POST | `/api/auth/mfa/disable` |
| POST | `/api/auth/mfa/enable` |
| POST | `/api/auth/mfa/recovery-codes` |
| POST | `/api/auth/mfa/setup` |
| GET | `/api/auth/mfa/status` |
| POST | `/api/auth/mfa/verify` |
| GET | `/api/auth/simple-captcha` |
| POST | `/api/auth/ws-ticket` |

### `/api/home`

| Method | Path |
|---|---|
| GET | `/api/home/summary` |

### `/api/infra`

| Method | Path |
|---|---|
| GET | `/api/infra/access` |
| PUT | `/api/infra/access/grant` |
| PUT | `/api/infra/access/networks` |
| PUT | `/api/infra/access/policy` |
| GET | `/api/infra/access/sessions` |
| POST | `/api/infra/access/sessions/{sess}/end` |
| GET | `/api/infra/alerts` |
| POST | `/api/infra/alerts/{aid}/ack` |
| GET | `/api/infra/overview` |
| GET, PUT | `/api/infra/rules` |
| GET, POST | `/api/infra/servers` |
| PUT, DELETE, GET | `/api/infra/servers/{sid}` |
| GET | `/api/infra/servers/{sid}/history` |
| POST | `/api/infra/servers/{sid}/host-key` |
| GET | `/api/infra/servers/{sid}/logs` |
| GET | `/api/infra/servers/{sid}/processes` |
| GET | `/api/infra/servers/{sid}/processes/{pid}` |
| POST | `/api/infra/servers/{sid}/processes/{pid}/signal` |
| GET | `/api/infra/servers/{sid}/services` |
| GET, POST | `/api/infra/servers/{sid}/services/{name}` |
| POST | `/api/infra/servers/{sid}/terminal-ticket` |
| GET, PUT | `/api/infra/settings` |
| POST | `/api/infra/test` |

### `/api/logs`

| Method | Path |
|---|---|
| GET | `/api/logs` |
| GET | `/api/logs/export` |

### `/api/monitoring`

| Method | Path |
|---|---|
| POST | `/api/monitoring/grafana-session` |
| GET | `/api/monitoring/snapshot` |

### `/api/remote`

| Method | Path |
|---|---|
| GET | `/api/remote/dl/{tok}` |
| GET | `/api/remote/servers` |
| GET | `/api/remote/servers/{sid}/files` |
| GET | `/api/remote/servers/{sid}/files/download` |
| POST | `/api/remote/servers/{sid}/files/link` |
| POST | `/api/remote/servers/{sid}/files/op` |
| POST | `/api/remote/servers/{sid}/files/upload` |
| POST | `/api/remote/servers/{sid}/ticket` |
| POST | `/api/remote/transfer` |

### `/api/workspace`

| Method | Path |
|---|---|
| GET | `/api/workspace/activity` |
| GET | `/api/workspace/audit` |
| GET | `/api/workspace/chat/channels` |
| POST | `/api/workspace/chat/dm` |
| GET | `/api/workspace/chat/file/{fid}` |
| GET | `/api/workspace/chat/g/{gid}/members` |
| PATCH, DELETE | `/api/workspace/chat/msg/{mid}` |
| POST | `/api/workspace/chat/msg/{mid}/forward` |
| POST | `/api/workspace/chat/msg/{mid}/pin` |
| POST | `/api/workspace/chat/msg/{mid}/react` |
| GET | `/api/workspace/chat/unread` |
| GET, POST | `/api/workspace/chat/{channel}/messages` |
| GET | `/api/workspace/chat/{channel}/pinned` |
| POST | `/api/workspace/chat/{channel}/read` |
| GET | `/api/workspace/chat/{channel}/search` |
| POST | `/api/workspace/chat/{channel}/upload` |
| DELETE | `/api/workspace/comments/{cid}` |
| GET, POST | `/api/workspace/groups` |
| GET, PATCH, DELETE | `/api/workspace/groups/{gid}` |
| GET | `/api/workspace/groups/{gid}/audit` |
| GET, POST | `/api/workspace/groups/{gid}/items` |
| POST | `/api/workspace/groups/{gid}/items/upload` |
| POST | `/api/workspace/groups/{gid}/members` |
| PATCH, DELETE | `/api/workspace/groups/{gid}/members/{uid}` |
| POST | `/api/workspace/groups/{gid}/shares` |
| POST | `/api/workspace/groups/{gid}/threads` |
| GET, DELETE | `/api/workspace/items/{iid}` |
| GET | `/api/workspace/items/{iid}/download` |
| POST | `/api/workspace/items/{iid}/imported` |
| GET | `/api/workspace/notifications` |
| POST | `/api/workspace/notifications/read` |
| GET | `/api/workspace/notifications/unread-count` |
| GET | `/api/workspace/overview` |
| GET, PUT | `/api/workspace/profile` |
| PUT, DELETE | `/api/workspace/profile/avatar` |
| GET | `/api/workspace/profiles/{uid}` |
| GET | `/api/workspace/profiles/{uid}/avatar` |
| GET | `/api/workspace/shares` |
| PATCH, DELETE | `/api/workspace/shares/{sid}` |
| GET | `/api/workspace/status` |
| GET | `/api/workspace/storage` |
| GET | `/api/workspace/storage/users` |
| PUT | `/api/workspace/storage/users/{uid}` |
| GET | `/api/workspace/threads` |
| GET, DELETE | `/api/workspace/threads/{tid}` |
| POST | `/api/workspace/threads/{tid}/comments` |
| POST | `/api/workspace/threads/{tid}/reopen` |
| POST | `/api/workspace/threads/{tid}/resolve` |
| GET | `/api/workspace/users` |

### `/internal/grafana-auth`

| Method | Path |
|---|---|
| GET | `/internal/grafana-auth` |
