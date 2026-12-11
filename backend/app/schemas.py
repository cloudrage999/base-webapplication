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
from datetime import datetime
from typing import Dict, Optional
from pathlib import Path

from fastapi import FastAPI, WebSocket, HTTPException, Depends, WebSocketDisconnect, status, Request
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.responses import Response
from pydantic import BaseModel, Field, field_validator, model_validator, ValidationInfo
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

# === PYDANTIC MODELS ===

class UserLogin(BaseModel):
    # bounded: an unbounded field is a free way to make the server parse and hash megabytes per request
    username: str = Field(..., max_length=64)
    password: str = Field(..., max_length=128)
    captcha_token: Optional[str] = Field(None, max_length=8192)
    # Self-hosted fallback captcha (see security_utils.generate_simple_captcha) --
    # used when no hCaptcha secret key is configured. Both are sent together
    # by the frontend when the "simple" captcha mode is active.
    simple_captcha_id: Optional[str] = Field(None, max_length=64)
    simple_captcha_answer: Optional[str] = Field(None, max_length=32)
    remember_device: bool = False

class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user_id: int
    username: str
    role: str
    must_change_password: bool = False
    device_token: Optional[str] = None
    mfa_enroll_required: bool = False      # the MFA policy covers this person: set up an authenticator app before anything else

class DeviceLoginRequest(BaseModel):
    device_token: str

class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str

class UserCreate(BaseModel):
    # BOUNDS (2026-09): email removed from the app entirely, per request --
    # it was already flagged (see config.js's escapeHtml comment) as
    # unvalidated free text with no format check and no length bound,
    # rendered into the admin Users table. Rather than keep patching a
    # field nobody wants, it's gone: not accepted here, not stored, not
    # shown. The `email` column stays in the database schema/model
    # (dropping a live column needs a real migration this project
    # deliberately doesn't have -- see schema.sql's own header comment --
    # so it's left as a harmless, permanently-unused column rather than
    # risking a migration step against a database this code doesn't
    # control the deployment of).
    username: str
    password: str
    role: str = "user"

    @field_validator('username')
    @classmethod
    def username_valid(cls, v):
        try:
            validate_username(v)
        except PasswordPolicyError as e:
            raise ValueError(str(e))
        return v

    @field_validator('password')
    @classmethod
    def password_valid(cls, v, info: ValidationInfo):
        # Shared policy (security_utils.validate_password_strength) so this
        # can never drift from the rules enforced on admin-reset and
        # self-service change -- one function, one set of rules.
        try:
            validate_password_strength(v, username=info.data.get('username'))
        except PasswordPolicyError as e:
            raise ValueError(str(e))
        return v

    @field_validator('role')
    @classmethod
    def role_valid(cls, v):
        if v not in ['user', 'admin']:
            raise ValueError('Role must be user or admin')
        return v

class HubConfigCreate(BaseModel):
    # BOUNDS (2026-09): none of these text fields had ANY length limit
    # before this -- they map to VARCHAR(100) columns in Postgres
    # (models.py's HubConfig), so an oversized value didn't get a clean
    # validation error, it hit the DB and came back as a raw 500. Bounds
    # below (min 3 / max 24) applied uniformly per request. Note this
    # genuinely constrains server_ip to 24 characters -- fine for any
    # IPv4 address (max 15 chars) but tight for a long fully-qualified
    # hostname; flagged, not silently widened, since it was asked for
    # explicitly and a real deployment's hub is very likely addressed by
    # IP anyway.
    hub_name: str = Field(..., min_length=3, max_length=24)
    server_ip: str = Field(..., min_length=3, max_length=24)
    # Sender and receiver are INDEPENDENT (hotfix 21): fill both (the classic order flow), only the sender (a
    # producer that just sends) or only the receiver (a subscriber that just listens). A side left blank
    # (port 0 / empty login) is simply not connected. At least one side must be complete -- see _sides_ok below.
    sender_port: int = 0
    receiver_port: int = 0
    sender_username: str = Field("", max_length=24)
    sender_password: str = Field("", max_length=24)
    receiver_username: str = Field("", max_length=24)
    receiver_password: str = Field("", max_length=24)
    # item 5 (2026-08): supports a genuine rename. When set and different
    # from hub_name, the row matching (user_id, original_hub_name) is
    # updated in place (including its hub_name column) instead of the old
    # behavior of looking up by the NEW name -- which found nothing,
    # created a brand new row, and silently left the original orphaned.
    # That's exactly why the hub name field was disabled during edit
    # before this fix: unlocking it without this would have been a real
    # data-integrity footgun, not just an inconvenience.
    #
    # BOUNDS NOTE: deliberately NOT given the same max_length=24 as
    # hub_name above -- this carries the EXISTING (possibly pre-dating
    # this bound) hub_name for lookup only, never stored as a new value.
    # A hub created before this validation existed, with a longer name,
    # must still be reachable/renameable here.
    original_hub_name: Optional[str] = None

    # Per-hub profile (migrations/0002). Anything left out (None) comes from `profile` (see hub_profiles.py).
    profile: str = Field("custom", max_length=20)
    window_size: Optional[int] = Field(None, ge=1, le=100000)
    rate_limit: Optional[int] = Field(None, ge=0, le=1000000)       # orders/s, this user on this hub; 0 = unlimited
    rate_burst: Optional[int] = Field(None, ge=0, le=1000000)
    hub_rate_limit: int = Field(0, ge=0, le=1000000)                # orders/s shared by everyone on this hub login
    rate_mode: Optional[str] = Field(None, pattern="^(shape|refuse)$")
    allow_fault_injection: bool = False

    @field_validator('profile')
    @classmethod
    def _profile_known(cls, v):
        from hub_profiles import PROFILES
        if v not in PROFILES:
            raise ValueError(f"unknown profile '{v}' (one of: {', '.join(PROFILES)})")
        return v

    @field_validator('server_ip')
    @classmethod
    def validate_ip(cls, v):
        import re
        ip_pattern = r'^(\d{1,3}\.){3}\d{1,3}$'
        if not re.match(ip_pattern, v) and not v.replace('.', '').replace('-', '').isalnum():
            raise ValueError('Invalid server IP or hostname')
        return v

    @field_validator('sender_port', 'receiver_port')
    @classmethod
    def validate_port(cls, v):
        if v != 0 and not (1 <= v <= 65535):
            raise ValueError('Port must be between 1 and 65535 (or 0 to leave this side out)')
        return v

    @model_validator(mode="after")
    def _sides_ok(self):
        v = self.__dict__
        def side(port, user, pw):
            filled = [bool(port), bool((user or "").strip()), bool((pw or "").strip())]
            if any(filled) and not all(filled):
                return None            # half-filled
            return all(filled)
        s, r = side(v.get("sender_port"), v.get("sender_username"), v.get("sender_password")), \
            side(v.get("receiver_port"), v.get("receiver_username"), v.get("receiver_password"))
        if s is None:
            raise ValueError("Sender side is half filled: give port, username and password, or leave all three empty")
        if r is None:
            raise ValueError("Receiver side is half filled: give port, username and password, or leave all three empty")
        if not s and not r:
            raise ValueError("Fill in the sender, the receiver, or both")
        for name in ("sender_username", "receiver_username", "sender_password", "receiver_password"):
            val = v.get(name) or ""
            if val and len(val) < 3:
                raise ValueError(f"{name} must be at least 3 characters")
        return self

class DbConfigCreate(BaseModel):
    """One named Oracle DB config set, owned by a single user. A user can
    save several of these (like several hub configs) and mark one active
    at a time -- see /api/config/db/{config_name}/activate."""
    # BOUNDS (2026-09): same min 3 / max 24 as hub config fields, applied
    # uniformly. db_sid and db_password stay Optional and only get a
    # max_length -- both are legitimately submitted as empty/absent
    # (db_sid: no SID for this DB; db_password: some Oracle setups use
    # trust auth with a blank password), so a MINIMUM length would reject
    # a deliberately-empty value that isn't actually invalid.
    config_name: str = Field(..., min_length=3, max_length=24)
    # LIMITS (2026-10): host / user / password / service were capped at 24 chars (a FQDN or a 30-char Oracle
    # identifier did not fit). Oracle allows 128-char identifiers (30 before 12.2) and long passwords.
    db_name: str = Field("", max_length=128)                 # service name (empty when connect_type is sid/dsn)
    db_server_ip: str = Field("", max_length=255)            # host name / IP (empty when connect_type is dsn)
    db_port: Optional[int] = Field(1521, ge=1, le=65535)
    db_sid: Optional[str] = Field(None, max_length=128)
    db_username: str = Field(..., min_length=1, max_length=128)
    db_password: Optional[str] = Field(None, max_length=128)   # 'KEEP_EXISTING' preserves the stored one
    db_connect_type: str = Field("auto", pattern="^(auto|service|sid|dsn)$")
    db_dsn: Optional[str] = Field(None, max_length=2000)
    db_auth_mode: str = Field("default", pattern="^(default|sysdba|sysoper|sysbackup|sysdg|syskm|sysasm)$")
    db_client_mode: str = Field("auto", pattern="^(auto|thin|thick)$")
    db_protocol: str = Field("tcp", pattern="^(tcp|tcps)$")
    db_ssl_dn_match: bool = True
    db_wallet_location: Optional[str] = Field(None, max_length=255)
    db_connect_timeout: int = Field(10, ge=1, le=120)
    # item 9 (2026-08): mirrors HubConfigCreate.original_hub_name -- when set
    # and different from config_name, the row matching (user_id,
    # original_config_name) is renamed in place instead of creating a new row.
    #
    # BOUNDS NOTE: intentionally unbounded, same reasoning as
    # HubConfigCreate.original_hub_name above -- this is a lookup key for a
    # possibly pre-existing, possibly-longer name, never a new stored value.
    original_config_name: Optional[str] = None

class OrderRequest(BaseModel):
    # BOUNDS (2026-09): previously totally unbounded here -- the only size
    # check anywhere on this value was 9,500 BYTES deep inside
    # dynamic_sender.py's send_data_message(), meaning an oversized paste
    # into the "Raw Order" textarea was fully accepted by HTTP, parsed,
    # and processed through several layers before finally being rejected
    # at the very last step. 2000 is a generous ceiling above any real
    # single MMTP message and matches the textarea's own new maxlength
    # (orders-state.js), so an oversized paste is now rejected immediately
    # with a clear message instead of silently wasting work.
    message: str = Field(..., max_length=2000)
    hub_name: str
    # Optional idempotency key. A client that retries after a timeout sends the same id and gets the ORIGINAL result back
    # instead of a second order going to the hub.
    request_id: Optional[str] = Field(None, max_length=64, pattern=r"^[A-Za-z0-9._:-]+$")

class StructuredOrderRequest(BaseModel):
    message_type: str
    fields: Dict[str, str]
    hub_name: str


