# ruff: noqa: F401
import os
import time
import threading
import sys
import collections
import ipaddress
import json
import secrets
import orjson  # PERFORMANCE (2026-09): faster drop-in serializer for the
# per-response WebSocket push hot path (WebSocketManager._flush_user) --
# same reasoning as session_manager.py's own use of it, see that file's
# import comment for the compatibility verification.

def _fast_dumps_str(obj) -> str:
    """orjson with a stdlib fallback (see session_manager._fast_dumps)."""
    try:
        return orjson.dumps(obj, option=orjson.OPT_NON_STR_KEYS).decode()
    except Exception:
        return json.dumps(obj)
import asyncio
import socket
import logging
import concurrent.futures
from datetime import datetime, timezone
from typing import Dict, Optional
from pathlib import Path

from fastapi import FastAPI, WebSocket, HTTPException, Depends, WebSocketDisconnect, status, Request
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.responses import Response
from pydantic import BaseModel, validator, Field
import uvicorn
from sqlalchemy import select, func

from config import settings, kafka_api_version
from database import AsyncSessionLocal
from models import User, HubConfig, OrderCounter, UserDbConfig, AuditLog, PasswordHistory, AppConfig
import auth
from auth import (
    init_redis, create_token, active_sessions, get_current_user, revoke_token,
    security, hash_password, verify_password,
    record_password_history, is_password_reused,
)
from security_utils import (
    validate_password_strength, validate_username, PasswordPolicyError,
    check_login_gate, note_login_failure, note_login_success,
    verify_captcha,
    generate_simple_captcha, verify_simple_captcha,
)
import audit_log
import mfa as _mfa
import app_config as app_config_module
from mmtp_service.dynamic_sender import DynamicMMTPSender
from mmtp_service.dynamic_receiver import DynamicMMTPReceiver
from mmtp_service import hubd_client as _hubd_client
from session_manager import TradingSessionManager, session_manager as global_session_manager
from sle_message_parser import (
    get_message_structure,
    parse_message,
    build_message,
    get_message_size_info,
    detect_message_type,
    MESSAGE_REGISTRY,
    FieldType
)
from oracle_refdata import (
    UserOracleCredentials, BoundOracleRefData, ensure_thick_mode, ensure_oracle_client,
    client_info as oracle_client_info,
    test_connection as oracle_test_connection,
)
from order_generator import generate_orders as generate_orders_impl, DISTRIBUTION_INFO
import cpu_pool
from fastapi.responses import PlainTextResponse
from io import StringIO

try:
    from kafka import KafkaProducer
    HAS_KAFKA = True
except ImportError:
    HAS_KAFKA = False
    logging.warning("Kafka not available")

logger = logging.getLogger("main")   # same logger name as before the split, so log filters keep working

from fastapi import APIRouter
from deps import require_admin
from auth import ctl as _ctl

from schemas import ChangePasswordRequest, DeviceLoginRequest, TokenResponse, UserLogin

router = APIRouter()


class _MainProxy:
    """Late-bound access to runtime objects owned by main.py (created at startup). Resolved at call time: no import cycle,
    and tests that monkeypatch `main.<name>` keep working."""
    def __getattr__(self, name):
        return getattr(sys.modules["main"], name)


_main = _MainProxy()

# === AUTH ===

def _note_other_systems(user, ip: str, others: list) -> None:
    """The person already signed in elsewhere sees (Logs tab) that the account was just opened from another system, with its IP.
    Admins see the same rows for every account. Written for any role; nothing here ends the other sessions."""
    if not others:
        return
    ips = sorted({o.get("ip") or "?" for o in others})
    audit_log.write_audit_background(
        user.id, user.username, "login_other_system",
        detail=f"Signed in from another system: {ip or '?'}. Already active from: {', '.join(ips)} ({len(others)} session{'s' if len(others) != 1 else ''}).",
        ip_address=ip, severity="warning")


def _client_ip(request: Request) -> str:
    # nginx sets X-Real-IP to the TCP peer ($remote_addr) and OVERWRITES
    # X-Forwarded-For with it, so neither can be forged by the client.
    # (Previously the first X-Forwarded-For entry was trusted while nginx
    # merely APPENDED to whatever the client sent, so a client could pick
    # its own "IP" and dodge the per-IP login rate limit.)
    real = request.headers.get("x-real-ip")
    if real:
        return real.strip()
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[-1].strip()
    return request.client.host if request.client else "unknown"


@router.get("/api/auth/captcha-config")
async def captcha_config():
    """Public endpoint so the login page knows whether/how to render a
    captcha. Only the PUBLIC site key is ever returned here.

    mode="hcaptcha"  -- an admin has configured a real hCaptcha secret key
                        in Configuration -> System Configuration. Preferred
                        when available (real bot-resistance).
    mode="simple"    -- no hCaptcha key configured. Falls back to a
                        self-hosted arithmetic challenge (see
                        security_utils.generate_simple_captcha) so captcha
                        protection works out of the box with zero setup.
    """
    mode = await _captcha_mode()
    site_key = await app_config_module.get_config("CAPTCHA_SITE_KEY") if mode == "hcaptcha" else None
    return {"enabled": True, "mode": mode, "site_key": site_key}


HC_DOWN_KEY = "captcha:hcaptcha_down"


async def _captcha_mode() -> str:
    """'hcaptcha' when an administrator configured BOTH keys and the provider answered recently; otherwise the self-hosted
    picture. A secret without a site key used to make the server demand a token the page could never produce: after one typo,
    nobody could sign in."""
    secret = await app_config_module.get_config("CAPTCHA_SECRET_KEY")
    site = await app_config_module.get_config("CAPTCHA_SITE_KEY")
    if not (secret and site):
        return "simple"
    rc = _ctl()
    try:
        if rc and await rc.exists(HC_DOWN_KEY):
            return "simple"
    except Exception:
        pass
    return "hcaptcha"


@router.get("/api/auth/login-state")
async def login_state(request: Request):
    """What the login page must show BEFORE the first click: whether this network address already has a recorded failure
    (captcha required) or is locked out. Keyed by the caller's IP only, so it reveals nothing about any username.
    Without it a page refresh forgot the captcha requirement and the next attempt was refused for 'captcha failed'."""
    gate = await check_login_gate(_ctl(), "", _client_ip(request))
    return {"captcha_required": gate.captcha_required, "locked": gate.locked, "lock_seconds": gate.lock_ttl}


@router.get("/api/auth/simple-captcha")
async def simple_captcha(request: Request):
    """A fresh self-hosted picture challenge (public: needed before login). Bound to the caller's address, one-shot, and limited
    per address so nobody can fill Redis with challenges. The code is never sent: only its picture."""
    from security_utils import CaptchaRateLimited
    try:
        challenge_id, image = await generate_simple_captcha(_ctl(), _client_ip(request))
    except CaptchaRateLimited:
        raise HTTPException(status_code=429, detail="Too many new codes requested. Wait a minute.", headers={"Retry-After": "60"})
    return JSONResponse({"challenge_id": challenge_id, "image": image, "length": 5,
                         "question": "Type the characters in the picture"}, headers={"Cache-Control": "no-store"})


def _locked(seconds: int) -> HTTPException:
    seconds = max(1, int(seconds or 1))
    return HTTPException(status_code=429, detail=f"Too many failed attempts. Try again in {seconds} seconds.", headers={"Retry-After": str(seconds)})


async def _failed(redis_client, username: str, ip: str, user_id, detail: str, http_detail: str, code: int = 401):
    """One failed attempt: counted on both counters, audited, answered. When it trips the lock, the answer says how long."""
    count, locked = await note_login_failure(redis_client, username, ip)
    _main.LOGIN_RESULTS.labels("failed").inc()
    audit_log.write_audit_background(user_id, username, "login_failed", detail=f"attempt {count}: {detail}", ip_address=ip, severity="warning")
    if locked:
        gate = await check_login_gate(redis_client, username, ip)
        raise _locked(gate.lock_ttl)
    raise HTTPException(status_code=code, detail=http_detail, headers={"X-Captcha-Required": "1"})


@router.post("/api/auth/login", response_model=TokenResponse)
async def login(user_login: UserLogin, request: Request):
    ip = _client_ip(request)
    redis_client = _ctl()
    typed = user_login.username
    uname = typed.strip()                          # a pasted/auto-filled trailing space must not make a correct login fail
    key_name = uname.lower()                       # "Alice" and "alice" share one failure counter

    # The gate is evaluated per username+IP AND per IP (security_utils.check_login_gate): a wrong username followed by the right
    # one does not start from a clean counter, and spraying many usernames from one address is throttled.
    gate = await check_login_gate(redis_client, key_name, ip)
    if gate.locked:
        _main.LOGIN_RESULTS.labels("locked").inc()
        audit_log.write_audit_background(None, uname, "login_locked_out", detail=f"Login blocked, {gate.lock_ttl}s remaining", ip_address=ip, severity="warning")
        raise _locked(gate.lock_ttl)

    captcha_passed = False
    if gate.captcha_required:
        if user_login.simple_captcha_id:
            # the self-hosted picture: the default, and the fallback while hCaptcha is unreachable (only then is it accepted
            # in hCaptcha mode, so nobody can pick the self-hosted one to dodge the stronger provider)
            if await _captcha_mode() == "hcaptcha":
                captcha_ok = False
            else:
                captcha_ok = await verify_simple_captcha(redis_client, user_login.simple_captcha_id, user_login.simple_captcha_answer, ip)
        else:
            secret_key = await app_config_module.get_config("CAPTCHA_SECRET_KEY")
            captcha_ok = await verify_captcha(user_login.captcha_token, secret_key, ip) if await _captcha_mode() == "hcaptcha" else False
            if captcha_ok is None:              # provider unreachable: switch everyone to the picture for five minutes
                if redis_client:
                    await redis_client.set(HC_DOWN_KEY, "1", ex=300)
                raise HTTPException(status_code=503, detail="The captcha service cannot be reached: a picture code is shown instead.",
                                    headers={"X-Captcha-Mode": "simple"})
        captcha_passed = bool(captcha_ok)
        if not captcha_ok:
            # a wrong captcha counts as a failed attempt too ("wrong password OR captcha 3 times")
            await _failed(redis_client, key_name, ip, None, "captcha failed", "The code did not match. A new picture is shown: please try again.", 400)

    async with AsyncSessionLocal() as db:
        result = await db.execute(select(User).where(User.username == uname))
        user = result.scalar_one_or_none()
        if not user and uname:
            # "Alice" for "alice" (a phone keyboard capitalises the first letter): accept it when exactly ONE account matches ignoring case
            near = (await db.execute(select(User).where(func.lower(User.username) == uname.lower()).limit(2))).scalars().all()
            if len(near) == 1:
                user = near[0]

        if not user:
            # A real bcrypt verify against a dummy hash: "no such user" takes as long as "wrong password", so response times do
            # not reveal which usernames exist (and both get the same message).
            await verify_password(user_login.password, _main._DUMMY_PASSWORD_HASH)
            await _failed(redis_client, key_name, ip, None, "no account with this username" + (" (typed with surrounding spaces)" if typed != uname else ""),
                          "Invalid username or password")

        if not await verify_password(user_login.password, user.password_hash):
            await _failed(redis_client, key_name, ip, user.id, "account exists, password does not match", "Invalid username or password")

        if not user.is_active:
            audit_log.write_audit_background(
                user.id, user.username, "login_failed", detail="account disabled", ip_address=ip, severity="warning"
            )
            raise HTTPException(status_code=403, detail="Account is disabled")

        if user.mfa_enabled and user.mfa_secret:
            # password right: now the second factor. Nothing is issued yet; a short-lived, single-purpose token links the two steps.
            mtok = secrets.token_urlsafe(32)
            if redis_client:
                await redis_client.set(f"mfa:pending:{mtok}", json.dumps({"uid": user.id, "ip": ip, "key": key_name, "captcha": captcha_passed,
                                                                                 "remember": bool(user_login.remember_device), "ua": request.headers.get("user-agent", "")[:300]}), ex=300)
            audit_log.write_audit_background(user.id, user.username, "login_mfa_challenge", detail="password accepted, code requested", ip_address=ip)
            return JSONResponse({"mfa_required": True, "mfa_token": mtok, "username": user.username})

        await note_login_success(redis_client, key_name, ip, captcha_passed)

        _main.LOGIN_RESULTS.labels("success").inc()

        enroll = _mfa.policy_covers(await _mfa_policy(), user.role) and not user.mfa_enabled
        _others = await active_sessions(user.id)
        token = await create_token(user.id, user.username, user.role, user.must_change_password, ip=ip, mfa_enroll=enroll)
        user.last_login = datetime.now(timezone.utc)
        await db.commit()

        audit_log.write_audit_background(user.id, user.username, "login_success", ip_address=ip, severity="info")
        _note_other_systems(user, ip, _others)

        device_token = None
        if user_login.remember_device and not user.must_change_password:
            import remember_device as _rd
            device_token = await _rd.issue(redis_client, user.id, user.password_hash, request.headers.get("user-agent", ""))

        return TokenResponse(
            access_token=token,
            user_id=user.id,
            username=user.username,
            role=user.role,
            must_change_password=user.must_change_password,
            device_token=device_token,
            mfa_enroll_required=enroll,
        )


# ==================================================================================================================================
# multi-factor sign-in (TOTP authenticator apps), see mfa.py
async def _mfa_policy() -> str:
    try:
        v = (await app_config_module.get_config("MFA_REQUIRED") or "off").strip().lower()
    except Exception:
        v = "off"
    return v if v in ("off", "admins", "all") else "off"


class MfaVerifyIn(BaseModel):
    mfa_token: str = Field(min_length=20, max_length=100)
    code: str = Field(min_length=6, max_length=20)


class MfaCodeIn(BaseModel):
    code: str = Field(min_length=6, max_length=20)


class MfaDisableIn(BaseModel):
    password: str = Field(min_length=1, max_length=200)
    code: str = Field(min_length=6, max_length=20)


async def _check_code(rc, user, code: str, db) -> Optional[str]:
    """None if wrong; 'totp' or 'recovery:N' (N left) if right. A used recovery code is spent (committed by the caller)."""
    if _mfa.looks_like_recovery(code):
        ok, rest, left = _mfa.use_recovery_code(user.mfa_recovery, code)
        if ok:
            user.mfa_recovery = rest
            return f"recovery:{left}"
        return None
    secret = settings.decrypt_password(user.mfa_secret)
    step = _mfa.matching_step(secret, code)
    if step is None or not await _mfa.not_replayed(rc, user.id, step, secret):
        return None
    return "totp"


@router.post("/api/auth/mfa/verify", response_model=TokenResponse)
async def mfa_verify(body: MfaVerifyIn, request: Request):
    """Second step of the sign-in: the code from the authenticator app (or a recovery code). Five wrong codes end the attempt and
    count as failed logins (the same lockout as wrong passwords)."""
    rc = _ctl()
    ip = _client_ip(request)
    raw = await rc.get(f"mfa:pending:{body.mfa_token}") if rc else None
    if not raw:
        raise HTTPException(status_code=401, detail="The sign-in step expired: enter your password again")
    p = json.loads(raw)
    if p.get("ip") and p["ip"] != ip:
        raise HTTPException(status_code=401, detail="The sign-in step expired: enter your password again")
    async with AsyncSessionLocal() as db:
        user = await db.get(User, p["uid"])
        if not user or not user.is_active or not user.mfa_enabled:
            await rc.delete(f"mfa:pending:{body.mfa_token}")
            raise HTTPException(status_code=401, detail="The sign-in step expired: enter your password again")
        how = await _check_code(rc, user, body.code, db)
        if how is None:
            n = await rc.incr(f"mfa:tries:{body.mfa_token}")
            await rc.expire(f"mfa:tries:{body.mfa_token}", 300)
            if n >= 5:
                await rc.delete(f"mfa:pending:{body.mfa_token}")
            await _failed(rc, p["key"], ip, user.id, f"wrong authenticator code (attempt {n} of 5)",
                          "Wrong code" + (": sign in again" if n >= 5 else ". Use the 6-digit code from your authenticator app, or a recovery code"))
        await rc.delete(f"mfa:pending:{body.mfa_token}", f"mfa:tries:{body.mfa_token}")
        await note_login_success(rc, p["key"], ip, p.get("captcha", False))
        _main.LOGIN_RESULTS.labels("success").inc()
        _others = await active_sessions(user.id)
        token = await create_token(user.id, user.username, user.role, user.must_change_password, ip=ip)
        user.last_login = datetime.now(timezone.utc)
        await db.commit()
        left = how.split(":")[1] if how.startswith("recovery") else None
        audit_log.write_audit_background(user.id, user.username, "login_success", ip_address=ip,
                                         detail="with an authenticator code" if left is None else f"with a recovery code ({left} left)",
                                         severity="info" if left is None else "warning")
        _note_other_systems(user, ip, _others)
        device_token = None
        if p.get("remember") and not user.must_change_password:
            import remember_device as _rd
            device_token = await _rd.issue(rc, user.id, user.password_hash, p.get("ua", ""))
        return TokenResponse(access_token=token, user_id=user.id, username=user.username, role=user.role,
                             must_change_password=user.must_change_password, device_token=device_token)


@router.get("/api/auth/mfa/status")
async def mfa_status(current_user: dict = Depends(get_current_user)):
    async with AsyncSessionLocal() as db:
        u = await db.get(User, current_user["user_id"])
        try:
            left = len(json.loads(u.mfa_recovery or "[]"))
        except ValueError:
            left = 0
        pol = await _mfa_policy()
        return {"enabled": bool(u.mfa_enabled), "enrolled_at": u.mfa_enrolled_at.isoformat() if u.mfa_enrolled_at else None,
                "recovery_left": left if u.mfa_enabled else 0, "policy": pol, "required": _mfa.policy_covers(pol, u.role)}


@router.post("/api/auth/mfa/setup")
async def mfa_setup(current_user: dict = Depends(get_current_user)):
    """A new secret to scan (QR) or type; nothing changes until a code from it is confirmed with /enable (10 minutes)."""
    import qr as _qr
    secret = _mfa.new_secret()
    await _ctl().set(f"mfa:setup:{current_user['user_id']}", secret, ex=600)
    uri = _mfa.otpauth_uri(secret, current_user["username"])
    return {"secret": " ".join(secret[i:i + 4] for i in range(0, len(secret), 4)), "otpauth": uri, "qr_svg": _qr.svg(uri, scale=5)}


@router.post("/api/auth/mfa/enable")
async def mfa_enable(body: MfaCodeIn, request: Request, credentials: HTTPAuthorizationCredentials = Depends(security),
                     current_user: dict = Depends(get_current_user)):
    rc = _ctl()
    uid = current_user["user_id"]
    secret = await rc.get(f"mfa:setup:{uid}")
    if not secret:
        raise HTTPException(status_code=409, detail="The setup expired: start again to get a new QR code")
    step = _mfa.matching_step(secret, body.code)
    if step is None or not await _mfa.not_replayed(rc, uid, step, secret):
        raise HTTPException(status_code=400, detail="That code does not match: check the time on your phone and enter the current code")
    codes, hashes = _mfa.new_recovery_codes()
    async with AsyncSessionLocal() as db:
        u = await db.get(User, uid)
        u.mfa_enabled, u.mfa_secret, u.mfa_recovery, u.mfa_enrolled_at = True, settings.encrypt_password(secret), hashes, datetime.now(timezone.utc)
        await db.commit()
    await rc.delete(f"mfa:setup:{uid}")
    try:                                                           # devices remembered before the second factor existed would skip it
        import remember_device as _rd
        await _rd.revoke_all(rc, uid)
    except Exception:
        pass
    key = f"session:{credentials.credentials}"                     # this session leaves the enrolment-only state
    raw = await rc.get(key)
    if raw:
        sess = json.loads(raw)
        if sess.get("mfa_enroll"):
            sess["mfa_enroll"] = False
            await rc.set(key, json.dumps(sess), keepttl=True)
    audit_log.write_audit_background(uid, current_user["username"], "mfa_enabled", detail="authenticator app set up, 10 recovery codes issued",
                                     ip_address=_client_ip(request), severity="warning")
    return {"ok": True, "recovery_codes": codes}


@router.post("/api/auth/mfa/recovery-codes")
async def mfa_new_recovery(body: MfaCodeIn, request: Request, current_user: dict = Depends(get_current_user)):
    async with AsyncSessionLocal() as db:
        u = await db.get(User, current_user["user_id"])
        if not u.mfa_enabled or await _check_code(_ctl(), u, body.code, db) is None:
            raise HTTPException(status_code=400, detail="That code does not match")
        codes, u.mfa_recovery = _mfa.new_recovery_codes()
        await db.commit()
    audit_log.write_audit_background(current_user["user_id"], current_user["username"], "mfa_recovery_regenerated", ip_address=_client_ip(request), severity="warning")
    return {"recovery_codes": codes}


@router.post("/api/auth/mfa/disable")
async def mfa_disable(body: MfaDisableIn, request: Request, current_user: dict = Depends(get_current_user)):
    async with AsyncSessionLocal() as db:
        u = await db.get(User, current_user["user_id"])
        if not u.mfa_enabled:
            return {"ok": True}
        if _mfa.policy_covers(await _mfa_policy(), u.role):
            raise HTTPException(status_code=409, detail="Multi-factor sign-in is required for your account. An administrator can reset it if you lost your phone.")
        if not await verify_password(body.password, u.password_hash) or await _check_code(_ctl(), u, body.code, db) is None:
            raise HTTPException(status_code=400, detail="Password or code does not match")
        u.mfa_enabled, u.mfa_secret, u.mfa_recovery, u.mfa_enrolled_at = False, None, None, None
        await db.commit()
    audit_log.write_audit_background(current_user["user_id"], current_user["username"], "mfa_disabled", ip_address=_client_ip(request), severity="warning")
    return {"ok": True}


@router.post("/api/auth/device-login", response_model=TokenResponse)
async def device_login(body: DeviceLoginRequest, request: Request):
    """Sign in with the token of a device the user chose to remember. One use per token: a fresh one is returned."""
    import remember_device as _rd
    ip = _client_ip(request)
    rc = _ctl()
    gate = await check_login_gate(rc, "device-login", ip)          # same lockout machinery, keyed per IP
    if gate.locked:
        raise HTTPException(status_code=429, detail=f"Too many attempts. Try again in {gate.lock_ttl} seconds.")
    rec = await _rd.redeem(rc, body.device_token)
    bad = HTTPException(status_code=401, detail="This device is no longer remembered. Please sign in with your password.")
    if not rec:
        await note_login_failure(rc, "device-login", ip)
        raise bad
    async with AsyncSessionLocal() as db:
        user = (await db.execute(select(User).where(User.id == rec["uid"]))).scalar_one_or_none()
        if (not user or not user.is_active or user.must_change_password
                or _rd.pw_fingerprint(user.password_hash) != rec["pw"]):
            raise bad
        _others = await active_sessions(user.id)
        enroll = _mfa.policy_covers(await _mfa_policy(), user.role) and not user.mfa_enabled
        token = await create_token(user.id, user.username, user.role, False, ip=ip, mfa_enroll=enroll)
        user.last_login = datetime.now(timezone.utc)
        await db.commit()
        audit_log.write_audit_background(user.id, user.username, "login_success", detail="remembered device", ip_address=ip, severity="info")
        _note_other_systems(user, ip, _others)
        fresh = await _rd.issue(rc, user.id, user.password_hash, request.headers.get("user-agent", ""))
        return TokenResponse(access_token=token, user_id=user.id, username=user.username, role=user.role, must_change_password=False, device_token=fresh,
                             mfa_enroll_required=enroll)


@router.get("/api/auth/me")
async def whoami(current_user: dict = Depends(get_current_user)):
    """What the server believes about this session right now (role changes apply live; the browser re-reads this on load)."""
    import tab_access
    return {"user_id": current_user["user_id"], "username": current_user["username"], "role": current_user["role"],
            "mfa_enroll_required": bool(current_user.get("mfa_enroll")),
            "hidden_tabs": await tab_access.hidden_for(current_user["user_id"], current_user["role"])}


@router.post("/api/auth/forget-device")
async def forget_device(body: DeviceLoginRequest):
    import remember_device as _rd
    await _rd.forget(_ctl(), body.device_token)
    return {"ok": True}

@router.post("/api/auth/logout")
async def logout(
    current_user: dict = Depends(get_current_user),
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    # item 17-8 (2026-08) BUG FIX: this endpoint validated the token via
    # get_current_user but never actually revoked it -- revoke_token() was
    # imported and defined, just never called anywhere in this file. A
    # "logged out" token stayed fully valid in Redis for its remaining
    # 24-hour TTL, so anyone who'd captured that token (stolen session,
    # someone else at a shared/left-open browser, etc.) could keep using
    # it after the legitimate user believed they'd logged out. Now
    # actually deletes the session key.
    await revoke_token(credentials.credentials)
    audit_log.write_audit_background(current_user["user_id"], current_user["username"], "logout", severity="info")
    return {"message": "Logged out successfully"}


@router.post("/api/auth/ws-ticket")
async def ws_ticket(
    current_user: dict = Depends(get_current_user),
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    """Single-use, 30-second ticket for opening the WebSocket without putting the session token in the URL."""
    import json as _json
    import ws_ticket as _wt
    from auth import ctl as _ctl_fn
    _rc = _ctl_fn()
    t = await _wt.issue(_rc, credentials.credentials, _json.dumps({k: current_user.get(k) for k in ("user_id", "username", "role", "must_change_password")}))
    if t is None:
        raise HTTPException(status_code=503, detail="WebSocket tickets unavailable")
    return {"ticket": t, "expires_in": _wt.TTL}


@router.post("/api/auth/change-password")
async def change_password(data: ChangePasswordRequest, request: Request, current_user: dict = Depends(get_current_user)):
    """Self-service password change. Also the ONLY endpoint (besides
    logout) a user with must_change_password=True can call -- see
    auth._PASSWORD_CHANGE_ALLOWLIST."""
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(User).where(User.id == current_user["user_id"]))
        user = result.scalar_one_or_none()
        if not user:
            raise HTTPException(status_code=404, detail="User not found")

        # A stolen session must not be able to guess the current password at full speed: 5 wrong tries lock this for a while
        rc = _ctl()
        gk = f"pwchange_fail:{user.id}"
        if rc:
            ttl = await rc.ttl(f"login_locked:{gk}")
            if ttl and ttl > 0:
                raise _locked(ttl)
        if not await verify_password(data.current_password, user.password_hash):
            if rc:
                from security_utils import register_failed_login
                _, locked = await register_failed_login(rc, gk, max_attempts=5, lockout_seconds=60)
                audit_log.write_audit_background(user.id, user.username, "password_change_failed", detail="current password did not match",
                                                 ip_address=_client_ip(request), severity="warning")
                if locked:
                    raise _locked(await rc.ttl(f"login_locked:{gk}"))
            raise HTTPException(status_code=401, detail="Current password is incorrect")
        if rc:
            from security_utils import reset_login_attempts
            await reset_login_attempts(rc, gk)

        try:
            validate_password_strength(data.new_password, username=user.username)
        except PasswordPolicyError as e:
            raise HTTPException(status_code=400, detail=str(e))

        if await is_password_reused(db, user.id, data.new_password):
            raise HTTPException(status_code=400, detail="Password was used recently -- choose a different one")

        user.password_hash = await hash_password(data.new_password)
        user.must_change_password = False
        user.updated_at = datetime.now(timezone.utc)
        await record_password_history(db, user.id, user.password_hash)
        await db.commit()

    audit_log.write_audit_background(current_user["user_id"], current_user["username"], "password_changed", severity="info")

    # every other session / remembered device of this user dies with the old password; this browser gets a fresh token below
    await auth.revoke_all_user_access(current_user["user_id"])
    new_token = await create_token(current_user["user_id"], current_user["username"],
                                    current_user["role"], must_change_password=False, ip=_client_ip(request),
                                    mfa_enroll=bool(current_user.get("mfa_enroll")))     # a password change does not skip the enrolment
    return {"message": "Password changed successfully", "access_token": new_token, "mfa_enroll_required": bool(current_user.get("mfa_enroll"))}


