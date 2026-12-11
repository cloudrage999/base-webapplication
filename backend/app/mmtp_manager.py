# ruff: noqa: F401
from scenarios import evidence as _scn_evidence   # direct import: it used to be reached through main, where an unused-import cleanup removed it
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
import rate_limit as _rl
import config_awareness as _ca
from mmtp_service.diag import EventLog as _EventLog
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



class _MainProxy:
    """Late-bound access to runtime objects owned by main.py (session_manager is created at startup, market_feeds lazily).
    Looked up at call time, so tests that monkeypatch `main.<name>` keep working and there is no import cycle."""
    def __getattr__(self, name):
        return getattr(sys.modules["main"], name)


_main = _MainProxy()

# === MMTP MANAGER ===

from prometheus_client import Counter as _PCounter, Histogram as _PHistogram
RESP_BATCH_SECONDS = _PHistogram(
    "marketsim_resp_batch_seconds", "Time to process one batch of hub responses (Redis state machine)",
    buckets=(.0005, .001, .002, .005, .01, .025, .05, .1, .25, .5, 1, 2.5))
RESP_BATCH_ITEMS = _PCounter("marketsim_resp_items", "Hub responses taken through the response pipeline")

class _AbsentRole:
    """Stands in for the sender (or receiver) of a one-sided hub session, so code that indexes sess["sender"] / sess["receiver"]
    keeps working: it is falsy, never ready, and refuses to send."""
    ready_to_send = False
    session = None

    def __init__(self, role: str):
        self.role = role

    def __bool__(self):
        return False

    async def disconnect(self):
        return None

    async def connect(self):
        return True

    async def wait_until_started(self, timeout_s=10.0):
        return (True, None)

    async def send_orders_batch(self, orders):
        return [(False, "")] * len(orders)

    async def send_order_with_counter(self, *a, **k):
        return (False, "")

    async def send_raw_batch(self, items, layouts=None):
        return [(False, "this hub session has no sender (receiver-only configuration)")] * len(items)

    def get_stats(self):
        return {"absent": self.role}


def hub_roles(config) -> tuple:
    """(has_sender, has_receiver) from a hub config. A role is configured when it has a port and a username; leaving a side blank
    (port 0, empty username) makes a sender-only or receiver-only configuration - no schema change needed."""
    hs = bool(getattr(config, "sender_port", 0)) and bool((getattr(config, "sender_username", "") or "").strip())
    hr = bool(getattr(config, "receiver_port", 0)) and bool((getattr(config, "receiver_username", "") or "").strip())
    return hs, hr


def _iso_to_ts(v):
    """hubd sends RFC 3339 times; the UI and the sort want epoch seconds."""
    if isinstance(v, (int, float)) or v is None:
        return v
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


class MMTPManager:
    def __init__(self):
        self.sessions: Dict[str, dict] = {}
        self._attach_locks: Dict[str, asyncio.Lock] = {}   # one takeover at a time per user+hub (see reattach_session)
        # Buffer responses during WebSocket reconnect gap (page refresh)
        self._response_buffer: Dict[int, list] = {}
        self._max_buffer: int = 5000
        # BUG FIX (2026-09): on_response() below spawns a brand-new,
        # completely unbounded asyncio.create_task() for EVERY SINGLE
        # response received -- during a fast bulk send, responses can
        # burst into the hundreds or low thousands within a short window,
        # each one instantly trying to grab a Redis connection at nearly
        # the same moment. That was tolerable when the Redis client's
        # connection pool was unbounded (redis.from_url() with no
        # max_connections) -- it just let the connection count balloon to
        # match demand. Once that pool got an explicit ceiling (a
        # necessary fix in its own right, for predictable resource usage),
        # this pre-existing unbounded-fan-out pattern turned into a hard
        # wall: the (ceiling+1)th concurrent task gets an IMMEDIATE
        # ConnectionError instead of queueing, and that response is lost
        # -- which silently leaves its order stuck "pending" forever,
        # since update_order_response() never got to run for it.
        # This semaphore bounds how many _handle_response() calls can be
        # doing actual (Redis-touching) work at once -- excess responses
        # still get their task created instantly (cheap, doesn't block
        # the receiver's own read loop) but simply wait their turn for
        # the semaphore instead of all hammering Redis simultaneously.
        # This is the real fix (bounded, self-throttling demand); the
        # Redis pool ceiling is the backstop behind it, not the primary
        # defense.
        # PERFORMANCE (2026-09, receiving-rate investigation): fixed at
        # 100 with no way to tune it without a code change. The Redis
        # pool this bounds concurrent access to was itself raised to 500
        # (see auth.py's init_redis) specifically to give this headroom
        # to grow into -- so 100 is a starting point, not a measured
        # ceiling. Made env-configurable (matches the pattern already
        # used for REDIS_MAX_CONNECTIONS/DB_POOL_SIZE/
        # ORACLE_POOL_MAX_WORKERS) so it can be raised as an experiment
        # if response processing is ever confirmed -- with real
        # measurements, not guesswork -- to be the limiting factor during
        # a large receive burst, without needing a deploy to test it.
        # PERF (2026-10, multi-user response throughput): responses used to
        # be handled as one asyncio Task PER RESPONSE, all funnelled through
        # ONE process-wide semaphore, each doing its own Redis GET + MULTI/
        # EXEC (~6 socket round trips). Measured result: aggregate receive
        # throughput was a constant ~2k responses/s however many users were
        # active (each user got 1/N of it), and one user's single order
        # waited seconds behind everyone else's queued responses.
        # Now: every session owns a FIFO queue and ONE worker task that
        # drains it in batches (max _RESP_BATCH_MAX per turn), applying the
        # whole batch with a single MGET + single pipeline. Sessions don't
        # share a queue, semaphore or lock, so they cannot starve each
        # other, and the event loop round-robins between session workers.
        self._resp_queues: Dict[str, collections.deque] = {}
        self._resp_workers: Dict[str, asyncio.Task] = {}
        self._RESP_BATCH_MAX = int(os.getenv("MMTP_RESPONSE_BATCH_MAX", "400"))

    # ---- one subscription = one user ------------------------------------------------------------------------------------------
    _INSTANCE = f"{socket.gethostname()}-{os.getpid()}"
    _SUB_TTL = 600
    _pending_claims: Dict[str, list] = {}
    _listener = None

    @staticmethod
    def _sub_keys(config) -> list:
        """Registry keys of the subscriptions (server + port + login) this hub config would hold: sender and/or receiver."""
        ip = str(getattr(config, "server_ip", "") or "").strip().lower()
        out = []
        for role in ("sender", "receiver"):
            port, user = int(getattr(config, f"{role}_port", 0) or 0), (getattr(config, f"{role}_username", "") or "").strip().lower()
            if port and user:
                out.append(f"hubsub:{ip}:{port}:{role}:{user}")
        return out

    async def _takeover(self, loser_uid: int, loser_hub: str, by: str, winner_uid: int, ip: str):
        """End the session of the user who lost a subscription to someone else, and tell them why (this process owns the session)."""
        logger.warning(f"Hub takeover: {by} connecting to {ip} with the subscription of user {loser_uid}'s session '{loser_hub}' -- disconnecting the older session")
        try:
            await _main.session_manager.end_session(loser_uid, loser_hub, reason="hub_takeover")
        except Exception as e:
            logger.error(f"Failed to end takeover-displaced session: {e}")
        await self.disconnect_session(loser_uid, loser_hub)
        await _main.websocket_manager.send_to_user(loser_uid, {
            "type": "session_ended", "hub_name": loser_hub, "reason": "hub_takeover",
            "message": f"Disconnected: {by} connected to this same hub with the same subscription (login). Each user needs their own subscription."})

    async def _claim_subs(self, user_id: int, hub_name: str, keys: list, by: str, ip: str) -> list:
        r = auth.ctl()
        if r is None or not keys:
            return []
        val = f"{self._INSTANCE}|{user_id}|{hub_name}"
        claimed = []
        for k in keys:
            try:
                old = await r.set(k, val, ex=self._SUB_TTL, get=True)
            except Exception as e:
                logger.warning(f"subscription registry unavailable ({e}); only same-process takeover is enforced")
                return claimed
            claimed.append(k)
            if old and old != val:
                inst, ouid, ohub = (old.split("|", 2) + ["", ""])[:3] if isinstance(old, str) else ("", "", "")
                if ouid.isdigit() and int(ouid) != user_id and inst != self._INSTANCE:
                    try:
                        await r.publish("hub_takeover", json.dumps({"instance": inst, "uid": int(ouid), "hub": ohub, "by": by, "winner": user_id, "ip": ip}))
                    except Exception as e:
                        logger.warning(f"takeover notice failed: {e}")
        await self._ensure_listener()
        return claimed

    async def _release_subs(self, user_id: int, hub_name: str, keys: list):
        r = auth.ctl()
        if r is None or not keys:
            return
        val = f"{self._INSTANCE}|{user_id}|{hub_name}"
        for k in keys:
            try:
                if await r.get(k) == val:
                    await r.delete(k)
            except Exception:
                pass

    async def _refresh_subs(self, user_id: int, hub_name: str, keys: list):
        r = auth.ctl()
        if r is None:
            return
        val = f"{self._INSTANCE}|{user_id}|{hub_name}"
        for k in keys:
            try:
                if await r.get(k) == val:
                    await r.expire(k, self._SUB_TTL)
            except Exception:
                pass

    async def _ensure_listener(self):
        if self._listener is not None and not self._listener.done():
            return
        self._listener = asyncio.create_task(self._takeover_listener())

    async def _takeover_listener(self):
        while True:
            r = auth.ctl()
            if r is None:
                return
            try:
                ps = r.pubsub()
                await ps.subscribe("hub_takeover")
                async for m in ps.listen():
                    if m.get("type") != "message":
                        continue
                    try:
                        d = json.loads(m["data"])
                        if d.get("instance") == self._INSTANCE and f"{d['uid']}_{d['hub']}" in self.sessions:
                            await self._takeover(int(d["uid"]), d["hub"], d.get("by", "another user"), int(d.get("winner", 0)), d.get("ip", ""))
                    except Exception as e:
                        logger.error(f"bad takeover notice: {e}")
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.warning(f"takeover listener restarting: {e}")
                await asyncio.sleep(2)

    async def reattach_session(self, user_id: int, hub_name: str) -> bool:
        """Take over this user's live hubd session after the backend that owned it died or restarted.

        True when this backend now holds the session (it already did, or the takeover worked). False when there is
        nothing to take over (no hubd, no live hubd session, or it no longer matches the hub configuration) or another
        backend is doing it right now; the caller then treats the session as ended, as before."""
        if not _hubd_client.enabled():
            return False
        key = f"{user_id}_{hub_name}"
        if key in self.sessions:
            return True
        lock = self._attach_locks.setdefault(key, asyncio.Lock())
        async with lock:
            if key in self.sessions:
                return True
            r = auth.ctl()
            lease = f"hubd:adopt:{key}"
            token = f"{self._INSTANCE}:{time.monotonic_ns()}"
            if r is not None:
                try:
                    if not await r.set(lease, token, nx=True, ex=30):     # another backend is taking it over
                        return False
                except Exception:
                    logger.warning("takeover lease unavailable; continuing in this process only", exc_info=True)
                    r = None
            try:
                from database import AsyncSessionLocal
                from sqlalchemy import select
                async with AsyncSessionLocal() as db:
                    config = (await db.execute(select(HubConfig).where(HubConfig.user_id == user_id, HubConfig.hub_name == hub_name))).scalar_one_or_none()
                if config is None:
                    return False
                await self.create_session(user_id, hub_name, config, attach=True)
                await _main.session_manager.adopt_session(user_id, hub_name)
                logger.warning(f"Took over hub session {key} from a backend that stopped (hubd kept the hub connection)")
                return True
            except Exception as e:
                logger.warning(f"Could not take over hub session {key}: {e}")
                return False
            finally:
                if r is not None:
                    try:
                        if (await r.get(lease)) in (token, token.encode()):
                            await r.delete(lease)
                    except Exception:
                        logger.debug("takeover lease release failed", exc_info=True)

    async def create_session(self, user_id: int, hub_name: str, config: HubConfig,
                              connecting_username: str = "", attach: bool = False):
        """Open the hub session -- or, with attach=True (hubd only), take over the one hubd still holds for this user
        and hub after the backend that owned it died or restarted (see reattach_session)."""
        key = f"{user_id}_{hub_name}"
        if attach and not _hubd_client.enabled():
            raise _hubd_client.HubdNotAttachable("taking over a live session needs hubd (HUBD_URL)")
        if key in self.sessions:
            await self.disconnect_session(user_id, hub_name)

        # -- FEATURE (2026-07): enforce ONE active hub session per user --
        # Sessions were keyed only by (user_id, hub_name) -- create_session
        # only ever disconnected an existing session for the SAME hub. A
        # user could open sessions with hub A and hub B simultaneously,
        # each with its own live TCP connections, order counters, and
        # Redis stats. That's explicitly not wanted: one user, one hub, one
        # session at a time. Disconnect any OTHER hub this user currently
        # has open before proceeding.
        other_keys = [
            k for k in list(self.sessions.keys())
            if k.startswith(f"{user_id}_") and k != key
        ]
        for other_key in other_keys:
            other_hub = other_key[len(f"{user_id}_"):]
            logger.info(f"User {user_id} switching hubs -- disconnecting existing session with '{other_hub}' before connecting to '{hub_name}'")
            await self.disconnect_session(user_id, other_hub)

        # -- FEATURE (2026-09): enforce ONE active session per physical hub
        # LOGIN, across ALL users -- not just within one user's own sessions
        # (the block above). Two different app users can each have their own
        # HubConfig row (their own hub_name, their own id) that both happen
        # to point at the SAME physical hub server using the SAME actual
        # sender/receiver credentials -- e.g. a shared team login, or two
        # people who copied the same hub config. Previously this app had NO
        # concept of that collision at all: both users could hold their own
        # independent MMTPManager session believing they were both cleanly
        # connected, while in reality only whichever one the HUB ITSELF
        # decided to keep was actually still alive at the protocol level --
        # this app was entirely at the mercy of the remote hub's own
        # session-takeover behavior (if it even has one) to ever notice, and
        # even then only found out passively, up to ~2-4s later, via
        # _monitor_session's poll of the SENDER side's physical-connection
        # flag -- nothing proactively told the displaced user WHY, and
        # nothing guaranteed the takeover happened promptly or at all.
        #
        # This makes the app itself authoritative instead of relying on the
        # far end: before completing a new connection, scan every OTHER
        # user's live session for one whose config matches this one on
        # server_ip + sender_username + receiver_username (the actual login
        # identity -- NOT hub_name, since that's just this app's own local
        # label for the hub and is expected to differ between users). Any
        # match is a genuine same-login collision -- tear it down (both the
        # in-memory sockets AND its Redis session record, exactly like
        # _monitor_session already does for a hub-side drop) and tell that
        # user plainly why, over their own WebSocket, before this function
        # ever attempts to open the new connection. This also makes the
        # takeover deterministic and immediate instead of racing against
        # however long (or whether at all) the physical hub takes to notice
        # and drop the old connection on its own.
        # A hub has ONE sender port and ONE receiver port; a login (subscription) may be used by one user at a time. Two sessions
        # collide when they share the server AND (the sender port + sender login OR the receiver port + receiver login).
        mine = self._sub_keys(config)
        by = connecting_username or f"user {user_id}"
        for other_key, sess in list(self.sessions.items()):
            if sess.get("user_id") == user_id or sess.get("config") is None:
                continue
            if set(self._sub_keys(sess["config"])) & set(mine):
                await self._takeover(sess["user_id"], sess["hub_name"], by, user_id, config.server_ip)
        # Other backend processes: a Redis registry names who holds each subscription; the holder's process is told to drop it.
        claimed = await self._claim_subs(user_id, hub_name, mine, by, config.server_ip)
        self._pending_claims[key] = claimed

        has_sender, has_receiver = hub_roles(config)
        if not has_sender and not has_receiver:
            raise Exception("This hub configuration has neither a sender nor a receiver")
        sender_password = settings.decrypt_password(config.sender_password_encrypted) if has_sender else ""
        receiver_password = settings.decrypt_password(config.receiver_password_encrypted) if has_receiver else ""
        # PERFORMANCE (item 4, updated 2026-08 -- see the throughput
        # investigation): was previously hardcoded to the DynamicMMTPSender
        # constructor's own default of 200, silently far below what the
        # protocol layer (SessionConfig default 4000) and the frontend's
        # batch size (now 2000, matching this window exactly -- see
        # BATCH_SEND_SIZE in orders-core.js) both assumed. See
        # app_config.py's MMTP_WINDOW_SIZE comment.
        window_size = int(getattr(config, "window_size", None) or await app_config_module.get_config("MMTP_WINDOW_SIZE"))   # per-hub window wins over the global default
        faults_ok = await self._faults_allowed(config)

        # HUBD_URL set -> the Go daemon `hubd` owns the hub sockets (tools/hubd); same surface, see hubd_client.py.
        _use_hubd = await _hubd_client.available() if not attach else _hubd_client.enabled()
        if not has_sender:
            sender = _AbsentRole("sender")
        elif _use_hubd:
            sender = _hubd_client.HubdSender(
                config.server_ip, config.sender_port,
                config.sender_username, sender_password,
                window_size=window_size,
                session_id=f"{user_id}_{hub_name}_sender", owner=f"user_{user_id}",
            )
            sender.allow_faults = faults_ok
        else:
            sender = DynamicMMTPSender(
                config.server_ip, config.sender_port,
                config.sender_username, sender_password,
                window_size=window_size,
            )

        # Hub Lab (lab.py): wire-write stamps for this user's sent chunks.
        import lab as _lab
        _lacc = _lab.accumulator(user_id) if _lab.ENABLED else None
        if _lacc is not None and has_sender:
            sender.lab_sink = _lacc.on_sent

        logger.info(f"🔔 Setting callbacks for {hub_name}")

        def _make_counter_init(uid, hname):
            def _cb(next_seq_nb):
                asyncio.create_task(_main.session_manager.initialize_counter(uid, hname, next_seq_nb))
            return _cb

        # a takeover (attach) keeps the session's counters: re-initialising would move the backlog cut-off past orders
        # the previous backend sent moments ago and drop their responses
        if has_sender and not attach:
            sender.set_start_ack_callback(_make_counter_init(user_id, hub_name))
            sender.set_start_request_callback(_make_counter_init(user_id, hub_name))

        loop = asyncio.get_running_loop()

        # PERFORMANCE: track message volume in the seconds right after
        # connect. Reported delay/log-flood on connect is most likely the
        # hub replaying its backlog since our last synced sequence number
        # on START-REQ -- real protocol traffic, not app overhead, but
        # previously invisible. This counter + the one-shot summary log
        # (_log_connect_burst) turns "it feels slow" into a number.
        burst_counter = {"count": 0}

        def on_response(msg_id: str, response_data: str, message_type: str = ""):
            burst_counter["count"] += 1
            try:
                if len(response_data) >= 20:
                    message_type = response_data[16:20]
                else:
                    message_type = ""
            except Exception:
                message_type = ""

            # Design Scenarios: while a run records on this session, keep the RAW response (no parsing here).
            _scn_rec = _scn_evidence.ACTIVE.get(f"{user_id}_{hub_name}")
            if _scn_rec is not None:
                _scn_rec.on_response(msg_id, message_type, response_data)

            if _lacc is not None:
                # one socket-read stamp is shared by every frame of that read
                _lacc.on_response(msg_id, message_type, response_data, receiver.session.last_read_ns)

            # PERF (2026-09, real hub-backlog investigation -- see
            # should_process_response_fast's own docstring for the full
            # reasoning): this is a cheap, synchronous, cache-only check
            # for "is this provably backlog from a previous session" --
            # BEFORE paying for a Task object and a turn on the response
            # semaphore that a Task doing the exact same check would
            # otherwise need. A None result means the cache doesn't have
            # an answer yet (session just starting, or a backend restart)
            # -- fall through to the normal path exactly as before; only
            # a definite False (provably backlog) skips task creation.
            fast_verdict = _main.session_manager.should_process_response_fast(user_id, hub_name, msg_id)
            if fast_verdict is False:
                return

            # Already on the event loop: just enqueue. The session's single
            # worker drains the queue in batches (see _response_worker).
            self._enqueue_response(user_id, hub_name, msg_id, response_data, message_type)

        # CONFIG (2026-09): whether to request "START WITH NEXT MESSAGE!"
        # (skip backlog) or the default resume-from-sync behavior -- see
        # DynamicMMTPReceiver's own docstring/comment for why this is
        # opt-in rather than always-on. Read once per connect (not cached
        # long-term) so toggling it in Configuration takes effect on the
        # user's next connect without a backend restart.
        from app_config import get_config
        start_with_next = (await get_config("MMTP_START_WITH_NEXT_MESSAGE")).strip().lower() == "true"

        def on_processed(order_id: str, response_data: str, message_type: str):
            # hubd already gated this response and applied it via respd: broadcast only.
            burst_counter["count"] += 1
            if _lacc is not None:
                _lacc.on_response(order_id, message_type, response_data, receiver.session.last_read_ns)
            if key_ not in self.sessions:
                return
            self._broadcast_results(user_id, hub_name, [(order_id, response_data, message_type)])

        key_ = f"{user_id}_{hub_name}"

        def push_provider():
            sc = _main.session_manager._start_counter_cache.get(key_)
            if sc is None:
                return None
            return {"prefix": f"order_data:{user_id}:{hub_name}:",
                    "stats": f"session_stats:{user_id}:{hub_name}",
                    "ttl": _main.session_manager.SESSION_TTL, "start_counter": int(sc)}

        # Receiver-only session (no sender configured): nothing to match responses to, so every message goes to the live feed
        # (feed_tap.py) instead of the order-response pipeline. A session WITH a sender is exactly as before.
        feed_tap = None
        if not has_receiver:
            receiver = _AbsentRole("receiver")
        elif not has_sender:
            import feed_tap as _ft
            feed_tap = _ft.FeedTap(user_id, hub_name)

            def on_feed(_oid, app_text, _mtype=""):
                feed_tap.add(app_text)

            if _use_hubd:
                receiver = _hubd_client.HubdReceiver(
                    config.server_ip, config.receiver_port, config.receiver_username, receiver_password,
                    on_message_callback=on_feed, start_with_next=start_with_next,
                    session_id=f"{user_id}_{hub_name}_receiver", owner=f"user_{user_id}", feed_mode=True)
            else:
                receiver = DynamicMMTPReceiver(
                    config.server_ip, config.receiver_port, config.receiver_username, receiver_password,
                    on_message_callback=on_feed, start_with_next=start_with_next, feed_mode=True)
        elif _use_hubd:
            receiver = _hubd_client.HubdReceiver(
                config.server_ip, config.receiver_port,
                config.receiver_username, receiver_password,
                on_message_callback=on_response,
                start_with_next=start_with_next,
                session_id=f"{user_id}_{hub_name}_receiver", owner=f"user_{user_id}",
                push_provider=push_provider, on_processed=on_processed,
            )
        else:
            receiver = DynamicMMTPReceiver(
                config.server_ip, config.receiver_port,
                config.receiver_username, receiver_password,
                on_message_callback=on_response,
                start_with_next=start_with_next,
            )

        # PERFORMANCE: sender and receiver connect were awaited
        # SEQUENTIALLY (sender fully handshakes, THEN receiver starts) even
        # though they're two independent TCP connections. Running them
        # concurrently roughly halves the wall-clock time a user waits
        # after pressing Connect.
        if faults_ok and not _use_hubd:
            for _r in (sender, receiver):
                if hasattr(_r, "session"):
                    _r.session.faults.allowed = True
        elif faults_ok and _use_hubd and hasattr(receiver, "allow_faults"):
            receiver.allow_faults = True
        if attach:
            for _r in (sender, receiver):
                if hasattr(_r, "attach"):
                    _r.attach = True
        logger.info(f"🔌 Connecting {'sender+receiver' if has_sender and has_receiver else ('sender only' if has_sender else 'receiver only')} to {config.server_ip} (parallel)")
        sender_ok, receiver_ok = await asyncio.gather(
            sender.connect(),
            receiver.connect(),
            return_exceptions=True,
        )
        if isinstance(sender_ok, Exception):
            logger.error(f"Sender connect raised: {sender_ok}")
            sender_ok = False
        if isinstance(receiver_ok, Exception):
            logger.error(f"Receiver connect raised: {receiver_ok}")
            receiver_ok = False

        if not sender_ok and not receiver_ok:
            raise Exception(("Sender and receiver connection both failed" if has_sender and has_receiver else "Hub connection failed")
                                + self._refusal_detail(sender, receiver))
        if not sender_ok:
            await receiver.disconnect()
            raise Exception("Sender connection failed" + self._refusal_detail(sender, None))
        if not receiver_ok:
            await sender.disconnect()
            raise Exception("Receiver connection failed" + self._refusal_detail(None, receiver))

        # The receiver's TCP connect succeeding says nothing about whether
        # the hub accepted its login and START request. Wait for that
        # answer so a refused receiver is reported as a failed connect
        # instead of a "connected" session that silently receives nothing.
        started, start_reason = await receiver.wait_until_started(10.0)
        if started is False:
            await sender.disconnect()
            await receiver.disconnect()
            raise Exception(f"Receiver connection failed: {start_reason}")
        if started is None:
            logger.warning(f"Receiver for {key} has not been acknowledged by the hub after 10s -- continuing")
            await _main.websocket_manager.send_to_user(user_id, {
                "type": "hub_warning", "hub_name": hub_name,
                "message": "The hub has not confirmed the response feed yet; responses may be delayed."})

        self.sessions[key] = {
            "sender": sender,
            "receiver": receiver,
            "feed": feed_tap,
            "pending_orders": {},
            "config": config,
            "loop": loop,
            # NEW (2026-09, cross-user hub takeover): explicit fields rather
            # than re-parsing them back out of `key` (f"{user_id}_{hub_name}")
            # wherever they're needed elsewhere -- hub_name itself can
            # legally contain underscores, so splitting the key string back
            # apart is fragile precisely where getting it wrong matters most
            # (identifying and disconnecting the RIGHT other session below).
            "user_id": user_id,
            "hub_name": hub_name,
            # CRITICAL: MMTP requires strictly increasing sequence numbers on
            # the wire. mmtp_session.py's _write_lock only serializes the final
            # writer.write()+drain() call inside send_data_messages_batch — the
            # sequence-number-incrementing loop ABOVE that lock is unprotected.
            # Two concurrent calls into send_orders_batch can each allocate and
            # queue a block of sequence numbers, then race for _write_lock —
            # whichever wins writes its frames first, regardless of which one
            # holds the lower (earlier-allocated) sequence numbers. This lock
            # wraps the ENTIRE allocate+queue+write+drain operation as one
            # atomic unit per session, which is the only way to actually
            # guarantee wire order matches allocation order.
            "send_lock": asyncio.Lock(),
            "sub_keys": self._pending_claims.pop(key, []),
            # per-hub profile / awareness (see rate_limit.py, config_awareness.py)
            "limiter": _rl.SendLimiter(f"{config.server_ip}:{config.sender_port}:{config.sender_username}", lambda: auth.redis_client),
            "applied": _ca.snapshot(config),
            "config_version": _ca.version(_ca.snapshot(config)),
            "stale": [],
            "events": _EventLog(),
            "limits_ts": 0.0,
        }
        await self._configure_limiter(self.sessions[key], config)
        for _r in (sender, receiver):           # registered: from now on a disconnect really closes the hubd session
            if getattr(_r, "keep_remote", False):
                _r.keep_remote = False

        if not has_sender and not attach:
            # No sender whose START-ACK would mark the session active: a receiver-only session is ready once its receiver has started.
            await _main.session_manager.initialize_counter(user_id, hub_name, 1)
        asyncio.create_task(self._monitor_session(user_id, hub_name))
        if feed_tap is not None:
            self.sessions[key]["feed_task"] = asyncio.create_task(self._feed_flusher(key, user_id, feed_tap))
        asyncio.create_task(self._log_connect_burst(user_id, hub_name, burst_counter))
        # PERF FIX (2026-09, multi-user connect-time stall): warm every
        # Kafka topic this (user, hub) pair might publish to, in the
        # background, right now -- BEFORE real traffic (the hub's own
        # backlog replay, or the user's first send) has a chance to
        # discover several of them as "cold" all at once. See
        # KafkaManager.warm_topics()'s own docstring for the full
        # reasoning and what this fixes.
        asyncio.create_task(_main.kafka_manager.warm_topics(user_id, hub_name))

        audit_log.write_audit_background(
            user_id, None, "session_connect",
            detail=(f"hub '{hub_name}' ({config.server_ip}) taken over by {self._INSTANCE} after its backend stopped; the hub connection was kept"
                    if attach else f"connected to hub '{hub_name}' ({config.server_ip})"),
            severity="warning" if attach else "info"
        )

        logger.info(f"✅ MMTP session created: {key}")

        await _main.websocket_manager.send_to_user(user_id, {
            "type": "hub_connected",
            "hub_name": hub_name,
            "status": "connected"
        })

        return True

    # ------------------------------------------------------------------
    # Per-hub profile: rate limiting, explained refusals, config awareness, diagnostics, fault injection
    # ------------------------------------------------------------------

    @staticmethod
    def _refusal_detail(sender, receiver) -> str:
        """': <explained reason>' for the hub's refusal, if the role objects know one (else '')."""
        for r in (sender, receiver):
            if r is None:
                continue
            msg = getattr(r, "connect_error", None) or getattr(r, "start_error", None)
            if msg:
                return f": {msg}"
        return ""

    async def _faults_allowed(self, config) -> bool:
        """Fault injection needs BOTH the global switch (admin, Configuration) and the hub's own opt-in."""
        if not bool(getattr(config, "allow_fault_injection", False)):
            return False
        return (await app_config_module.get_config("FAULT_INJECTION_ENABLED")).strip().lower() == "true"

    async def _configure_limiter(self, sess: dict, config=None) -> None:
        """Effective limits = the lowest non-zero of: the hub config (its own rate fields / profile), the Configuration > Rate
        limit rules (per hub, per user) and the admin ceilings. 0 = none. Receive limits come from the rules only.
        Called at connect, on a config change and (throttled) before sends, so a change applies without a reconnect."""
        applied = sess["applied"]
        async def _cap(key: str) -> int:
            try:
                return max(0, int(await app_config_module.get_config(key) or 0))     # a damaged stored value means "no ceiling", never "no rules"
            except Exception:
                return 0
        user_cap, hub_cap = await _cap("USER_RATE_LIMIT_MAX"), await _cap("HUB_RATE_LIMIT_MAX")
        try:
            rules = _rl.parse_rules(await app_config_module.get_config("RATE_LIMITS"))
        except Exception:
            rules = {}
        ur, hr, rburst, rmode = _rl.resolve(rules, sess["hub_name"], sess["user_id"], "send")
        user_rate = _rl.effective(_rl.effective(applied.get("rate_limit") or 0, user_cap), ur)
        hub_rate = _rl.effective(_rl.effective(applied.get("hub_rate_limit") or 0, hub_cap), hr)
        burst = _rl.effective(applied.get("rate_burst") or 0, rburst)      # the lower of the two: an admin rule must be able to tighten the burst too
        mode = "refuse" if "refuse" in (applied.get("rate_mode"), rmode) else "shape"
        sess["limiter"].configure(user_rate, burst, hub_rate, mode)
        rur, rhr, _, _ = _rl.resolve(rules, sess["hub_name"], sess["user_id"], "recv")
        rl = sess.get("limiter_recv")
        if rl is None:
            rl = sess["limiter_recv"] = _rl.SendLimiter(sess["limiter"].hub_key, lambda: auth.redis_client)
            rl.direction = "recv"
        rl.configure(rur, burst, rhr, "shape")          # receiving is only ever delayed, never dropped
        sess["limits_ts"] = time.monotonic()

    async def _admit(self, sess: dict, n: int) -> int:
        """How many of n orders the rate limit lets out now (a prefix). Shapes (waits) or refuses per the hub's rate_mode."""
        lim = sess["limiter"]
        if time.monotonic() - sess.get("limits_ts", 0.0) > 5.0:
            await self._configure_limiter(sess)
        if not lim.active:
            return n
        ok = await lim.admit(n)
        if ok < n:
            now = time.monotonic()
            if now - sess.get("limit_note_ts", 0.0) > 2.0:      # one notice per 2 s, not one per order
                sess["limit_note_ts"] = now
                msg = (f"Rate limit: {n - ok} of {n} orders not sent (limit {lim.user_rate or '-'} per user, "
                       f"{lim.hub_rate or '-'} per hub, mode {lim.mode})")
                sess["events"].add("warn", "rate_limited", msg)
                try:
                    await _main.websocket_manager.send_to_user(sess["user_id"], {
                        "type": "rate_limited", "hub_name": sess["hub_name"], "refused": n - ok, "requested": n,
                        "message": msg})
                except Exception:
                    logger.debug("rate_limited notice not delivered", exc_info=True)
        return ok

    async def _raw_layouts(self):
        import admin_data as _ad
        try:
            return _ad.merge_layouts(await app_config_module.get_config("MMTP_ADMIN_LAYOUTS"))
        except Exception:
            return None

    async def apply_config_change(self, user_id: int, hub_name: str, config) -> Optional[dict]:
        """A hub config was saved. Apply what a live session can take at once (rate limits, fault opt-in) and report
        what needs a reconnect. Returns None when there is no live session, else {'live': [...], 'reconnect': [...]}."""
        sess = self.sessions.get(f"{user_id}_{hub_name}")
        if not sess:
            return None
        new = _ca.snapshot(config)
        d = _ca.diff(sess["applied"], new)
        for f in _ca.LIVE_FIELDS:
            sess["applied"][f] = new[f]
        await self._configure_limiter(sess)
        faults_ok = await self._faults_allowed(config)
        for role in ("sender", "receiver"):
            r = sess.get(role)
            if r is not None and hasattr(r, "session") and hasattr(r.session, "faults"):
                r.session.faults.allowed = faults_ok
        sess["stale"] = d["reconnect"]
        if d["live"]:
            sess["events"].add("info", "config_live", "hub config changed, applied now: " + ", ".join(d["live"]))
        if d["reconnect"]:
            msg = "Hub config changed (" + ", ".join(d["reconnect"]) + "): reconnect to use the new settings."
            sess["events"].add("warn", "config_stale", msg)
            await _main.websocket_manager.send_to_user(user_id, {
                "type": "hub_config_stale", "hub_name": hub_name, "changed": d["reconnect"], "message": msg})
        return d

    def stale_fields(self, user_id: int, config) -> Optional[list]:
        """None = no live session for this hub; else the reconnect-needed fields where the saved config differs from the
        one the live session runs on (empty list = up to date). Lets the hub list show a 'reconnect needed' badge."""
        sess = self.sessions.get(f"{user_id}_{config.hub_name}")
        if not sess:
            return None
        return _ca.diff(sess["applied"], _ca.snapshot(config))["reconnect"]

    def session_info(self, user_id: int, hub_name: str) -> Optional[dict]:
        sess = self.sessions.get(f"{user_id}_{hub_name}")
        if not sess:
            return None
        a = sess["applied"]
        return {"hub_name": hub_name, "config_version": sess["config_version"], "stale": list(sess["stale"]),
                "profile": a.get("profile") or "custom", "window": getattr(sess["sender"], "_window", None) or a.get("window_size"),
                "rate": sess["limiter"].snapshot(),
                "faults_allowed": bool(getattr(getattr(getattr(sess["sender"], "session", None), "faults", None), "allowed", False)
                                       or getattr(sess["sender"], "allow_faults", False))}

    async def session_events(self, user_id: int, hub_name: str, after: dict) -> Optional[dict]:
        """Merged event history of a session: manager notes + sender + receiver. `after` is a cursor dict
        {'manager': n, 'sender': n, 'receiver': n}; the reply carries the new cursor (so polling never repeats)."""
        sess = self.sessions.get(f"{user_id}_{hub_name}")
        if not sess:
            return None
        out, cursor = [], {}
        evs, cursor["manager"] = sess["events"].since(int(after.get("manager", 0)), 200)
        out += [dict(e, source="manager") for e in evs]
        for role in ("sender", "receiver"):
            r = sess.get(role)
            if r is None or not hasattr(r, "session"):
                continue
            n = int(after.get(role, 0))
            try:
                if hasattr(r, "sid"):                       # hubd owns this session
                    res = await r.events(n, 200)
                    evs, head = res.get("events", []), res.get("head", n)
                    evs = [dict(e, time=_iso_to_ts(e.get("time"))) for e in evs]
                else:
                    evs, head = r.session.events.since(n, 200)
            except Exception:
                evs, head = [], n
            cursor[role] = head
            out += [dict(e, source=role) for e in evs]
        out.sort(key=lambda e: (e.get("time") or 0, e.get("id") or 0))
        return {"events": out, "cursor": cursor}

    async def arm_fault(self, user_id: int, hub_name: str, role: str, fault: str, param: int = 0) -> dict:
        """Arm a one-shot protocol fault on a live session. Raises PermissionError / ValueError / KeyError."""
        sess = self.sessions.get(f"{user_id}_{hub_name}")
        if not sess:
            raise KeyError("no live session for this hub")
        r = sess.get(role)
        if r is None or not hasattr(r, "session"):
            raise ValueError(f"this hub configuration has no {role}")
        if hasattr(r, "sid"):
            try:
                res = await r.fault(fault, param)
            except Exception as e:
                msg = str(e)
                if " 403 " in msg:
                    raise PermissionError(msg)
                raise ValueError(msg)
            armed = res.get("armed", {})
        else:
            r.session.faults.arm(fault, param, role)
            armed = r.session.faults.armed()
            r.session.events.add("fault", "fault", f"fault {fault} armed")
        sess["events"].add("fault", "fault", f"{role}: fault {fault} armed by the user")
        return {"ok": True, "armed": armed}

    async def disconnect_session(self, user_id: int, hub_name: str):
        key = f"{user_id}_{hub_name}"
        if key not in self.sessions:
            return

        sess = self.sessions[key]
        ft = sess.get("feed_task")
        if ft:
            ft.cancel()
        try:
            # SPEED (2026-10): close both sockets at the same time (each close may wait on the hub) instead of one after the other
            await asyncio.gather(*(sess[r].disconnect() for r in ("sender", "receiver") if r in sess), return_exceptions=True)
            #del self.sessions[key]
            self.sessions.pop(key, None)
            await self._release_subs(user_id, hub_name, sess.get("sub_keys") or [])
            # FIX-B: clear stale buffered responses so dead-session 00NO responses
            # are never flushed to a new WebSocket connection.
            self._response_buffer.pop(user_id, None)
            # Drop any not-yet-processed responses for this dead session.
            self._resp_queues.pop(key, None)
            await _main.websocket_manager.send_to_user(user_id, {
                "type": "hub_disconnected",
                "hub_name": hub_name
            })
            audit_log.write_audit_background(
                user_id, None, "session_disconnect",
                detail=f"disconnected from hub '{hub_name}'", severity="info"
            )
        except Exception as e:
            logger.error(f"❌ Error disconnecting session {key}: {e}", exc_info=True)
            self.sessions.pop(key, None)


    def rate_snapshot(self) -> list:
        """Live counters of every session's limiters (shown in Configuration > Rate limit)."""
        out = []
        for sess in self.sessions.values():
            for lim in (sess.get("limiter"), sess.get("limiter_recv")):
                if lim is not None:
                    out.append({"user_id": sess.get("user_id"), "hub_name": sess.get("hub_name"), **lim.snapshot()})
        return out

    async def send_order_with_counter(self, user_id: int, hub_name: str,
                                      internal_order_id: str, app_data_str: str) -> tuple:
        """Send ONE order. Acquires the session send_lock so this can never
        interleave with a concurrent send_orders_batch call on the same session."""
        key = f"{user_id}_{hub_name}"
        if key not in self.sessions:
            return False, ""

        sess = self.sessions[key]
        sender = sess["sender"]

        if not sender.ready_to_send:
            return False, ""

        if await self._admit(sess, 1) < 1:
            return False, ""
        sess["pending_orders"][internal_order_id] = {
            "sent_at": datetime.utcnow(),
            "app_data": app_data_str
        }

        async with sess["send_lock"]:
            return await sender.send_order_with_counter(internal_order_id, app_data_str)


    async def send_orders_batch(self, user_id: int, hub_name: str,
                                 order_ids: list, messages: list) -> list:
        """
        FIX-F: Send N orders with ONE drain() via send_orders_batch.

        CRITICAL: the entire allocate-sequence + queue-frames + write + drain
        operation happens while holding sess["send_lock"]. This is what
        actually guarantees wire order matches counter-allocation order —
        mmtp_session.py's internal _write_lock alone is NOT sufficient,
        because it only protects the final write+drain, not the sequence-
        number-incrementing loop that runs before it. Without this lock, two
        concurrent calls to this method for the SAME session (e.g. two
        browser tabs, or a retry racing a fresh request) could each queue a
        block of sequence numbers and then race for _write_lock — whichever
        wins writes first, regardless of which one has the lower sequence
        numbers. (item 4, 2026-08: this is also why the old global
        _batch_send_semaphore was safe to remove entirely — it added no
        protection beyond what send_lock already provides here, just
        needless cross-session serialization.)
        """
        key = f"{user_id}_{hub_name}"
        if key not in self.sessions:
            return [(False, "")] * len(order_ids)
        sess = self.sessions[key]
        sender = sess["sender"]
        if not sender.ready_to_send:
            return [(False, "")] * len(order_ids)
        allowed = await self._admit(sess, len(order_ids))
        if allowed < len(order_ids):
            # the part the rate limit refused is reported as not sent (never registered as pending, never put on the wire)
            sent = await self.send_orders_batch_admitted(sess, order_ids[:allowed], messages[:allowed]) if allowed else []
            return list(sent) + [(False, "")] * (len(order_ids) - allowed)
        for oid in order_ids:
            sess["pending_orders"][oid] = {"sent_at": datetime.utcnow(), "app_data": ""}
        pairs = list(zip(order_ids, messages))
        async with sess["send_lock"]:
            return await sender.send_orders_batch(pairs)

    async def send_orders_batch_admitted(self, sess: dict, order_ids: list, messages: list) -> list:
        """The send half of send_orders_batch for a batch the rate limiter already admitted."""
        for oid in order_ids:
            sess["pending_orders"][oid] = {"sent_at": datetime.utcnow(), "app_data": ""}
        async with sess["send_lock"]:
            return await sess["sender"].send_orders_batch(list(zip(order_ids, messages)))


    async def _feed_flusher(self, key: str, user_id: int, tap):
        """One small WebSocket frame per second for a receiver-only session (see feed_tap.py)."""
        try:
            while key in self.sessions:
                await asyncio.sleep(1.0)
                try:
                    await _main.websocket_manager.send_to_user(user_id, tap.tick())
                except Exception:
                    logger.debug("feed tick not delivered", exc_info=True)
        except asyncio.CancelledError:
            return

    async def send_raw(self, user_id: int, hub_name: str, items: list) -> list:
        """Send messages as given (any SLE / RLC type, caller-chosen admin data): items = [(admin_spec | None, text, on_member)].
        Returns [(ok, error)]. Holds the same per-session send lock as the order paths so wire order stays the allocation order."""
        key = f"{user_id}_{hub_name}"
        sess = self.sessions.get(key)
        if not sess:
            return [(False, "no live session for this hub")] * len(items)
        sender = sess["sender"]
        if not sender:
            return [(False, "this hub configuration has no sender (receiver-only)")] * len(items)
        if not sender.ready_to_send:
            return [(False, "sender not ready")] * len(items)
        allowed = await self._admit(sess, len(items))
        if allowed < len(items):
            head = []
            if allowed:
                async with sess["send_lock"]:
                    head = await sender.send_raw_batch(items[:allowed], await self._raw_layouts())
            return list(head) + [(False, "rate limit exceeded: not sent")] * (len(items) - allowed)
        layouts = await self._raw_layouts()
        async with sess["send_lock"]:
            return await sender.send_raw_batch(items, layouts)

    async def _monitor_session(self, user_id: int, hub_name: str):
        # PATCH-3: poll every 2 s (was 10 s) — detect hub drops within 2-4 s
        key = f"{user_id}_{hub_name}"
        while key in self.sessions:
            await asyncio.sleep(2)
            if key not in self.sessions:
                break

            sess = self.sessions[key]
            if sess.get("sub_keys") and int(time.time()) % 30 < 2:
                await self._refresh_subs(user_id, hub_name, sess["sub_keys"])
            sender = sess["sender"] or sess["receiver"]      # the sender watches the link; a receiver-only session watches its receiver

            if not sender or not sender.session.is_physically_connected:
                logger.warning(f"⚠️ Session {key} disconnected")
                try:
                    await _main.session_manager.end_session(user_id, hub_name, reason="hub_disconnected")
                    await _main.websocket_manager.send_to_user(user_id, {
                        "type": "session_ended",
                        "hub_name": hub_name,
                        "reason": "hub_disconnected",
                        "message": "Hub connection lost."
                    })
                except Exception as e:
                    logger.error(f"Failed to end session: {e}")

                await self.disconnect_session(user_id, hub_name)
                break

    async def _log_connect_burst(self, user_id: int, hub_name: str, burst_counter: dict):
        """
        One-shot visibility into the message volume in the first ~15
        seconds after connect. If the hub is replaying a large backlog of
        unacknowledged responses since our last synced sequence number,
        THIS is almost certainly the source of "connect takes a while +
        docker logs show a huge number of messages" -- real protocol
        traffic being received/processed, not artificial delay in our
        code. Makes that visible with a number, and pushes progress to
        the frontend so a slow connect doesn't look like a hang.
        """
        key = f"{user_id}_{hub_name}"
        window_s = 5
        for i in range(3):
            await asyncio.sleep(window_s)
            if key not in self.sessions:
                return
            count = burst_counter["count"]
            burst_counter["count"] = 0
            if count == 0:
                return
            rate = count / window_s
            logger.info(
                f"📊 {key}: received {count} responses in the last {window_s}s "
                f"(~{rate:.0f}/s) — likely hub backlog replay since last synced sequence"
            )
            try:
                await _main.websocket_manager.send_to_user(user_id, {
                    "type": "hub_backlog_progress",
                    "hub_name": hub_name,
                    "messages_last_window": count,
                    "rate_per_second": round(rate, 1),
                })
            except Exception:
                logger.debug("suppressed error in %s", __name__, exc_info=True)
            if i == 2 and count > 0:
                audit_log.write_audit_background(
                    user_id, None, "hub_backlog_drain",
                    detail=f"hub={hub_name} still draining after 15s (~{rate:.0f} msg/s)",
                    severity="info",
                )

    def _buffer_response(self, user_id: int, hub_name: str, order_id: str,
                          response_data: str, message_type: str):
        buf = self._response_buffer.setdefault(user_id, [])
        if len(buf) < self._max_buffer:
            buf.append({
                "type": "order_response",
                "msg_id": order_id,
                "response": response_data,
                "message_type": message_type,
                "hub_name": hub_name,
                "timestamp": datetime.utcnow().isoformat()
            })

    async def flush_buffered_responses(self, user_id: int):
        buf = self._response_buffer.pop(user_id, [])
        if not buf:
            return
        logger.info(f"📤 Flushing {len(buf)} buffered responses to user {user_id}")
        for msg in buf:
            await _main.websocket_manager.send_to_user(user_id, msg)

    def _enqueue_response(self, user_id: int, hub_name: str, msg_id: str,
                          response_data: str, message_type: str):
        key = f"{user_id}_{hub_name}"
        q = self._resp_queues.get(key)
        if q is None:
            q = self._resp_queues[key] = collections.deque()
        q.append((msg_id, response_data, message_type))
        w = self._resp_workers.get(key)
        if w is None or w.done():
            self._resp_workers[key] = asyncio.create_task(self._response_worker(user_id, hub_name, key))

    async def _response_worker(self, user_id: int, hub_name: str, key: str):
        """Sole consumer of one session's response queue. Runs until the
        queue is empty, then exits (re-spawned by the next enqueue; there
        is no await between the final emptiness check and return, so an
        enqueue can never be stranded)."""
        while True:
            q = self._resp_queues.get(key)  # re-fetched: a reconnect may have replaced it
            if not q:
                break
            n = min(len(q), self._RESP_BATCH_MAX)
            batch = [q.popleft() for _ in range(n)]
            sess = self.sessions.get(key)
            if sess:
                try:
                    if time.monotonic() - sess.get("limits_ts", 0.0) > 5.0:
                        await self._configure_limiter(sess)
                    lim = sess["limiter_recv"]
                    if lim.active:                      # receive limits only delay delivery; a response is never dropped
                        await lim.admit(len(batch), max_wait=None, alive=lambda: key in self.sessions)
                except Exception:
                    logger.debug("receive rate limit failed open", exc_info=True)
            try:
                await self._handle_response_batch(user_id, hub_name, batch)
            except Exception as e:
                # Never let one bad batch kill the worker for the session.
                logger.error(f"response batch failed for {key} ({len(batch)} msgs): {e}", exc_info=True)
            await asyncio.sleep(0)  # let other sessions' workers run

    async def _handle_response_batch(self, user_id: int, hub_name: str, batch: list):
        key = f"{user_id}_{hub_name}"
        if key not in self.sessions:
            return
        # Gate + Redis update for the whole batch. Responses whose order is
        # not in Redis (hub backlog / other session) and redeliveries of an
        # already-recorded terminal response come back filtered out, so
        # they're never broadcast.
        _t0 = time.perf_counter()
        results = await _main.session_manager.process_responses_batch(user_id, hub_name, batch)
        _dt = time.perf_counter() - _t0
        RESP_BATCH_SECONDS.observe(_dt)
        RESP_BATCH_ITEMS.inc(len(batch))
        if not results:
            return
        self._broadcast_results(user_id, hub_name, results)

    def _broadcast_results(self, user_id: int, hub_name: str, results: list):
        """Fan-out of responses that are already applied to Redis: WebSocket (or buffer) + Kafka archive.
        Shared by the normal path and by hubd's pre-processed (respd-pushed) responses."""
        ts = datetime.utcnow().isoformat()
        if _main.market_feeds is not None:
            _main.market_feeds.poke(user_id)        # our own fills/acks likely moved the book: refresh the watched view soon
        ws_sent = _main.websocket_manager.send_many_to_user(user_id, [
            {"type": "order_response", "msg_id": nid, "response": data,
             "message_type": mt, "hub_name": hub_name, "timestamp": ts}
            for nid, data, mt in results
        ])
        if ws_sent:
            self._response_log_counter = getattr(self, "_response_log_counter", 0) + len(results)
            if self._response_log_counter // 5000 != (self._response_log_counter - len(results)) // 5000:
                logger.info(f"\U0001F4E4 {self._response_log_counter} responses delivered so far (user {user_id}, {hub_name})")
        else:
            # No live WebSocket (page refresh gap) -- keep for ready_for_flush.
            for nid, data, mt in results:
                self._buffer_response(user_id, hub_name, nid, data, mt)

        for nid, data, mt in results:
            _main.kafka_manager.publish_nowait(user_id, hub_name, mt, {
                "internal_order_id": nid,
                "response": data,
                "message_type": mt
            })

mmtp_manager = MMTPManager()
# PERFORMANCE FIX (2026-08, item 4): this used to be a single GLOBAL
# asyncio.Semaphore(1), serializing EVERY batch-send request across the
# ENTIRE application -- meaning two different users sending to two
# completely different hubs at the same time still had to wait on each
# other, even though nothing about their sessions overlaps. The stated
# intent ("honest per-session queueing, no wasted concurrent Redis/CPU
# racing for the same lock") is already fully provided by
# MMTPManager.send_orders_batch's own `async with sess["send_lock"]`,
# which is per-SESSION (keyed by user_id+hub_name) and covers the entire
# allocate-sequence + queue-frames + write + drain operation per that
# function's own docstring -- there is no window of work left outside it
# for an extra semaphore to usefully protect. Removed entirely; different
# sessions now run their batch sends fully in parallel, and same-session
# requests still queue safely and in FIFO order on send_lock exactly as
# before.


