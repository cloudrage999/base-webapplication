"""Admin-only access to Grafana through the app's own login.

Same pattern as the Redpanda browser (kafka_access.py):

1. An ADMIN clicks "Open Grafana" in the Monitoring tab -> POST /api/monitoring/grafana-session (bearer auth,
   admin only).  We mint an opaque cookie (HttpOnly, Secure, SameSite=Strict, Path=/grafana/) whose Redis record
   points at the admin's app session.
2. nginx protects /grafana/ with `auth_request` -> GET /internal/grafana-auth.  That re-checks that the cookie is
   known, the app session behind it is still alive AND the account is still an admin, then answers with the
   identity header nginx forwards to Grafana (Grafana "auth proxy" mode trusts it only from nginx's fixed address).
3. Grafana has its login form disabled, so there is no second password and no other way in.

Nothing here trusts a client-supplied identity header: nginx overwrites X-WEBAUTH-USER.
"""
from __future__ import annotations

import json
import os
import re
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request, Response

import auth
from auth import get_current_user

router = APIRouter()

COOKIE_NAME = "ms_grafana"
COOKIE_TTL = int(os.getenv("GRAFANA_COOKIE_TTL", "28800"))      # 8 h
_SAFE_NAME = re.compile(r"[^A-Za-z0-9_.-]")


def grafana_user(username: str, user_id: int) -> str:
    """Grafana login name for an app admin ("admin" maps to Grafana's built-in admin account)."""
    name = _SAFE_NAME.sub("_", str(username))[:40] or f"user{int(user_id)}"
    return name


async def _require_admin(current_user: dict = Depends(get_current_user)) -> dict:
    if current_user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Admin required")
    return current_user


@router.post("/api/monitoring/grafana-session")
async def open_grafana_session(request: Request, response: Response, current_user: dict = Depends(_require_admin)):
    rc = auth.ctl()
    if rc is None:
        raise HTTPException(503, "Session storage unavailable")
    auth_header = request.headers.get("authorization", "")
    app_token = auth_header.split(" ", 1)[1] if " " in auth_header else ""
    cookie = secrets.token_urlsafe(32)
    await rc.set(f"grafana:cookie:{cookie}", json.dumps({
        "user_id": int(current_user["user_id"]),
        "user": grafana_user(current_user.get("username", ""), current_user["user_id"]),
        "app_token": app_token,
    }), ex=COOKIE_TTL)
    response.set_cookie(COOKIE_NAME, cookie, max_age=COOKIE_TTL, path="/grafana/",
                        httponly=True, secure=True, samesite="strict")
    return {"url": "/grafana/"}


@router.get("/internal/grafana-auth")
async def grafana_auth(request: Request):
    """nginx auth_request target: 204 + identity header, or 401. Only admins ever pass."""
    rc = auth.ctl()
    cookie = request.cookies.get(COOKIE_NAME, "")
    if rc is None or not cookie or len(cookie) > 100:
        return Response(status_code=401)
    raw = await rc.get(f"grafana:cookie:{cookie}")
    if not raw:
        return Response(status_code=401)
    rec = json.loads(raw)
    sess_raw = await rc.get(f"session:{rec.get('app_token', '')}") if rec.get("app_token") else None
    sess = json.loads(sess_raw) if sess_raw else None
    # logout / expiry / demotion revokes Grafana access immediately
    if not sess or sess.get("role") != "admin" or int(sess.get("user_id", -1)) != int(rec["user_id"]):
        await rc.delete(f"grafana:cookie:{cookie}")
        return Response(status_code=401)
    return Response(status_code=204, headers={"X-Grafana-User": rec["user"]})
