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

from fastapi import FastAPI, WebSocket, HTTPException, Depends, WebSocketDisconnect, status, Request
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

from schemas import DbConfigCreate, HubConfigCreate
from mmtp_manager import mmtp_manager

router = APIRouter()


class _MainProxy:
    """Late-bound access to runtime objects owned by main.py (created at startup). Resolved at call time: no import cycle,
    and tests that monkeypatch `main.<name>` keep working."""
    def __getattr__(self, name):
        return getattr(sys.modules["main"], name)


_main = _MainProxy()

# === HUB CONFIGURATION (per-user, per-hub — unrelated to the DB) ===

def _apply_passwords(row, config):
    """KEEP_EXISTING keeps the stored password; an empty one (that side is not used) stores nothing."""
    for side in ("sender", "receiver"):
        pw = getattr(config, f"{side}_password")
        if pw == 'KEEP_EXISTING':
            if not getattr(row, f"{side}_password_encrypted", ""):
                raise HTTPException(status_code=400, detail=f"The {side} password is required (this side had none saved)")
            continue
        setattr(row, f"{side}_password_encrypted", settings.encrypt_password(pw) if pw else "")


def _mode(c) -> str:
    from mmtp_manager import hub_roles
    s, r = hub_roles(c)
    return "both" if s and r else ("sender" if s else ("receiver" if r else "none"))


def _apply_profile_fields(row, config, is_admin: bool = False) -> None:
    """Window / rate / profile columns from the request (explicit values win, the rest from the profile)."""
    import hub_profiles
    try:
        r = hub_profiles.resolve(config.profile, config.window_size, config.rate_limit, config.rate_burst, config.rate_mode)
        hub_profiles.validate(r["window_size"], r["rate_limit"], r["rate_burst"], r["rate_mode"], config.hub_rate_limit)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    row.window_size, row.rate_limit, row.rate_burst, row.rate_mode = r["window_size"], r["rate_limit"], r["rate_burst"], r["rate_mode"]
    row.hub_rate_limit = config.hub_rate_limit
    row.profile = config.profile
    # only an admin may switch fault injection on; a non-admin save keeps whatever is stored
    if config.allow_fault_injection != bool(getattr(row, "allow_fault_injection", False)):
        if is_admin:
            row.allow_fault_injection = config.allow_fault_injection


def _profile_dict(c) -> dict:
    return {"profile": c.profile or "custom", "window_size": c.window_size, "rate_limit": c.rate_limit or 0,
            "rate_burst": c.rate_burst or 0, "hub_rate_limit": c.hub_rate_limit or 0,
            "rate_mode": c.rate_mode or "shape", "allow_fault_injection": bool(c.allow_fault_injection)}


async def _load_hub(user_id: int, hub_name: str):
    async with AsyncSessionLocal() as db:
        r = await db.execute(select(HubConfig).where(HubConfig.user_id == user_id, HubConfig.hub_name == hub_name))
        return r.scalar_one_or_none()


@router.get("/api/config/hub-presets/loopback")
async def loopback_preset(current_user: dict = Depends(get_current_user)):
    """Settings for the bundled loopback hub (docker compose --profile loopback up -d loopback)."""
    import hub_profiles
    return hub_profiles.LOOPBACK_PRESET


@router.get("/api/config/hub-profiles")
async def hub_profiles_list(current_user: dict = Depends(get_current_user)):
    import hub_profiles
    return {"profiles": [{"name": k, **v} for k, v in hub_profiles.PROFILES.items()]}


@router.post("/api/config/hub")
async def save_hub_config(config: HubConfigCreate, current_user: dict = Depends(get_current_user)):
    user_id = current_user["user_id"]
    is_admin = current_user.get("role") == "admin"
    is_rename = bool(config.original_hub_name and config.original_hub_name != config.hub_name)

    if is_rename:
        # SAFETY (item 5, 2026-08): block renaming a hub that currently has
        # an active MMTP session -- Redis session/order-history keys are
        # scoped by hub_name, so a live session's in-flight state would
        # become unreachable mid-flight if the name changed underneath it.
        if f"{user_id}_{config.original_hub_name}" in mmtp_manager.sessions:
            raise HTTPException(
                status_code=409,
                detail="Disconnect this hub before renaming it — it has an active session."
            )

        async with AsyncSessionLocal() as db:
            # Does the NEW name already exist for this user? Block a silent collision.
            collision = await db.execute(
                select(HubConfig).where(HubConfig.user_id == user_id, HubConfig.hub_name == config.hub_name)
            )
            if collision.scalar_one_or_none():
                raise HTTPException(status_code=409, detail=f"A hub named '{config.hub_name}' already exists.")

            result = await db.execute(
                select(HubConfig).where(HubConfig.user_id == user_id, HubConfig.hub_name == config.original_hub_name)
            )
            existing = result.scalar_one_or_none()
            if not existing:
                raise HTTPException(status_code=404, detail=f"Hub '{config.original_hub_name}' not found.")

            existing.hub_name = config.hub_name
            existing.server_ip = config.server_ip
            existing.sender_port = config.sender_port
            existing.receiver_port = config.receiver_port
            existing.sender_username = config.sender_username
            existing.receiver_username = config.receiver_username
            _apply_passwords(existing, config)
            _apply_profile_fields(existing, config, is_admin)
            existing.updated_at = datetime.now(timezone.utc)
            await db.commit()

        audit_log.write_audit_background(
            user_id, current_user["username"], "hub_config_saved",
            detail=f"renamed hub '{config.original_hub_name}' -> '{config.hub_name}'", severity="info"
        )
        # NOTE: past order history / statistics stored in Redis under the
        # OLD hub_name are NOT migrated by this rename -- they're keyed by
        # (user_id, hub_name) throughout session_manager.py, and safely
        # migrating that live could touch a lot of keys with real risk of
        # getting it wrong. They aren't deleted either -- just no longer
        # reachable through the UI (which always queries by the CURRENT
        # hub_name) until their normal Redis TTL expires. If you need that
        # history preserved under the new name, say so explicitly and this
        # can be done as its own careful, tested pass rather than folded
        # silently into a rename.
        return {"message": "Hub renamed", "hub_name": config.hub_name, "action": "renamed"}

    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(HubConfig).where(
                HubConfig.user_id == current_user["user_id"],
                HubConfig.hub_name == config.hub_name
            )
        )
        existing = result.scalar_one_or_none()

        if existing:
            existing.server_ip = config.server_ip
            existing.sender_port = config.sender_port
            existing.receiver_port = config.receiver_port
            existing.sender_username = config.sender_username
            existing.receiver_username = config.receiver_username
            _apply_passwords(existing, config)
            _apply_profile_fields(existing, config, is_admin)
            existing.updated_at = datetime.now(timezone.utc)
        else:
            if config.sender_password == 'KEEP_EXISTING' or config.receiver_password == 'KEEP_EXISTING':
                raise HTTPException(status_code=400, detail="Passwords required for new hub")
            _new = HubConfig(
                user_id=current_user["user_id"],
                hub_name=config.hub_name,
                server_ip=config.server_ip,
                sender_port=config.sender_port,
                receiver_port=config.receiver_port,
                sender_username=config.sender_username,
                receiver_username=config.receiver_username,
                sender_password_encrypted=settings.encrypt_password(config.sender_password) if config.sender_password else "",
                receiver_password_encrypted=settings.encrypt_password(config.receiver_password) if config.receiver_password else "",
            )
            _apply_profile_fields(_new, config, is_admin)
            db.add(_new)

        await db.commit()

    audit_log.write_audit_background(
        current_user["user_id"], current_user["username"], "hub_config_saved",
        detail=f"{'updated' if existing else 'created'} hub config '{config.hub_name}'", severity="info"
    )

    # a live session takes the live fields at once and is told what needs a reconnect
    changed = None
    try:
        changed = await mmtp_manager.apply_config_change(user_id, config.hub_name, await _load_hub(user_id, config.hub_name))
    except Exception:
        logger.warning("could not apply the hub config change to the live session", exc_info=True)
    return {"message": "Configuration saved", "hub_name": config.hub_name,
            "action": "updated" if existing else "created",
            "live_session": None if changed is None else changed}


@router.get("/api/config/hubs")
async def list_hub_configs(current_user: dict = Depends(get_current_user)):
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(HubConfig).where(HubConfig.user_id == current_user["user_id"])
        )
        configs = result.scalars().all()
        return [{"id": c.id, "hub_name": c.hub_name, "server_ip": c.server_ip,
                 "sender_port": c.sender_port, "receiver_port": c.receiver_port,
                 "sender_username": c.sender_username, "receiver_username": c.receiver_username,
                 "mode": _mode(c), **_profile_dict(c),
                 "session_stale": mmtp_manager.stale_fields(current_user["user_id"], c),
                 "is_active": c.is_active,
                 "created_at": c.created_at.isoformat() if c.created_at else None}
                for c in configs]

@router.get("/api/config/hub/{hub_name}")
async def get_hub_config(hub_name: str, current_user: dict = Depends(get_current_user)):
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(HubConfig).where(
                HubConfig.user_id == current_user["user_id"],
                HubConfig.hub_name == hub_name
            )
        )
        config = result.scalar_one_or_none()
        if not config:
            raise HTTPException(status_code=404, detail="Hub config not found")
        return {"hub_name": config.hub_name, "server_ip": config.server_ip,
                "sender_port": config.sender_port, "receiver_port": config.receiver_port,
                "sender_username": config.sender_username, "receiver_username": config.receiver_username,
                "mode": _mode(config), **_profile_dict(config)}

@router.delete("/api/config/hub/{hub_name}")
async def delete_hub_config(hub_name: str, current_user: dict = Depends(get_current_user)):
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(HubConfig).where(
                HubConfig.user_id == current_user["user_id"],
                HubConfig.hub_name == hub_name
            )
        )
        config = result.scalar_one_or_none()
        if not config:
            raise HTTPException(status_code=404, detail="Hub config not found")
        await db.delete(config)
        await db.commit()

    audit_log.write_audit_background(
        current_user["user_id"], current_user["username"], "hub_config_deleted",
        detail=f"deleted hub config '{hub_name}'", severity="warning"
    )
    return {"message": f"Hub config '{hub_name}' deleted"}

_BLOCKED_PROBE_NAMES = {"localhost", "postgres", "redis", "redpanda", "console", "redpanda-console",
                        "nginx", "backend", "kafka", "host.docker.internal", "metadata.google.internal"}
_BLOCKED_PROBE_NETS = [ipaddress.ip_network(n) for n in
                       ("127.0.0.0/8", "169.254.0.0/16", "0.0.0.0/8", "224.0.0.0/4", "::1/128", "fe80::/10",
                        "10.250.99.0/24")]  # 10.250.99.0/24 = this deployment's own docker network


async def _reject_internal_probe_target(host) -> None:
    """The connection-test endpoints open a TCP connection to a user-supplied
    host:port from INSIDE the docker network, which makes them a port
    scanner for the stack's own services (Postgres, Redis, Redpanda, cloud
    metadata...). Hubs and Oracle servers legitimately live on private
    ranges, so private addresses stay allowed -- only the stack itself,
    loopback and link-local targets are refused. Hostnames are resolved
    and every resulting address is checked, so a DNS name pointing at
    127.0.0.1 doesn't get around it."""
    h = str(host or "").strip().lower().rstrip(".")
    if not h:
        raise HTTPException(status_code=400, detail="host is required")
    if h in _BLOCKED_PROBE_NAMES or h.startswith("marketsim-"):
        raise HTTPException(status_code=400, detail="That address is not allowed as a connection-test target")
    try:
        addrs = {ipaddress.ip_address(h)}
    except ValueError:
        try:
            infos = await asyncio.get_running_loop().getaddrinfo(h, None, proto=socket.IPPROTO_TCP)
            addrs = {ipaddress.ip_address(i[4][0]) for i in infos}
        except Exception:
            return  # unresolvable: the probe itself will report dns_error
    for a in addrs:
        if any(a in net for net in _BLOCKED_PROBE_NETS):
            raise HTTPException(status_code=400, detail="That address is not allowed as a connection-test target")


@router.post("/api/config/test-connection")
async def test_hub_connection(data: dict, current_user: dict = Depends(get_current_user)):
    """
    Tests raw TCP connectivity to a hub's sender/receiver MMTP ports.
    Purely per-hub -- has nothing to do with the (global, shared) Oracle DB
    any more. Pass `hub_name` to test a saved hub's ports, or pass
    server_ip/sender_port/receiver_port directly to test unsaved values
    from the Edit Configuration modal.

    Per-port failure reasons:
      - dns_error : hostname does not resolve
      - refused   : host reachable, nothing listening on that port
      - timeout   : no response within 5s
      - ok        : connected successfully
    """
    hub_name = data.get('hub_name')
    server_ip = data.get('server_ip')
    sender_port = data.get('sender_port')
    receiver_port = data.get('receiver_port')

    if hub_name:
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                select(HubConfig).where(
                    HubConfig.user_id == current_user["user_id"],
                    HubConfig.hub_name == hub_name
                )
            )
            saved_cfg = result.scalar_one_or_none()
        if saved_cfg:
            server_ip = server_ip or saved_cfg.server_ip
            sender_port = sender_port or saved_cfg.sender_port
            receiver_port = receiver_port or saved_cfg.receiver_port

    if not server_ip or not (sender_port or receiver_port):
        raise HTTPException(status_code=400, detail="server_ip and at least one of sender_port / receiver_port required")
    await _reject_internal_probe_target(server_ip)

    async def _probe(host: str, port: int) -> dict:
        try:
            _, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), timeout=5.0
            )
            writer.close()
            await writer.wait_closed()
            return {"port": port, "status": "ok", "detail": "Connected successfully"}
        except asyncio.TimeoutError:
            return {"port": port, "status": "timeout",
                    "detail": f"No response from {host}:{port} within 5s — "
                              f"host may be unreachable from this network/container"}
        except socket.gaierror as e:
            return {"port": port, "status": "dns_error",
                    "detail": f"Could not resolve hostname '{host}': {e.strerror or e}"}
        except ConnectionRefusedError:
            return {"port": port, "status": "refused",
                    "detail": f"{host}:{port} refused the connection — "
                              f"host is reachable but nothing is listening on this port"}
        except OSError as e:
            return {"port": port, "status": "error", "detail": str(e)}

    _skip = {"port": 0, "status": "skipped", "detail": "This side is not configured"}
    sender_result, receiver_result = await asyncio.gather(
        _probe(server_ip, int(sender_port)) if sender_port else asyncio.sleep(0, _skip),
        _probe(server_ip, int(receiver_port)) if receiver_port else asyncio.sleep(0, _skip),
    )

    return {
        "server_reachable": sender_result["status"] == "ok" or receiver_result["status"] == "ok",
        "sender_port": sender_result,
        "receiver_port": receiver_result,
    }


# === DATABASE CONFIGURATION (per-user, stored in Postgres — mirrors hub_configs) ===
#
# Each user has their OWN Oracle DB config, completely independent of every
# other user -- this is the corrected design after the earlier "global"
# version turned out not to match the actual requirement (each user should
# be able to point at their own DB, or none at all, without affecting
# anyone else). There is no persistent connection kept alive between
# queries either way -- every query opens its own connection with that
# user's credentials and closes it when done (see oracle_refdata.py).

_DB_OPTION_FIELDS = ("db_connect_type", "db_dsn", "db_auth_mode", "db_client_mode", "db_protocol",
                     "db_ssl_dn_match", "db_wallet_location", "db_connect_timeout")


def _db_fields(config) -> dict:
    """Column values of a DbConfigCreate (shared by create / update / rename)."""
    d = {"db_name": config.db_name or "", "db_server_ip": config.db_server_ip or "", "db_port": config.db_port or 1521,
         "db_sid": config.db_sid or None, "db_username": config.db_username}
    d.update({k: getattr(config, k) for k in _DB_OPTION_FIELDS})
    d["db_dsn"] = (d["db_dsn"] or "").strip() or None
    d["db_wallet_location"] = (d["db_wallet_location"] or "").strip() or None
    return d


def _apply_db_fields(row, config) -> None:
    for k, v in _db_fields(config).items():
        setattr(row, k, v)


def _creds_from_fields(f, password: str) -> UserOracleCredentials:
    """Build credentials from a row / dict / DbConfigCreate; ValueError = invalid combination."""
    g = (lambda k, d=None: f.get(k, d)) if isinstance(f, dict) else (lambda k, d=None: getattr(f, k, d))
    return UserOracleCredentials(
        db_server_ip=g("db_server_ip") or "", db_port=g("db_port") or 1521, db_name=g("db_name") or "",
        db_sid=g("db_sid"), db_username=g("db_username") or "", db_password=password or "",
        connect_type=g("db_connect_type") or "auto", dsn_override=g("db_dsn"), auth_mode=g("db_auth_mode") or "default",
        client_mode=g("db_client_mode") or "auto", protocol=g("db_protocol") or "tcp",
        ssl_server_dn_match=bool(g("db_ssl_dn_match", True)), wallet_location=g("db_wallet_location"),
        connect_timeout=g("db_connect_timeout") or 10)


def _validated_creds(f, password: str = "x") -> UserOracleCredentials:
    try:
        return _creds_from_fields(f, password)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


async def _reject_internal_db_targets(creds: UserOracleCredentials) -> None:
    for host, _port in creds.endpoints():
        await _reject_internal_probe_target(host)


@router.get("/api/config/db/client-info")
async def db_client_info(current_user: dict = Depends(get_current_user)):
    """Which Oracle driver mode this backend runs (thin / thick + client version) and which servers that reaches."""
    return oracle_client_info()


@router.get("/api/config/db")
async def list_db_configs(current_user: dict = Depends(get_current_user)):
    """List the CALLING USER's own saved DB config sets (passwords
    omitted). Per-user, multi-set -- each user only ever sees their own."""
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(UserDbConfig).where(UserDbConfig.user_id == current_user["user_id"])
            .order_by(UserDbConfig.config_name)
        )
        configs = result.scalars().all()
        return {
            "configs": [
                {
                    "config_name": c.config_name,
                    "db_name": c.db_name,
                    "db_server_ip": c.db_server_ip,
                    "db_port": c.db_port,
                    "db_sid": c.db_sid,
                    "db_username": c.db_username,
                    **{k: getattr(c, k) for k in _DB_OPTION_FIELDS},
                    "is_active": c.is_active,
                    "updated_at": c.updated_at.isoformat() if c.updated_at else None,
                }
                for c in configs
            ]
        }

@router.post("/api/config/db")
async def save_db_config(config: DbConfigCreate, current_user: dict = Depends(get_current_user)):
    """Create or update ONE named DB config set for the calling user.
    Does not change which config is active. The very first config a user
    ever saves is automatically marked active."""
    user_id = current_user["user_id"]
    await _reject_internal_db_targets(_validated_creds(config))   # 400 on an impossible combination / the stack's own services
    is_rename = bool(config.original_config_name and config.original_config_name != config.config_name)

    if is_rename:
        async with AsyncSessionLocal() as db:
            collision = await db.execute(
                select(UserDbConfig).where(
                    UserDbConfig.user_id == user_id, UserDbConfig.config_name == config.config_name
                )
            )
            if collision.scalar_one_or_none():
                raise HTTPException(status_code=409, detail=f"A DB configuration named '{config.config_name}' already exists.")

            result = await db.execute(
                select(UserDbConfig).where(
                    UserDbConfig.user_id == user_id, UserDbConfig.config_name == config.original_config_name
                )
            )
            existing = result.scalar_one_or_none()
            if not existing:
                raise HTTPException(status_code=404, detail=f"DB configuration '{config.original_config_name}' not found.")

            existing.config_name = config.config_name
            _apply_db_fields(existing, config)
            if config.db_password and config.db_password != 'KEEP_EXISTING':
                existing.db_password_encrypted = settings.encrypt_password(config.db_password)
            existing.updated_at = datetime.now(timezone.utc)
            await db.commit()

        audit_log.write_audit_background(
            user_id, current_user["username"], "db_config_changed",
            detail=f"renamed DB config '{config.original_config_name}' -> '{config.config_name}'", severity="info"
        )
        return {"message": "DB configuration renamed", "config_name": config.config_name, "action": "renamed"}

    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(UserDbConfig).where(
                UserDbConfig.user_id == user_id, UserDbConfig.config_name == config.config_name
            )
        )
        existing = result.scalar_one_or_none()

        if existing:
            _apply_db_fields(existing, config)
            if config.db_password and config.db_password != 'KEEP_EXISTING':
                existing.db_password_encrypted = settings.encrypt_password(config.db_password)
        else:
            if not config.db_password or config.db_password == 'KEEP_EXISTING':
                raise HTTPException(status_code=400, detail="Password required for a new DB configuration")
            count_result = await db.execute(select(UserDbConfig).where(UserDbConfig.user_id == user_id))
            is_first = len(count_result.scalars().all()) == 0
            db.add(UserDbConfig(
                user_id=user_id,
                config_name=config.config_name,
                **_db_fields(config),
                db_password_encrypted=settings.encrypt_password(config.db_password),
                is_active=is_first,
            ))

        await db.commit()

    audit_log.write_audit_background(
        user_id, current_user["username"], "db_config_changed",
        detail=f"saved DB config '{config.config_name}'", severity="info"
    )
    return {"message": f"Database configuration '{config.config_name}' saved"}

@router.delete("/api/config/db/{config_name}")
async def delete_db_config(config_name: str, current_user: dict = Depends(get_current_user)):
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(UserDbConfig).where(
                UserDbConfig.user_id == current_user["user_id"], UserDbConfig.config_name == config_name
            )
        )
        cfg = result.scalar_one_or_none()
        if not cfg:
            raise HTTPException(status_code=404, detail="DB configuration not found")
        await db.delete(cfg)
        await db.commit()

    audit_log.write_audit_background(
        current_user["user_id"], current_user["username"], "db_config_changed",
        detail=f"deleted DB config '{config_name}'", severity="warning"
    )
    return {"message": f"'{config_name}' deleted"}

@router.post("/api/config/db/{config_name}/activate")
async def activate_db_config(config_name: str, current_user: dict = Depends(get_current_user)):
    """Mark ONE of the calling user's DB config sets active, deactivating
    all their others -- the DB equivalent of connecting to a hub. Takes
    effect on the very next query (oracle_refdata.py opens a fresh
    connection per query, so there's nothing to "reconnect" here)."""
    user_id = current_user["user_id"]
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(UserDbConfig).where(UserDbConfig.user_id == user_id))
        all_configs = result.scalars().all()
        target = next((c for c in all_configs if c.config_name == config_name), None)
        if not target:
            raise HTTPException(status_code=404, detail="DB configuration not found")
        for c in all_configs:
            c.is_active = (c.config_name == config_name)
        await db.commit()

    audit_log.write_audit_background(
        user_id, current_user["username"], "db_config_changed",
        detail=f"activated DB config '{config_name}'", severity="info"
    )
    return {"message": f"'{config_name}' is now active"}

@router.post("/api/config/db/test")
async def test_db_connection(data: dict, current_user: dict = Depends(get_current_user)):
    """
    Tests a DB connection using the CALLING USER's credentials. Pass
    fields directly to test unsaved edits from the Database Configuration
    form. Pass {"config_name": "..."} to test one of the calling user's
    already-saved configs (falls back to their active one if omitted and
    no fields given). Opens one connection, tests it, closes it.
    """
    config_name = data.get('config_name')
    fields: dict = {}
    password = data.get('db_password')

    saved_cfg = None
    if config_name or not (data.get('db_server_ip') or data.get('db_dsn')):
        async with AsyncSessionLocal() as db:
            q = select(UserDbConfig).where(UserDbConfig.user_id == current_user["user_id"])
            q = q.where(UserDbConfig.config_name == config_name) if config_name else q.where(UserDbConfig.is_active == True)
            saved_cfg = (await db.execute(q)).scalar_one_or_none()

    if saved_cfg:
        fields = {k: getattr(saved_cfg, k) for k in ("db_name", "db_server_ip", "db_port", "db_sid", "db_username") + _DB_OPTION_FIELDS}
        if not password or password == 'KEEP_EXISTING':
            try:
                password = settings.decrypt_password(saved_cfg.db_password_encrypted)
            except Exception:
                password = ""
    # explicitly supplied (unsaved) form values win over the saved row
    for k in list(fields) + [k for k in data if k.startswith("db_")]:
        if k in data and k != "db_password" and (data[k] is not None or k == "db_sid"):
            fields[k] = data[k]
    if password == 'KEEP_EXISTING':
        password = ""

    creds = _validated_creds(fields, password or "")
    await _reject_internal_db_targets(creds)
    result = await oracle_test_connection(creds)
    return {"db": result}


