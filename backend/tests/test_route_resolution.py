"""Routes are matched in registration order (main.py registers the most polled ones first). Whatever the order, every
route must still be reachable: a request built from a route's own path template has to land on that route, not on one
registered earlier whose pattern also fits."""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("ENVIRONMENT", "development")


def _routes(app):
    out = []

    def walk(rs):
        for r in rs:
            if hasattr(r, "original_router"):
                walk(r.original_router.routes)
            elif getattr(r, "methods", None) and hasattr(r, "endpoint"):
                out.append(r)
    walk(app.routes)
    return out


def _winner(app, method, path):
    scope = {"type": "http", "method": method, "path": path, "root_path": "", "app": app, "headers": [], "query_string": b"", "path_params": {}}
    for r in app.router.routes:
        mt, _child = r.matches(scope)
        if mt.name == "FULL":
            if hasattr(r, "original_router"):
                return r._match(scope)[2]
            return r
    return None


def test_every_route_is_reachable_from_its_own_template():
    import main
    app = main.app
    shadowed = []
    for r in _routes(app):
        path = re.sub(r"\{([^}:]+)(:([a-z]+))?\}", lambda m: "a/b" if m.group(3) == "path" else "7", r.path)
        for method in r.methods:
            w = _winner(app, method, path)
            if getattr(w, "endpoint", None) is not r.endpoint:
                shadowed.append(f"{method} {r.path} -> {getattr(w, 'path', w)}")
    assert not shadowed, "routes hidden behind earlier ones:\n" + "\n".join(shadowed)


def test_the_most_polled_routes_are_matched_first():
    import main
    first = []
    for r in main.app.router.routes:
        rs = r.original_router.routes if hasattr(r, "original_router") else [r]
        first.extend(getattr(x, "path", "") for x in rs)
    pos = {p: i for i, p in reversed(list(enumerate(first)))}
    for hot in ("/api/scenarios/capture/status", "/api/monitoring/snapshot", "/api/hubmetrics/live", "/api/orders/send_bulk/active"):
        assert pos[hot] < pos["/api/auth/me"], hot
