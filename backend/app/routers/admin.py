# ruff: noqa: F401
import os
import time
import threading
import sys
import collections
import ipaddress
import json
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

from fastapi import FastAPI, WebSocket, HTTPException, Depends, WebSocketDisconnect, status, Request, Query
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.responses import Response
from pydantic import BaseModel, validator, Field
import uvicorn
from sqlalchemy import select

from config import settings, kafka_api_version
from database import AsyncSessionLocal
from models import User, HubConfig, OrderCounter, UserDbConfig, AuditLog, PasswordHistory, AppConfig
import auth
from auth import (
    init_redis, create_token, get_current_user, revoke_token,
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

from schemas import UserCreate
from mmtp_manager import mmtp_manager
from ws_manager import websocket_manager

router = APIRouter()


class _MainProxy:
    """Late-bound access to runtime objects owned by main.py (created at startup). Resolved at call time: no import cycle,
    and tests that monkeypatch `main.<name>` keep working."""
    def __getattr__(self, name):
        return getattr(sys.modules["main"], name)


_main = _MainProxy()

# === ADMIN ===

async def _notify_admins_global(actor: dict, topic: str, summary: str, keys=None) -> None:
    """Tell every OTHER admin (live WebSocket push on any backend + Team notification) that something global changed."""
    import admin_events
    from database import engine as _eng
    from workspace import chat as _ws_chat
    await admin_events.notify_admins(_eng, actor, topic, summary, keys, push=_ws_chat.push)


@router.post("/api/admin/users", status_code=status.HTTP_201_CREATED)
async def create_user(user_data: UserCreate, current_user: dict = Depends(require_admin)):
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(User).where(User.username == user_data.username))
        if result.scalar_one_or_none():
            raise HTTPException(status_code=400, detail="Username already exists")
        password_hash = await hash_password(user_data.password)
        new_user = User(
            username=user_data.username,
            password_hash=password_hash,
            role=user_data.role,
            is_active=True,
            must_change_password=True,
        )
        db.add(new_user)
        await db.commit()
        await db.refresh(new_user)
        await record_password_history(db, new_user.id, password_hash)
        await db.commit()

    from workspace import defaults as _ws_defaults
    await _ws_defaults.on_user_created(new_user.id, new_user.username, new_user.role, current_user)
    await _notify_admins_global(current_user, 'users', f"{current_user['username']} created user {new_user.username} ({new_user.role})")
    audit_log.write_audit_background(
        current_user["user_id"], current_user["username"], "user_created",
        detail=f"created user '{new_user.username}' (role={new_user.role})", severity="info"
    )
    return {"id": new_user.id, "username": new_user.username,
            "role": new_user.role,
            "must_change_password": True}

@router.get("/api/admin/users")
async def list_users(current_user: dict = Depends(require_admin)):
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(User))
        users = result.scalars().all()
        return [{"id": u.id, "username": u.username, "role": u.role,
                 "is_active": u.is_active, "must_change_password": u.must_change_password, "mfa_enabled": bool(u.mfa_enabled),
                 "created_at": u.created_at.isoformat() if u.created_at else None,
                 "last_login": u.last_login.isoformat() if u.last_login else None}
                for u in users]

@router.get("/api/admin/tab-access")
async def get_tab_access(current_user: dict = Depends(require_admin)):
    """Which main tabs each person sees (Admin Panel > Tab access). Administrators always see every tab."""
    import tab_access
    hidden = await tab_access.all_hidden()
    async with AsyncSessionLocal() as db:
        users = (await db.execute(select(User).order_by(User.username))).scalars().all()
    return {"tabs": tab_access.TABS,
            "users": [{"id": u.id, "username": u.username, "role": u.role, "is_active": u.is_active,
                       "hidden": [] if u.role == "admin" else hidden.get(u.id, [])} for u in users]}


@router.put("/api/admin/tab-access/{user_id}")
async def put_tab_access(user_id: int, body: dict, current_user: dict = Depends(require_admin)):
    """Hide main tabs for one person (body: {"hidden": [tab ids]}). Applies at once in their open sessions."""
    import tab_access
    async with AsyncSessionLocal() as db:
        u = await db.get(User, user_id)
    if not u:
        raise HTTPException(status_code=404, detail="User not found")
    if u.role == "admin":
        raise HTTPException(status_code=400, detail="Administrators always see every tab")
    try:
        hidden = await tab_access.set_hidden(user_id, list(body.get("hidden") or []), current_user["username"])
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    try:
        from workspace import chat as _ws_chat3
        await _ws_chat3.push([user_id], {"type": "tabs_changed", "hidden": hidden, "by": current_user["username"]})
    except Exception:
        pass
    audit_log.write_audit_background(current_user["user_id"], current_user["username"], "user_tabs_changed",
                                     detail=f"tabs hidden for '{u.username}': {', '.join(hidden) or 'none'}", severity="info")
    return {"user_id": user_id, "hidden": hidden}


@router.put("/api/admin/users/{user_id}")
async def update_user(user_id: int, user_data: dict, current_user: dict = Depends(require_admin)):
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        if not user:
            raise HTTPException(status_code=404, detail="User not found")

        # BOUNDS (2026-09): this endpoint takes a raw dict, not a Pydantic
        # model, so it never ran UserCreate's username validator -- a
        # rename via the Edit User modal had NO length/format check at
        # all before this, relying entirely on the DB's VARCHAR(50) column
        # to reject an oversized value, ungracefully (a raw 500). Calling
        # the same shared validate_username() used at creation time closes
        # that gap -- one rule, enforced on both paths, per this file's
        # own established pattern for password policy.
        if 'username' in user_data and user_data['username'] != user.username:   # an unchanged legacy name must not block editing other fields
            try:
                validate_username(user_data['username'])
            except PasswordPolicyError as e:
                raise HTTPException(status_code=400, detail=str(e))

        was_active = user.is_active
        old_role = user.role
        for field in ('username', 'role', 'is_active'):
            if field in user_data:
                setattr(user, field, user_data[field])
        if 'password' in user_data and user_data['password'] != 'KEEP_EXISTING':
            try:
                validate_password_strength(user_data['password'], username=user.username)
            except PasswordPolicyError as e:
                raise HTTPException(status_code=400, detail=str(e))
            user.password_hash = await hash_password(user_data['password'])
            user.must_change_password = True
        user.updated_at = datetime.now(timezone.utc)
        await db.commit()
        await db.refresh(user)

        just_deactivated = was_active and not user.is_active
        _u_after = (user.id, user.username, user.role, user.is_active)
        role_changed = (old_role != user.role) and user.is_active

    from workspace import defaults as _ws_defaults
    await _ws_defaults.on_user_changed(*_u_after)
    await _notify_admins_global(current_user, 'users', f"{current_user['username']} updated user {_u_after[1]}")

    if role_changed:
        from auth import apply_role_to_sessions
        from workspace import chat as _ws_chat2
        await apply_role_to_sessions(user_id, user.role)
        try:
            await _ws_chat2.push([user_id], {"type": "role_changed", "role": user.role, "by": current_user["username"]})
        except Exception:
            pass
        audit_log.write_audit_background(
            current_user["user_id"], current_user["username"], "user_role_changed",
            detail=f"role of '{user.username}': {old_role} -> {user.role} (applied to live sessions at once)", severity="warning")

    if just_deactivated:
        await _kill_all_sessions_for_user(user_id)
        audit_log.write_audit_background(
            current_user["user_id"], current_user["username"], "user_deactivated",
            detail=f"deactivated user '{user.username}'", severity="warning"
        )
    else:
        audit_log.write_audit_background(
            current_user["user_id"], current_user["username"], "user_updated",
            detail=f"updated user '{user.username}': {list(user_data.keys())}", severity="info"
        )

    return {"id": user.id, "username": user.username, "role": user.role,
            "is_active": user.is_active,
            "must_change_password": user.must_change_password}

@router.delete("/api/admin/users/{user_id}")
async def delete_user(user_id: int, current_user: dict = Depends(require_admin)):
    if user_id == current_user["user_id"]:
        raise HTTPException(status_code=400, detail="Cannot delete yourself")
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        username = user.username
        await db.delete(user)
        await db.commit()

    from workspace import defaults as _ws_defaults
    await _ws_defaults.on_user_deleted(user_id)
    await _notify_admins_global(current_user, 'users', f"{current_user['username']} deleted user {username}")
    await _kill_all_sessions_for_user(user_id)
    audit_log.write_audit_background(
        current_user["user_id"], current_user["username"], "user_deleted",
        detail=f"deleted user '{username}'", severity="warning"
    )
    return {"message": f"User {username} deleted"}

@router.post("/api/admin/users/{user_id}/mfa/reset")
async def reset_user_mfa(user_id: int, current_user: dict = Depends(require_admin)):
    """A lost phone: the person signs in with the password again and (if the policy requires it) sets up a new authenticator.
    Their sessions and remembered devices end, so a stolen device cannot keep the old access."""
    async with AsyncSessionLocal() as db:
        user = await db.get(User, user_id)
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        was = bool(user.mfa_enabled)
        user.mfa_enabled, user.mfa_secret, user.mfa_recovery, user.mfa_enrolled_at = False, None, None, None
        await db.commit()
    await _kill_all_sessions_for_user(user_id)
    try:
        import remember_device as _rd
        await _rd.revoke_all(_ctl(), user_id)
    except Exception:
        pass
    audit_log.write_audit_background(current_user["user_id"], current_user["username"], "mfa_reset_by_admin",
                                     detail=f"reset multi-factor sign-in of '{user.username}'" + ("" if was else " (it was not set up)"), severity="warning")
    return {"ok": True}


@router.get("/api/admin/mfa-policy")
async def get_mfa_policy(current_user: dict = Depends(require_admin)):
    import app_config as _ac
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(select(User.role, User.mfa_enabled, User.is_active))).all()
    active = [r for r in rows if r.is_active]
    pol = (await _ac.get_config("MFA_REQUIRED", use_cache=False) or "off").strip().lower()
    return {"policy": pol if pol in ("off", "admins", "all") else "off", "users": len(active), "enrolled": sum(1 for r in active if r.mfa_enabled),
            "admins": sum(1 for r in active if r.role == "admin"), "admins_enrolled": sum(1 for r in active if r.role == "admin" and r.mfa_enabled)}


@router.put("/api/admin/mfa-policy")
async def put_mfa_policy(data: dict, current_user: dict = Depends(require_admin)):
    pol = str(data.get("policy", "")).strip().lower()
    if pol not in ("off", "admins", "all"):
        raise HTTPException(status_code=422, detail="policy must be off, admins or all")
    import app_config as _ac
    await _ac.set_config("MFA_REQUIRED", pol, updated_by=current_user["username"])
    audit_log.write_audit_background(current_user["user_id"], current_user["username"], "mfa_policy_changed",
                                     detail=f"multi-factor sign-in required for: {pol}", severity="warning")
    return await get_mfa_policy(current_user)


@router.post("/api/admin/users/{user_id}/reset-password")
async def reset_user_password(user_id: int, data: dict, current_user: dict = Depends(require_admin)):
    new_password = data.get('new_password')
    if not new_password:
        raise HTTPException(status_code=400, detail="new_password is required")
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        if not user:
            raise HTTPException(status_code=404, detail="User not found")

        try:
            validate_password_strength(new_password, username=user.username)
        except PasswordPolicyError as e:
            raise HTTPException(status_code=400, detail=str(e))

        if await is_password_reused(db, user.id, new_password):
            raise HTTPException(status_code=400, detail="That password was used recently -- choose a different one")

        user.password_hash = await hash_password(new_password)
        user.must_change_password = True
        user.updated_at = datetime.now(timezone.utc)
        await record_password_history(db, user.id, user.password_hash)
        await db.commit()

    # the old password may be the reason for the reset: end every session and remembered device of that user right away
    await _kill_all_sessions_for_user(user_id)
    try:
        import remember_device as _rd
        await _rd.revoke_all(_ctl(), user_id)
    except Exception:
        pass
    audit_log.write_audit_background(
        current_user["user_id"], current_user["username"], "password_reset_by_admin",
        detail=f"reset password for '{user.username}'", severity="warning"
    )
    return {"message": "Password reset successfully -- user must change it on next login"}


async def _kill_all_sessions_for_user(user_id: int):
    """Revoke every Redis session token and tear down any live MMTP hub
    connection for this user. Used by deactivate/delete so access is cut
    off immediately, not just at the next login attempt."""
    try:
        c = _ctl()
        if c:
            # the per-user index is authoritative for sessions issued since it exists (auth.py create_session)
            toks = await c.smembers(f"user_sessions:{user_id}")
            keys = [f"session:{t}" for t in toks]
            if keys:
                await c.unlink(*keys)
            await c.unlink(f"user_sessions:{user_id}")
            if not toks:
                # Sessions issued before the index existed: one bounded legacy scan (they all expire within 24 h of the upgrade).
                cursor = 0
                while True:
                    cursor, ks = await c.scan(cursor, match="session:*", count=500)
                    for key in ks:
                        raw = await c.get(key)
                        try:
                            if raw and json.loads(raw).get("user_id") == user_id:
                                await c.unlink(key)
                        except json.JSONDecodeError:
                            continue
                    if cursor == 0:
                        break
    except Exception as e:
        logger.error(f"Failed to revoke sessions for user {user_id}: {e}")

    hub_keys = [k for k in list(mmtp_manager.sessions.keys()) if k.startswith(f"{user_id}_")]
    for key in hub_keys:
        hub_name = key[len(f"{user_id}_"):]
        try:
            await mmtp_manager.disconnect_session(user_id, hub_name)
            await _main.session_manager.end_session(user_id, hub_name, reason="user_deactivated")
        except Exception as e:
            logger.error(f"Failed to tear down session {key} on deactivate: {e}")


# === SYSTEM CONFIGURATION (admin-only; Configuration tab → System Configuration) ===

class AppConfigUpdate(BaseModel):
    key: str
    value: str

@router.get("/api/admin/config")
async def get_system_config(current_user: dict = Depends(require_admin)):
    """Every known runtime config key with its current effective value.
    Secret values are masked, never returned decrypted. Does NOT include
    the per-user Oracle DB config -- that's each user's own, under
    /api/config/db."""
    return {"config": await app_config_module.list_config_for_admin()}

@router.get("/api/admin/config/verify")
async def verify_system_config(current_user: dict = Depends(require_admin)):
    """Do ALL running backends hold the same configuration right now?  Each backend reports the version and a digest
    of every value it uses; this process compares them with its own."""
    return await app_config_module.seen_report()


_INFRA_SECRETS = [
    # env name, used by, how to change it
    ("POSTGRES_PASSWORD", "postgres, backends, backup", "./rotate-db-password.sh (changes the role and the secret together)"),
    ("REDIS_PASSWORD", "redis, backends, respd, hubd, redis-exporter", "./secretsctl.sh rotate redis_password"),
    ("ENCRYPTION_KEY", "backends (encrypts stored hub/DB credentials)", "never rotate in place: stored credentials become unreadable. Back it up: ./secretsctl.sh backup <file.enc> (it is also inside every backup set)"),
    ("AKHQ_CLAIMS_TOKEN", "backends <-> AKHQ", "./secretsctl.sh rotate akhq_claims_token"),
    ("HUBD_TOKEN", "backends <-> hubd", "./secretsctl.sh rotate hubd_token"),
    ("BACKUP_PASSPHRASE", "backup service (encrypts every backup file; not visible to the backend)", "generated on first start. Keep a copy OFF this server. Changing it only affects NEW backups: keep the old value for the old ones"),
    ("GRAFANA_ADMIN_PASSWORD", "grafana (not visible to the backend)", "./secretsctl.sh rotate grafana_admin_password"),
]


@router.get("/api/admin/secrets-status")
async def infra_secrets_status(current_user: dict = Depends(require_admin)):
    """Which infrastructure secrets exist and how healthy they are -- never their values.  They live on the host
    (docker/.env -> Docker secrets) on purpose: the app needs them before it can reach its own database, and a web
    UI that could rewrite its own database/Redis passwords would also need control of the other containers."""
    import hashlib
    from config import read_secret
    out = []
    for name, used_by, how in _INFRA_SECRETS:
        try:
            v = read_secret(name)
        except Exception:
            v = ""
        visible = bool(v)
        from common_passwords import is_common_password
        weak = visible and (len(v) < 16 or v.lower() in ("trading123", "changeme", "password", "admin") or is_common_password(v))
        out.append({"name": name, "used_by": used_by, "rotate": how, "visible": visible,
                    "source": ("docker secret file" if os.getenv(f"{name}_FILE") else "environment") if visible else "not visible to the backend",
                    "length": len(v) if visible else None, "fingerprint": hashlib.sha256(v.encode()).hexdigest()[:8] if visible else None,
                    "weak": bool(weak)})
    return {"secrets": out, "note": "Fingerprints let you confirm that every host/service holds the same value without revealing it."}


@router.put("/api/admin/config")
async def update_system_config(update: AppConfigUpdate, current_user: dict = Depends(require_admin)):
    if update.key not in app_config_module.REGISTRY:
        raise HTTPException(status_code=400, detail=f"Unknown config key: {update.key}")
    try:
        await app_config_module.set_config(update.key, update.value, updated_by=current_user["username"])
    except ValueError as e:
        # Bad value for this key (not a number, out of range, not true/false...).
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        # Anything else (database error...) used to escape as FastAPI's plain-text
        # "Internal Server Error", which the UI could only show as "HTTP 500".
        # Log the traceback and return a JSON detail the Configuration tab can display.
        logger.exception(f"Failed to save config key '{update.key}'")
        raise HTTPException(status_code=500, detail=f"Could not save '{update.key}': {type(e).__name__}: {e}")

    audit_log.write_audit_background(
        current_user["user_id"], current_user["username"], "config_changed",
        detail=f"updated '{update.key}'", severity="warning"
    )
    await _notify_admins_global(current_user, "system_config", f"{current_user['username']} changed system setting {update.key}", [update.key])
    return {"message": f"'{update.key}' updated", "note": "Applies: " + app_config_module.APPLIES.get(update.key, "at once, on every backend"),
            "backends": await app_config_module.seen_report()}

def _config_apply_note(key: str) -> str:
    if key == "REDIS_URL":
        return "Redis URL changed -- takes effect on next backend restart."
    if key == "KAFKA_BOOTSTRAP_SERVERS":
        return "Kafka producer is being reinitialized now."
    return "Takes effect immediately."


# === LOGS TAB ===

@router.get("/api/logs")
async def get_logs(
    current_user: dict = Depends(get_current_user),
    user_id: Optional[int] = None,
    event_type: Optional[str] = None,
    severity: Optional[str] = None,
    limit: int = Query(200, ge=1, le=500),
    offset: int = Query(0, ge=0, le=10_000_000),
    q: Optional[str] = Query(None, max_length=200),
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
):
    """Backs the Logs tab. Non-admins are hard-restricted server-side to
    their own user_id and a fixed allow-list of event types regardless of
    query params passed -- enforced in audit_log.query_audit_log, not
    just hidden in the frontend."""
    is_admin = current_user["role"] == "admin"
    result = await audit_log.query_audit_log(
        requesting_user_id=current_user["user_id"],
        is_admin=is_admin,
        filter_user_id=user_id if is_admin else None,
        event_type=event_type if is_admin else None,
        severity=severity,
        limit=limit,
        offset=offset,
        text=q,
        since=since,
        until=until,
    )
    result["visible_event_types"] = sorted(
        audit_log.ALL_EVENT_TYPES if is_admin else audit_log.OWN_VISIBLE_EVENT_TYPES
    )
    return result


_CSV_EXPORT_MAX = 20_000


def _csv_cell(v) -> str:
    """One CSV cell. A value Excel would run as a formula (=, +, -, @, tab, CR) gets a leading quote, so an
    attacker-chosen username or detail cannot become a formula in the admin's spreadsheet."""
    t = "" if v is None else str(v)
    if t[:1] in ("=", "+", "-", "@", "\t", "\r"):
        t = "'" + t
    return t


@router.get("/api/logs/export")
async def export_logs(
    current_user: dict = Depends(get_current_user),
    user_id: Optional[int] = None,
    event_type: Optional[str] = None,
    severity: Optional[str] = None,
    q: Optional[str] = Query(None, max_length=200),
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
):
    """The same filters as /api/logs, as a CSV file of up to 20,000 newest rows; the same server-side
    restrictions apply, so a non-admin exports only their own visible events and never IP addresses."""
    import csv
    import io
    is_admin = current_user["role"] == "admin"
    result = await audit_log.query_audit_log(
        requesting_user_id=current_user["user_id"], is_admin=is_admin,
        filter_user_id=user_id if is_admin else None, event_type=event_type if is_admin else None,
        severity=severity, text=q, since=since, until=until, limit=_CSV_EXPORT_MAX, offset=0, max_limit=_CSV_EXPORT_MAX,
    )
    buf = io.StringIO()
    w = csv.writer(buf)
    cols = ["created_at", "severity", "event_type", "username", "user_id", "detail"] + (["ip_address"] if is_admin else [])
    w.writerow(cols)
    for e in result["entries"]:
        w.writerow([_csv_cell(e.get(c)) for c in cols])
    stamp = datetime.utcnow().strftime("%Y%m%d-%H%M%S")
    return Response(content="\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="audit-log-{stamp}.csv"',
                             "X-Rows": str(len(result["entries"])), "Cache-Control": "no-store"})


# ---------------------------------------------------------------------------------------------------------------------
# Rate limits (Configuration > Rate limit): per hub and per user, for sending orders and receiving responses
# ---------------------------------------------------------------------------------------------------------------------
class RateLimitsIn(BaseModel):
    rules: dict


@router.get("/api/admin/rate-limits")
async def get_rate_limits(current_user: dict = Depends(require_admin)):
    import rate_limit as _rl
    rules = _rl.parse_rules(await app_config_module.get_config("RATE_LIMITS"))
    async with AsyncSessionLocal() as db:
        users = (await db.execute(select(User))).scalars().all()
        hubs = (await db.execute(select(HubConfig.hub_name).distinct())).scalars().all()
    names = {u.id: u.username for u in users}
    live = [{**r, "username": names.get(r["user_id"], str(r["user_id"]))} for r in mmtp_manager.rate_snapshot()]
    return {"rules": rules, "hubs": sorted(set(hubs)), "users": [{"id": u.id, "username": u.username, "role": u.role} for u in users],
            "live": live, "live_scope": "this backend process only"}


@router.put("/api/admin/rate-limits")
async def put_rate_limits(body: RateLimitsIn, current_user: dict = Depends(require_admin)):
    import rate_limit as _rl
    try:
        clean = _rl.validate_rules(body.rules)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    # an empty rule set is stored as "" (= no limits)
    value = json.dumps(clean, separators=(",", ":")) if clean["hubs"] else ""
    await app_config_module.set_config("RATE_LIMITS", value, updated_by=current_user["username"])
    audit_log.write_audit_background(current_user["user_id"], current_user["username"], "config_changed",
                                     detail="updated rate limits", severity="warning")
    return {"rules": clean}
