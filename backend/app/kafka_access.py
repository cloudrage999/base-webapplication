"""Per-user Redpanda/Kafka browser access through AKHQ.

Flow
----
1. A logged-in user clicks "Open Redpanda" in the dashboard.  The UI calls
   POST /api/kafka/session (normal bearer auth).  We mint an opaque cookie
   (HttpOnly, Secure, SameSite=Strict, Path=/akhq/) whose Redis record points
   at the user's app session.
2. nginx protects /akhq/ with `auth_request` -> GET /internal/akhq-auth.
   That checks the cookie AND that the app session behind it is still alive
   (so logout / expiry revokes Redpanda access), then answers with the
   identity headers nginx forwards to AKHQ (which only trusts nginx's IP).
3. AKHQ asks POST /internal/akhq-claims (shared bearer token, internal network
   only) what that principal may do.  A user gets read-only access to topics
   matching ^user_<id>_hub_ ; an admin gets everything.

Nothing here trusts a client-supplied identity header: nginx overwrites them.
"""
from __future__ import annotations

import hmac
import json
import os
import re
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse

import auth
from auth import get_current_user

router = APIRouter()

COOKIE_NAME = "ms_akhq"
COOKIE_TTL = int(os.getenv("AKHQ_COOKIE_TTL", "28800"))      # 8 h
_PRINCIPAL_RE = re.compile(r"\.u(\d+)$")
_SAFE_NAME = re.compile(r"[^A-Za-z0-9_-]")


def _claims_token() -> str:
    from config import read_secret
    return read_secret("AKHQ_CLAIMS_TOKEN")


def principal_for(user_id: int, username: str) -> str:
    """Display name AKHQ shows; the numeric suffix is what claims are keyed on."""
    return f"{_SAFE_NAME.sub('_', username)[:40]}.u{int(user_id)}"


def topic_pattern(user_id: int) -> str:
    # user_7_hub_ cannot match user 70's topics: the id is followed by "_hub_".
    return f"^user_{int(user_id)}_hub_.*$"


# Role names AKHQ 0.25.0 knows: "reader" is built in (read-only on topics, messages, consumer groups, nodes...);
# "ms-topic-reader" is defined in docker/akhq/application.yml (topics + messages only).
ROLE_ADMIN = "reader"
ROLE_USER = "ms-topic-reader"


def build_claims(user_id: int, role: str) -> dict:
    """AKHQ REST-claims response for one principal: {"groups": {<group>: [{role, patterns, clusters}]}}."""
    if role == "admin":
        # every topic of every user (read-only: nobody can delete or alter topics through AKHQ)
        return {"groups": {"ms-admin": [{"role": ROLE_ADMIN, "patterns": [".*"], "clusters": [".*"]}]}}
    return {"groups": {f"ms-user-{int(user_id)}": [
        {"role": ROLE_USER, "patterns": [topic_pattern(user_id)], "clusters": [".*"]},
    ]}}


@router.post("/api/kafka/session")
async def open_kafka_session(request: Request, response: Response,
                             current_user: dict = Depends(get_current_user)):
    rc = auth.ctl()
    if rc is None:
        raise HTTPException(503, "Session storage unavailable")
    auth_header = request.headers.get("authorization", "")
    app_token = auth_header.split(" ", 1)[1] if " " in auth_header else ""
    uid = int(current_user["user_id"])
    role = current_user.get("role", "user")
    principal = principal_for(uid, current_user.get("username", "user"))
    cookie = secrets.token_urlsafe(32)
    await rc.set(f"akhq:cookie:{cookie}", json.dumps(
        {"user_id": uid, "principal": principal, "role": role, "app_token": app_token}), ex=COOKIE_TTL)
    # claims are looked up by principal; keep that record as long as any cookie lives
    await rc.set(f"akhq:principal:{principal}", json.dumps(
        {"user_id": uid, "role": role}), ex=COOKIE_TTL + 3600)
    response.set_cookie(COOKIE_NAME, cookie, max_age=COOKIE_TTL, path="/akhq/",
                        httponly=True, secure=True, samesite="strict")
    return {"url": "/akhq/", "scope": "all topics" if role == "admin" else f"topics of user {uid}"}


@router.get("/internal/akhq-auth")
async def akhq_auth(request: Request):
    """nginx auth_request target: 204 + identity headers, or 401."""
    rc = auth.ctl()
    cookie = request.cookies.get(COOKIE_NAME, "")
    if rc is None or not cookie or len(cookie) > 100:
        return Response(status_code=401)
    raw = await rc.get(f"akhq:cookie:{cookie}")
    if not raw:
        return Response(status_code=401)
    rec = json.loads(raw)
    # the app session must still exist: logout / expiry revokes AKHQ access
    if not rec.get("app_token") or not await rc.exists(f"session:{rec['app_token']}"):
        await rc.delete(f"akhq:cookie:{cookie}")
        return Response(status_code=401)
    group = "ms-admin" if rec["role"] == "admin" else f"ms-user-{rec['user_id']}"
    return Response(status_code=204, headers={
        "X-Akhq-User": rec["principal"], "X-Akhq-Group": group})


@router.post("/internal/akhq-claims")
async def akhq_claims(request: Request):
    """Called by AKHQ (internal network) to resolve a principal's rights."""
    expected = _claims_token()
    given = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    if not expected or not hmac.compare_digest(given, expected):
        raise HTTPException(401, "bad token")
    body = await request.json()
    m = _PRINCIPAL_RE.search(str(body.get("username", "")))
    rc = auth.ctl()
    if not m or rc is None:
        return JSONResponse({"groups": {}})
    raw = await rc.get(f"akhq:principal:{body['username']}")
    if not raw:
        return JSONResponse({"groups": {}})
    rec = json.loads(raw)
    if str(rec["user_id"]) != m.group(1):
        return JSONResponse({"groups": {}})
    return JSONResponse(build_claims(rec["user_id"], rec["role"]))
