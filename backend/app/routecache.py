"""Route-match cache for FastAPI (measured: route matching was ~15% of the CPU of a backend slot under load, because every
request walks several hundred routes, two levels deep: the app's routes, then each included router's candidates).

For a given request type, method and EXACT path, the route that fully matched first last time is still the first full
match: matching depends only on those, and the route list does not change while serving (a change bumps the router's
routes version, which empties the cache). So a hit checks one route instead of all of them; a miss, or a cached route that
no longer matches, falls back to FastAPI's own scan. Paths with ids make many keys: the cache is bounded and simply cleared
when full.  Disable with ROUTE_CACHE=0.
"""
import os
import time

from fastapi import routing as fr
from starlette.routing import Match

MAX = int(os.getenv("ROUTE_CACHE_SIZE", "50000"))


def _check_candidate(scope, candidate):
    """One iteration of fastapi.routing._IncludedRouter._match's loop (0.142): (match, child_scope, route, route_context)."""
    if isinstance(candidate, fr._IncludedRouter):
        match, child_scope = candidate.matches(scope)
        return match, child_scope, candidate, None
    if isinstance(candidate.original_route, fr.APIRoute):
        fastapi_scope = fr._get_fastapi_scope(scope)
        previous = fastapi_scope.get(fr._FASTAPI_EFFECTIVE_ROUTE_CONTEXT_KEY, fr._SCOPE_MISSING)
        fastapi_scope[fr._FASTAPI_EFFECTIVE_ROUTE_CONTEXT_KEY] = candidate
        try:
            match, child_scope = candidate.original_route.matches(scope)
        finally:
            fr._restore_fastapi_scope_key(scope, fr._FASTAPI_EFFECTIVE_ROUTE_CONTEXT_KEY, previous)
        return match, child_scope, candidate.original_route, candidate
    match, child_scope = candidate.matches(scope)
    return match, child_scope, candidate.starlette_route or candidate.original_route, candidate


def install(app) -> bool:
    if os.getenv("ROUTE_CACHE", "1") == "0":
        return False
    needed = ("_IncludedRouter", "_get_fastapi_scope", "_FASTAPI_EFFECTIVE_ROUTE_CONTEXT_KEY", "_SCOPE_MISSING",
              "_restore_fastapi_scope_key", "_route_selected", "APIRoute")
    if not all(hasattr(fr, n) for n in needed) or not hasattr(fr._IncludedRouter, "_match"):
        return False                                   # another FastAPI version: keep its own matching, untouched

    # ---- level 2: an included router's candidates (a class-level patch: installed once per process)
    orig_match = getattr(fr._IncludedRouter._match, "_ms_orig", fr._IncludedRouter._match)

    def cached_match(self, scope):
        if scope.get("type") not in ("http", "websocket"):
            return orig_match(self, scope)
        # effective_candidates() walks every nested router for its version on each call (measured: 1.2 s per 60k requests);
        # the candidate list only changes when routes are added, so it is re-checked at most once a second
        now = time.monotonic()
        c = self.__dict__.get("_ms_cache")
        if c is None or now - c[2] > 1.0:
            cands = self.effective_candidates()
            c = (cands, c[1] if c is not None and c[0] is cands else {}, now)
            self.__dict__["_ms_cache"] = c
        cands = c[0]
        key = (scope["type"], scope.get("method"), scope["path"])
        i = c[1].get(key)
        if i is not None and i < len(cands):
            res = _check_candidate(scope, cands[i])
            if res[0] == Match.FULL:
                return res
        for i, cand in enumerate(cands):                # the original scan, remembering which candidate matched
            res = _check_candidate(scope, cand)
            if res[0] == Match.FULL:
                if len(c[1]) >= MAX:
                    c[1].clear()
                c[1][key] = i
                return res
        return orig_match(self, scope)                  # partial / none: FastAPI's own handling
    cached_match._ms_orig = orig_match
    fr._IncludedRouter._match = cached_match

    # ---- level 1: the application's routes
    router = app.router
    orig_app = router.app
    cache: dict = {}
    state = {"ver": None}

    async def cached_app(scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            routes = router.routes
            now = time.monotonic()
            if now - state.get("at", 0) > 1.0:          # the routes version walks every router: checked once a second
                ver = (id(routes), len(routes), getattr(router, "_get_routes_version", lambda: 0)())
                if state["ver"] != ver:
                    cache.clear()
                    state["ver"] = ver
                state["at"] = now
            key = (scope["type"], scope.get("method"), scope["path"])
            i = cache.get(key)
            if i is None:
                for j, route in enumerate(routes):
                    m, _ = route.matches(scope)
                    if m == Match.FULL:
                        i = j
                        if len(cache) >= MAX:
                            cache.clear()
                        cache[key] = j
                        break
                    if m == Match.PARTIAL:
                        break                           # partial handling stays FastAPI's own
            if i is not None and i < len(routes):
                route = routes[i]
                match, child_scope = route.matches(scope)
                if match == Match.FULL:
                    scope.setdefault("router", router)
                    scope.update(child_scope)
                    fr._route_selected(scope=scope, path=getattr(route, "path_format", None), mount=isinstance(route, fr.routing.Mount))
                    await route.handle(scope, receive, send)
                    return
        await orig_app(scope, receive, send)

    router.app = cached_app
    if getattr(router, "middleware_stack", None) == orig_app:
        router.middleware_stack = cached_app
    return True
