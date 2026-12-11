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

from kafka_manager import KafkaManager, kafka_manager

router = APIRouter()


class _MainProxy:
    """Late-bound access to runtime objects owned by main.py (created at startup). Resolved at call time: no import cycle,
    and tests that monkeypatch `main.<name>` keep working."""
    def __getattr__(self, name):
        return getattr(sys.modules["main"], name)


_main = _MainProxy()

# === USER-SCOPED KAFKA VIEW ===
# The shared Redpanda Console has no per-user login and shows every
# topic/message for every user -- admin-only. Topics are named
# `user_{user_id}_hub_{hub_name}_{msg_type}`, so this gives non-admins a
# safe, scoped equivalent: their own topics only, with a message count.

def _list_user_kafka_topics_sync(bootstrap_servers: str, user_id: int, sasl_kwargs: dict) -> list:
    from kafka import KafkaConsumer, KafkaAdminClient, TopicPartition

    prefix = f"user_{user_id}_hub_"
    admin = KafkaAdminClient(bootstrap_servers=bootstrap_servers, request_timeout_ms=5000, **sasl_kwargs)
    try:
        all_topics = admin.list_topics()
    finally:
        admin.close()

    my_topics = [t for t in all_topics if t.startswith(prefix)]
    if not my_topics:
        return []

    consumer = KafkaConsumer(bootstrap_servers=bootstrap_servers, request_timeout_ms=5000, **sasl_kwargs)
    try:
        results = []
        for topic in my_topics:
            partitions = consumer.partitions_for_topic(topic) or set()
            tps = [TopicPartition(topic, p) for p in partitions]
            if not tps:
                continue
            begin = consumer.beginning_offsets(tps)
            end = consumer.end_offsets(tps)
            count = sum(end[tp] - begin[tp] for tp in tps)
            remainder = topic[len(prefix):]
            hub_name, _, msg_type = remainder.rpartition("_")
            # BUG FIX (2026-08, item 7): older builds of this app published
            # to two extra generic topics per hub -- "...{hub}_sent" and
            # "...{hub}_received" -- alongside the real per-type ones
            # ("...{hub}_0001", "...{hub}_0105", etc). Those generic topics
            # are retained under KAFKA_TOPIC_RETENTION_MS (default 7 days)
            # so they kept showing up here long after publish() itself was
            # fixed to only ever use real message types -- and their counts
            # were never meaningful next to the real per-type breakdown
            # (they don't even agree with each other: "sent" only counted
            # order-entry sends while "received" counted every response
            # type combined, so the two numbers were never comparable to
            # begin with). Now that every message is broken out by its
            # real type, these add nothing but confusion -- skip them.
            if msg_type in ("sent", "received"):
                continue
            results.append({
                "topic": topic, "hub_name": hub_name or remainder,
                "message_type": msg_type or "", "message_count": count, "partitions": len(tps),
            })
        return sorted(results, key=lambda r: r["message_count"], reverse=True)
    finally:
        consumer.close()


@router.get("/api/kafka/my-topics")
async def get_my_kafka_topics(current_user: dict = Depends(get_current_user)):
    if not HAS_KAFKA:
        raise HTTPException(status_code=503, detail="Kafka client library not available")
    bootstrap_servers = await app_config_module.get_config("KAFKA_BOOTSTRAP_SERVERS")
    sasl_kwargs = await KafkaManager._sasl_kwargs()
    try:
        topics = await asyncio.to_thread(_list_user_kafka_topics_sync, bootstrap_servers, current_user["user_id"], sasl_kwargs)
        return {"topics": topics, "total_messages": sum(t["message_count"] for t in topics)}
    except Exception as e:
        logger.error(f"Failed to list Kafka topics for user {current_user['user_id']}: {e}")
        raise HTTPException(status_code=503, detail=f"Could not reach Kafka: {e}")


