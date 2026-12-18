# backend/auth.py
import json
import os
import secrets
import logging
import asyncio
from datetime import datetime
from typing import Optional
import redis.asyncio as redis
from fastapi import HTTPException, Depends, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from passlib.context import CryptContext
from sqlalchemy import select, desc
from config import settings

logger = logging.getLogger(__name__)

# Password hashing context for UI login
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

security = HTTPBearer()
redis_client: Optional[redis.Redis] = None        # DATA plane: orders, stats, batch files, market-view cache
control_redis: Optional[redis.Redis] = None       # CONTROL plane: sessions, tickets, placement, login gate, captcha, config sync, chat push


def ctl() -> Optional[redis.Redis]:
    """The control-plane Redis. The SAME client as the data plane unless CONTROL_REDIS_URL is set (architecture review C2: a data
    instance that hits maxmemory must not take sessions and placement down with it)."""
    return control_redis if control_redis is not None else redis_client


async def init_redis():
    """
    Initialize Redis connection. URL is resolved via app_config
    (database value -> env var -> default) rather than reading
    settings.REDIS_URL directly, so it is editable from the Configuration
    tab's System Configuration section without touching .env.
    """
    global redis_client, control_redis
    try:
        from app_config import get_config
        redis_url = await get_config("REDIS_URL")
        from config import inject_password
        redis_url = inject_password(redis_url, settings.REDIS_PASSWORD)
    except Exception as e:
        logger.warning(f"app_config unavailable during Redis init, using fallback: {e}")
        redis_url = settings.REDIS_URL

    try:
        # SCALABILITY (2026-08, multi-user audit): Redis is the hottest
        # shared resource in this app by far -- every order send, stats
        # update, session lookup, and websocket auth check goes through
        # it, for every user. redis.from_url() without max_connections
        # defaults to an UNBOUNDED pool -- functionally fine most of the
        # time, but under a burst of concurrent activity (many users
        # firing fast bulk sends at once) it can grow connections
        # unpredictably, which is the opposite of what you want when
        # you have deliberately given this deployment generous resources
        # and want its behavior to stay predictable under load.
        #
        # RAISED to 500 from an initial 200 (2026-09): 200 turned out to
        # be too low against a PRE-EXISTING pattern elsewhere in this app
        # (MMTPManager.on_response spawns one unbounded asyncio task per
        # incoming hub response, no concurrency cap) -- during a fast bulk
        # send, response bursts of hundreds+ within a short window could
        # exceed 200 concurrent Redis operations, and this client raises
        # ConnectionError immediately rather than queuing once the cap is
        # hit. Real fix for THAT is the semaphore now added around
        # MMTPManager._handle_response (bounds concurrent Redis-touching
        # work to 100 regardless of burst size) -- this higher ceiling is
        # the backstop behind it, covering everything else concurrently
        # sharing this same pool (every other user's activity, market
        # view polling, etc.), not the primary defense by itself.
        # Raise further via REDIS_MAX_CONNECTIONS in the environment if
        # 500 concurrent connections ever isn't enough for your real
        # user count.
        import os
        max_conn = int(os.getenv("REDIS_MAX_CONNECTIONS", "500"))
        # BlockingConnectionPool: when every connection is busy a caller WAITS for one (up to REDIS_POOL_WAIT_S) instead of
        # failing at once with "Too many connections" -- a 2,000-user load test hit exactly that (503s) with the plain pool.
        redis_client = redis.Redis(connection_pool=redis.BlockingConnectionPool.from_url(
            redis_url, decode_responses=True, max_connections=max_conn, timeout=float(os.getenv("REDIS_POOL_WAIT_S", "5"))))
        await redis_client.ping()
        print(f"Redis connected (max_connections={max_conn})")
    except Exception as e:
        print(f"Redis connection failed: {e}")
        redis_client = None
    control_redis = None
    ctl_url = os.getenv("CONTROL_REDIS_URL", "").strip()
    if ctl_url:
        try:
            from config import inject_password
            # small pool and short timeouts: control traffic is tiny and must fail fast, never queue behind data traffic
            control_redis = redis.Redis(connection_pool=redis.BlockingConnectionPool.from_url(
                inject_password(ctl_url, settings.REDIS_PASSWORD), decode_responses=True, max_connections=int(os.getenv("CONTROL_REDIS_MAX_CONNECTIONS", "200")),
                timeout=float(os.getenv("CONTROL_REDIS_POOL_WAIT_S", "2")), socket_timeout=2.0, socket_connect_timeout=2.0, health_check_interval=15))
            await control_redis.ping()
            print("Control-plane Redis connected (sessions / placement / login gate are separate from order data)")
        except Exception as e:
            print(f"Control-plane Redis connection failed ({e}); falling back to the data Redis")
            control_redis = None

def _hash_password_sync(password: str) -> str:
    return pwd_context.hash(password)

def _verify_password_sync(plain_password: str, hashed_password: str) -> bool:
    return pwd_context.verify(plain_password, hashed_password)

async def hash_password(password: str) -> str:
    """
    Hash password for UI login (bcrypt).

    ASYNC (2026-09, multi-user performance fix): bcrypt is DELIBERATELY
    CPU-expensive by design (~100-300ms+ per call at this app's work
    factor, often more under load) -- that's the entire point of using it
    for password storage. Every call site for this function (and
    verify_password below) runs inside an `async def` request handler, on
    this app's single shared asyncio event loop (uvicorn --workers 1,
    required by the in-process session state -- see Dockerfile).
    Calling passlib's hash()/verify() directly and synchronously, as this
    used to, blocks that ONE shared event loop for the FULL bcrypt
    duration on every single login, password change, admin password
    reset, and user creation -- freezing every other concurrently
    connected user's real-time activity (order sends, incoming responses,
    WebSocket pushes) for that entire window, not just the one request
    doing the hashing. With several users active at once, this alone
    reproduces "everything gets slow when another user logs in" almost
    exactly as reported, independent of anything else in the app.
    is_password_reused() (below) made this WORSE on every password
    change specifically: it calls verify_password in a loop, up to 5
    times sequentially, for the password-history check -- up to 5x this
    same blocking cost back to back, on one request.
    run_in_executor moves the actual bcrypt computation onto a worker
    thread; bcrypt's C extension releases the GIL while it works, so the
    event loop is genuinely free to keep servicing every other user's
    I/O concurrently instead of stalling behind it.
    """
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, _hash_password_sync, password)

async def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify UI login password. ASYNC -- see hash_password()'s docstring
    just above for why this matters and what it fixes."""
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, _verify_password_sync, plain_password, hashed_password)

# Session hardening (2026-11 security review). Both default ON, both can be switched off per deployment in .env:
#   SESSION_BIND_IP=0   -- do not tie a session to the IP it was created from
#   SESSION_SINGLE=1    -- end the user's other sessions on every new sign-in (default off: many systems allowed)
_FLAG_OFF = ("0", "false", "no", "off")


def session_bind_ip() -> bool:
    return os.getenv("SESSION_BIND_IP", "1").strip().lower() not in _FLAG_OFF


def session_single() -> bool:
    # 2026-11: default OFF. A user (admin or not) may be signed in from as many systems as they like; every extra sign-in is
    # written to the audit log with its IP (see active_sessions() and routers/auth.py). Set SESSION_SINGLE=1 to restore the old rule.
    return os.getenv("SESSION_SINGLE", "0").strip().lower() in ("1", "true", "yes", "on")


def request_ip(request) -> str:
    """The real client IP. nginx sets X-Real-IP to the TCP peer and overwrites X-Forwarded-For, so neither can be forged."""
    if request is None:
        return ""
    real = request.headers.get("x-real-ip")
    if real:
        return real.strip()
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[-1].strip()
    return request.client.host if request.client else ""


async def active_sessions(user_id: int) -> list:
    """Other live sessions of this user: [{'ip':..., 'created_at':...}]. Dead index entries (expired keys) are pruned."""
    c = ctl()
    if not c:
        return []
    out = []
    try:
        toks = [t.decode() if isinstance(t, bytes) else t for t in await c.smembers(f"user_sessions:{user_id}")]
        if not toks:
            return []
        vals = await c.mget([f"session:{t}" for t in toks])
        dead = []
        for t, v in zip(toks, vals):
            if not v:
                dead.append(t)
                continue
            try:
                d = json.loads(v)
                out.append({"ip": d.get("ip", ""), "created_at": d.get("created_at", "")})
            except Exception:
                pass
        if dead:
            await c.srem(f"user_sessions:{user_id}", *dead)
    except Exception:
        logger.debug("active_sessions failed", exc_info=True)
    return out


async def create_token(user_id: int, username: str, role: str, must_change_password: bool = False, ip: str = "", mfa_enroll: bool = False) -> str:
    """Create session token and store in Redis. A fresh random ID is issued on EVERY login (session fixation is impossible: the
    client never chooses it). With SESSION_SINGLE on, every earlier session of the same user is revoked first."""
    if session_single() and ctl():
        try:
            old = await ctl().smembers(f"user_sessions:{user_id}")
            keys = [f"session:{t.decode() if isinstance(t, bytes) else t}" for t in old]
            if keys:
                await ctl().unlink(*keys)
            await ctl().unlink(f"user_sessions:{user_id}")
        except Exception:
            logger.warning("single-session revoke failed", exc_info=True)
    # "<user_id>.<random>": the numeric prefix is what nginx hashes on
    # (see nginx.conf "ROUTING KEY = USER") so all of a user's tokens reach
    # the same backend process, which is where their hub sockets live.
    # PLACEMENT (2026-10): when load-aware placement is on, the token is
    # "<slot>.<user_id>.<random>" and nginx routes by the slot; otherwise (or if no
    # backend heartbeat is visible) the legacy "<user_id>.<random>" form is issued
    # and nginx falls back to its consistent hash. See placement.py.
    import placement as _placement
    slot = await _placement.pick_slot(ctl(), user_id)
    token = _placement.make_token(slot, user_id, secrets.token_urlsafe(32))
    session_data = {
        "user_id": user_id,
        "username": username,
        "role": role,
        "must_change_password": must_change_password,
        "mfa_enroll": mfa_enroll,                 # the MFA policy covers this person, who has not enrolled yet: enrolment only
        "created_at": datetime.utcnow().isoformat(),
        "ip": ip or "",
    }

    if ctl():
        # per-user index (tools-usage review #3): revoking a user is one SMEMBERS + UNLINK, never a keyspace scan
        pipe = ctl().pipeline()
        pipe.set(f"session:{token}", json.dumps(session_data), ex=86400)  # 24 hours
        pipe.sadd(f"user_sessions:{user_id}", token)
        pipe.expire(f"user_sessions:{user_id}", 86400 + 3600)
        await pipe.execute()
    else:
        print("Warning: Using in-memory session storage")

    if role == "admin":
        # The first administrator is created straight in the database (manage.sh reset-admin, the installer), not through the
        # API: put them in the Team Workspace "Administrators" group at their first sign-in. Idempotent; never delays sign-in.
        try:
            from workspace import defaults as _ws_defaults
            asyncio.get_running_loop().create_task(_ws_defaults.on_user_created(user_id, username, role))
        except Exception:
            pass
    return token

# Endpoints a user with must_change_password=True is still allowed to hit --
# everything else is blocked server-side until they change their password.
# This is enforced here (not just in the frontend) so a stolen/curious
# token can't be used to bypass the forced-reset flow via direct API calls.
_PASSWORD_CHANGE_ALLOWLIST = {
    "/api/auth/change-password",
    "/api/auth/logout",
}
# ... and what a session that must enrol in multi-factor sign-in may reach (MFA_REQUIRED policy, mfa.py)
_MFA_ENROLL_ALLOWLIST = {
    "/api/auth/mfa/status", "/api/auth/mfa/setup", "/api/auth/mfa/enable", "/api/auth/logout", "/api/auth/change-password", "/api/auth/me",
}


async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    request: Request = None,
) -> dict:
    """Validate token and return user session data"""
    token = credentials.credentials

    if ctl():
        _p = ctl().pipeline()
        _p.get(f"session:{token}")
        _p.ttl(f"session:{token}")
        session_json, _ttl = await _p.execute()
        if not session_json:
            raise HTTPException(status_code=401, detail="Invalid or expired token")
        session = json.loads(session_json)
        # IP binding: a token replayed from another address is dead (and removed), not merely refused once.
        if request is not None and session_bind_ip() and session.get("ip"):
            _cur = request_ip(request)
            if _cur and _cur != session["ip"]:
                logger.warning("session for user %s used from %s, created from %s -- revoked", session.get("user_id"), _cur, session["ip"])
                try:
                    await ctl().unlink(f"session:{token}")
                except Exception:
                    pass
                raise HTTPException(status_code=401, detail="Invalid or expired token")
        # Sliding expiry: an active user is not logged out mid-session. The TTL is
        # refreshed at most once per 12 h of activity (one extra write, not one per request).
        if isinstance(_ttl, int) and 0 < _ttl < 43200:
            try:
                await ctl().expire(f"session:{token}", 86400)
            except Exception:
                logger.debug("session TTL refresh failed", exc_info=True)
    else:
        raise HTTPException(status_code=401, detail="Session storage unavailable")

    if session.get("must_change_password") and request is not None:
        if request.url.path not in _PASSWORD_CHANGE_ALLOWLIST:
            raise HTTPException(status_code=403, detail="password_change_required")
    if session.get("mfa_enroll") and request is not None and request.url.path not in _MFA_ENROLL_ALLOWLIST:
        raise HTTPException(status_code=403, detail="mfa_enrollment_required")

    try:
        request.state.audit_user = session          # for the request-audit middleware (who changed what)
    except AttributeError:
        pass                                        # no request (direct calls) or a request object without state
    return session


async def apply_role_to_sessions(user_id: int, role: str) -> int:
    """Role change applies at once: rewrite the role inside every live session of the user (keeps its TTL). Authorisation reads the
    role from the session, so the new rights (or the loss of them) take effect on the very next request, on every backend."""
    c = ctl()
    if not c:
        return 0
    n = 0
    try:
        for t in await c.smembers(f"user_sessions:{user_id}"):
            t = t.decode() if isinstance(t, bytes) else t
            key = f"session:{t}"
            raw = await c.get(key)
            if not raw:
                continue
            d = json.loads(raw)
            d["role"] = role
            ttl = await c.ttl(key)
            await c.set(key, json.dumps(d), ex=ttl if isinstance(ttl, int) and ttl > 0 else 86400)
            n += 1
    except Exception:
        logger.warning("apply_role_to_sessions failed", exc_info=True)
    return n


async def revoke_all_user_access(user_id: int) -> dict:
    """After ANY password change/reset: cut off every session token AND every 'remember this device' token of that user, so a
    stolen session or a remembered browser cannot outlive the old password. (The docstring of remember_device always promised
    this on password change; nothing actually called it.)  Returns counts for the audit trail."""
    out = {"sessions": 0, "devices": 0}
    c = ctl()
    if not c:
        return out
    try:
        toks = await c.smembers(f"user_sessions:{user_id}")
        keys = [f"session:{t.decode() if isinstance(t, bytes) else t}" for t in toks]
        if keys:
            await c.unlink(*keys)
        await c.unlink(f"user_sessions:{user_id}")
        out["sessions"] = len(keys)
    except Exception:
        logger.warning("revoke_all_user_access: session revoke failed", exc_info=True)
    try:
        import remember_device as _rd
        out["devices"] = await _rd.revoke_all(c, user_id)
    except Exception:
        logger.warning("revoke_all_user_access: device revoke failed", exc_info=True)
    return out


async def revoke_token(token: str):
    """Revoke a token (logout)"""
    if ctl():
        await ctl().delete(f"session:{token}")


# =============================================================================
# PASSWORD HISTORY (last-N hashes, prevents immediate reuse on forced reset)
# =============================================================================

async def record_password_history(db, user_id: int, password_hash: str, keep: int = 5) -> None:
    from models import PasswordHistory
    db.add(PasswordHistory(user_id=user_id, password_hash=password_hash))
    await db.flush()

    result = await db.execute(
        select(PasswordHistory)
        .where(PasswordHistory.user_id == user_id)
        .order_by(desc(PasswordHistory.created_at))
    )
    rows = result.scalars().all()
    for old_row in rows[keep:]:
        await db.delete(old_row)


async def is_password_reused(db, user_id: int, new_plain_password: str, check_last: int = 5) -> bool:
    from models import PasswordHistory
    result = await db.execute(
        select(PasswordHistory)
        .where(PasswordHistory.user_id == user_id)
        .order_by(desc(PasswordHistory.created_at))
        .limit(check_last)
    )
    rows = result.scalars().all()
    if not rows:
        return False
    # PERF (2026-09): these up-to-5 checks are independent (each just
    # compares the new password against one stored hash), so run them
    # concurrently rather than one at a time -- each still costs a real
    # bcrypt verification, but they now overlap instead of stacking, so a
    # password change no longer pays 5x the single-check latency serially.
    # No longer blocks OTHER users either way now that verify_password
    # itself is offloaded (see its own docstring) -- this is purely about
    # not making the REQUESTING user wait 5 bcrypt rounds back to back.
    results = await asyncio.gather(*[
        verify_password(new_plain_password, row.password_hash) for row in rows
    ])
    return any(results)
