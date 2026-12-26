"""TabGuard: the API of a tab an administrator turned off for a person is refused (403), shared parts stay available,
administrators and requests without a session pass through."""
import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("ENVIRONMENT", "development")
import tab_access  # noqa: E402


def test_routes_map_to_their_tab():
    assert tab_access.tab_of("GET", "/api/workspace/groups") == "team"
    assert tab_access.tab_of("POST", "/api/workspace/chat/g:1/messages") == "team"
    assert tab_access.tab_of("GET", "/api/logs") == "logs"
    assert tab_access.tab_of("GET", "/api/logs/export") == "logs"
    # shared: the top bar's profile and pictures, finding a colleague
    for p in ("/api/workspace/profile", "/api/workspace/profiles/3/avatar", "/api/workspace/users"):
        assert tab_access.tab_of("GET", p) is None, p
    # a prefix only matches whole path segments
    assert tab_access.tab_of("GET", "/api/logsx") is None
    assert tab_access.tab_of("GET", "/api/auth/me") is None


class _Redis:
    def __init__(self, sessions):
        self.s = sessions

    async def get(self, k):
        return self.s.get(k)


def _run(path, token=None, method="GET"):
    seen = {}

    async def inner(scope, receive, send):
        seen["reached"] = True
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    out = []

    async def send(m):
        out.append(m)

    async def receive():
        return {"type": "http.request", "body": b""}

    headers = [(b"authorization", f"Bearer {token}".encode())] if token else []
    scope = {"type": "http", "path": path, "method": method, "headers": headers}
    asyncio.run(tab_access.TabGuard(inner)(scope, receive, send))
    status = out[0]["status"]
    body = json.loads(out[1]["body"]) if status == 403 else None
    return status, body, seen.get("reached", False)


def test_a_turned_off_tab_is_refused(monkeypatch):
    import auth
    sessions = {"session:u1": json.dumps({"user_id": 7, "role": "user"}), "session:a1": json.dumps({"user_id": 1, "role": "admin"})}
    monkeypatch.setattr(auth, "ctl", lambda: _Redis(sessions))

    async def hidden_for(uid, role="user"):
        return [] if role == "admin" else ["logs"]
    monkeypatch.setattr(tab_access, "hidden_for", hidden_for)

    status, body, reached = _run("/api/logs", "u1")
    assert status == 403 and not reached and body["code"] == "tab_off" and body["tab"] == "logs" and "Logs" in body["detail"]
    assert _run("/api/workspace/groups", "u1")[0] == 200            # a tab that is on
    assert _run("/api/auth/me", "u1")[0] == 200                     # not tied to a tab
    assert _run("/api/logs", "a1")[0] == 200                        # administrators always have every tab
    assert _run("/api/logs")[0] == 200                              # no session: the endpoint itself answers 401
    assert _run("/api/logs", "unknown")[0] == 200                   # an unknown token: the endpoint answers 401


def test_a_failing_check_lets_the_request_through(monkeypatch):
    import auth

    class Broken:
        async def get(self, k):
            raise ConnectionError("redis down")
    monkeypatch.setattr(auth, "ctl", lambda: Broken())
    assert _run("/api/logs", "u1")[0] == 200


def test_the_cache_is_cleared_when_an_administrator_saves(monkeypatch):
    tab_access._cache[7] = (["logs"], 1e18)

    class Db:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def execute(self, *a, **k):
            return None

        async def commit(self):
            return None

    async def ensure():
        return None
    monkeypatch.setattr(tab_access, "_session", lambda: Db())
    monkeypatch.setattr(tab_access, "ensure", ensure)
    asyncio.run(tab_access.set_hidden(7, [], "admin"))
    assert 7 not in tab_access._cache
