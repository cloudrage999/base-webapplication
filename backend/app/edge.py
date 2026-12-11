"""ApiEdge: one pure-ASGI middleware for every /api response (replaces two @app.middleware("http") layers, whose
BaseHTTPMiddleware machinery cost CPU on every request; a load test showed the slot saturating on the per-request overhead).

  * Cache-Control: no-store / Pragma: no-cache on API responses that set no caching of their own (account data must not be
    cached by browsers or proxies).
  * Change audit: every POST / PUT / PATCH / DELETE under /api by a signed-in person is written to the audit log as
    `api_change` (who, method, path, result code, duration) unless the endpoint already wrote its own, richer entry
    (audit_log.request_marker) or the route is in SKIP.
"""
import time

import audit_log

CHANGE = frozenset((b"POST", b"PUT", b"PATCH", b"DELETE"))
SKIP = frozenset({
    "/api/orders/send", "/api/orders/send_structured", "/api/orders/send_batch", "/api/messages/parse", "/api/messages/build",
    "/api/msggen/build", "/api/msggen/parse", "/api/admin-data/parse", "/api/admin-data/preview", "/api/auth/ws-ticket",
    "/api/auth/refresh", "/api/qb/preview", "/api/remote/servers/{sid}/ticket", "/api/infra/servers/{sid}/terminal-ticket",
    "/api/workspace/chat/{channel}/read", "/api/scenarios/capture/marker", "/api/dbcompare/runs/preflight",
    "/api/remote/servers/{sid}/files/link",
})
_NO_STORE = [(b"cache-control", b"no-store"), (b"pragma", b"no-cache")]


class ApiEdge:
    def __init__(self, app, ip_of=None):
        self.app, self.ip_of = app, ip_of

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            return await self.app(scope, receive, send)
        code = [0]

        async def send_wrapped(msg):
            if msg["type"] == "http.response.start":
                code[0] = msg["status"]
                hs = msg.get("headers") or []
                if not any(k.lower() == b"cache-control" for k, _ in hs):
                    msg = {**msg, "headers": list(hs) + _NO_STORE}
            await send(msg)

        if scope["method"].encode() not in CHANGE:
            return await self.app(scope, receive, send_wrapped)
        marker: dict = {}
        tok = audit_log.request_marker.set(marker)
        t0 = time.perf_counter()
        try:
            await self.app(scope, receive, send_wrapped)
        finally:
            audit_log.request_marker.reset(tok)
            try:
                u = (scope.get("state") or {}).get("audit_user")
                tpl = getattr(scope.get("route"), "path", None) or scope["path"]
                if u and not marker.get("n") and tpl not in SKIP:
                    ip = None
                    if self.ip_of is not None:
                        from starlette.requests import Request
                        ip = self.ip_of(Request(scope))
                    audit_log.write_audit_background(
                        u.get("user_id"), u.get("username"), "api_change",
                        f"{scope['method']} {scope['path']} -> {code[0]} ({int((time.perf_counter() - t0) * 1000)} ms)"[:900],
                        ip, "warning" if code[0] >= 400 else "info")
            except Exception:
                pass
