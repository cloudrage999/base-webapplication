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

# KAFKA_PAYLOAD=slim drops the full raw order/response from every message (tools-usage review #4): the id and type stay, the
# raw frame already lives in the scenario / batch file. "full" (default) keeps what AKHQ users have always seen.
_SLIM = os.getenv("KAFKA_PAYLOAD", "full").strip().lower() == "slim"
_RAW_KEYS = ("message", "response")


# TOPIC LAYOUT (Oct 2026 review): "session" (default) = ONE topic per (user, hub), `user_<id>_hub_<hub>`; the message
# type stays in every record's "type" field and its key. "per_type" = the old one-topic-per-message-type layout
# (`..._0001`, `..._0002`, ...), which multiplied topics, partitions, segment files and retention budgets by the number
# of message types (5) for the same data. AKHQ per-user claims (`^user_<id>_hub_.*$`) match both layouts.
_LAYOUT = os.getenv("KAFKA_TOPIC_LAYOUT", "session").strip().lower()


def topic_for(user_id, hub_name: str, msg_type: str) -> str:
    base = f"user_{user_id}_hub_{hub_name}"
    return base if _LAYOUT != "per_type" else f"{base}_{msg_type}"


def _slim(data: dict) -> dict:
    if not _SLIM or not isinstance(data, dict):
        return data
    d = {k: v for k, v in data.items() if k not in _RAW_KEYS}
    return d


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

# === KAFKA MANAGER ===

# BACKEND COPY (2026-09) of the message-type list the frontend already
# defines in config.js -- used by KafkaManager.warm_topics() to know every
# topic name a (user, hub) pair might ever need. Duplicated rather than
# fetched from the frontend (there's no clean way to share a JS constant
# with Python here) -- keep these two lists in sync if message types are
# ever added or removed; a mismatch only means a topic doesn't get
# pre-warmed (falls back to publish()'s existing cold-path handling), not
# a functional break.
NSC_MESSAGE_TYPES = [
    '0001', '0002', '0003', '0105', '0147'
]


# Topics that the cap (KAFKA_MAX_TOPICS) refused to create. Redpanda would auto-create a topic on the first publish, so the
# publish paths below drop records for these instead of sending them: that is what makes the cap real.
_CAPPED_TOPICS: dict = {}            # topic -> time.monotonic() when the cap refused it
_CAPPED_MAX_REMEMBERED = 100_000
_CAPPED_RETRY_S = float(os.getenv("KAFKA_CAP_RETRY_SECONDS", "600"))   # a refused topic is re-evaluated after this long (the broker may have room again)
capped_dropped_total = 0             # records not published because their topic is over the cap (exported as marketsim_kafka_capped_dropped_total)
_CAPPED_LOGGED: set = set()


def _is_capped(topic: str) -> bool:
    """True while the topic is refused by the cap. Counts the drop and logs once per topic; the refusal expires so a later warm-up can retry."""
    global capped_dropped_total
    t0 = _CAPPED_TOPICS.get(topic)
    if t0 is None:
        return False
    if time.monotonic() - t0 > _CAPPED_RETRY_S:
        # NOT released here: with auto-create on, one publish would make the broker create the topic over the cap. The topic stays
        # refused while a background re-check asks the broker; it is released only when that check finds room (and creates it properly).
        _CAPPED_TOPICS[topic] = time.monotonic()
        _schedule_cap_recheck(topic)
    capped_dropped_total += 1
    if topic not in _CAPPED_LOGGED and len(_CAPPED_LOGGED) < 10_000:
        _CAPPED_LOGGED.add(topic)
        logger.warning("Kafka topic '%s' is over the KAFKA_MAX_TOPICS cap: its records are NOT archived to Kafka (trading is unaffected). Raise the cap or delete unused topics.", topic)
    return True


_RECHECK_CTX: dict = {}              # last (bootstrap, sasl_kwargs, retention) used by warm_topics: what a re-check needs
_RECHECKING: set = set()


def _schedule_cap_recheck(topic: str):
    ctx = _RECHECK_CTX.get("ctx")
    if ctx is None or topic in _RECHECKING:
        return
    _RECHECKING.add(topic)

    def run():
        try:
            before = _CAPPED_TOPICS.get(topic)
            _warm_kafka_topics_sync(ctx[0], [topic], ctx[1], ctx[2])   # creates it if there is room, re-marks the refusal if not
            if _CAPPED_TOPICS.get(topic) == before:                   # not re-marked: the topic exists / was created within the cap
                _CAPPED_TOPICS.pop(topic, None)
                _CAPPED_LOGGED.discard(topic)
        except Exception:
            pass                                        # broker unreachable: stay refused
        finally:
            _RECHECKING.discard(topic)
    threading.Thread(target=run, daemon=True, name="kafka-cap-recheck").start()


def _warm_kafka_topics_sync(bootstrap_servers: str, topic_names: list, sasl_kwargs: dict, _retention_ms: str = str(7 * 24 * 3600 * 1000)):
    """Synchronous helper for KafkaManager.warm_topics() -- runs on a
    worker thread via asyncio.to_thread, same pattern already established
    by _list_user_kafka_topics_sync below. Creates every topic that
    doesn't already exist; every error (including "already exists") is
    swallowed by the caller, so this can be as blunt as it needs to be."""
    from kafka.admin import KafkaAdminClient, NewTopic
    admin = KafkaAdminClient(bootstrap_servers=bootstrap_servers, request_timeout_ms=5000, **sasl_kwargs)
    try:
        # Bounded retention: without these the archive grows until the disk is full (Redpanda's default is
        # time-only, 1 week, and unlimited size). Override per deployment through the environment.
        topic_cfg = {
            "retention.ms": _retention_ms,
            "retention.bytes": os.getenv("KAFKA_TOPIC_RETENTION_BYTES", str(2 * 1024 ** 3 if _LAYOUT != "per_type" else (2 * 1024 ** 3) // len(NSC_MESSAGE_TYPES))),
            "compression.type": "producer",
            "segment.bytes": os.getenv("KAFKA_TOPIC_SEGMENT_BYTES", str(128 * 1024 ** 2)),
        }
        new_topics = [NewTopic(name=t, num_partitions=1, replication_factor=1, topic_configs=topic_cfg) for t in topic_names]
        # Topic-count cap (hotfix 21): every topic is a partition that Redpanda keeps open, and the per-session layout creates one per
        # (user, hub). A runaway number of users/hubs must not exhaust Redpanda's partition budget and break the topics that exist.
        # Over the cap NO new topic is created (the Kafka feed for that session is skipped, trading is unaffected); a WARNING is logged each time.
        try:
            cap = int(os.getenv("KAFKA_MAX_TOPICS", "2000"))
            existing = set(admin.list_topics())
            fresh = [t for t in new_topics if t.name not in existing]
            if fresh and len(existing) + len(fresh) > cap:
                logger.warning("Kafka topic cap reached (%d existing, cap %d): not creating %d new topic(s). Raise KAFKA_MAX_TOPICS or delete unused topics.",
                               len(existing), cap, len(fresh))
                if len(_CAPPED_TOPICS) < _CAPPED_MAX_REMEMBERED:
                    _now = time.monotonic()
                    _CAPPED_TOPICS.update({t.name: _now for t in fresh})
                return
        except Exception:
            logger.debug("suppressed error in %s", __name__, exc_info=True)
        try:
            admin.create_topics(new_topics, timeout_ms=5000)
        except Exception:
            # kafka-python's create_topics() raises ONE combined error for the
            # whole batch if ANY topic in it already exists -- which, after the
            # very first time any user has ever connected to any hub, is most
            # of them. Retry one-by-one so the genuinely new ones (if any)
            # still get created instead of the whole batch silently failing
            # together over a handful of already-existing topics.
            for t in new_topics:
                try:
                    admin.create_topics([t], timeout_ms=5000)
                except Exception:
                    logger.debug("suppressed error in %s", __name__, exc_info=True)
    finally:
        try:
            admin.close()
        except Exception:
            logger.debug("suppressed error in %s", __name__, exc_info=True)


class KafkaManager:
    # PERF (2026-09, per-message thread-hop removal): publish() used to do
    # `await loop.run_in_executor(None, producer.send ...)` FOR EVERY
    # SINGLE ORDER RESPONSE -- one thread-pool hop (future creation, worker
    # wakeup, call_soon_threadsafe completion back onto the event loop) per
    # message, purely to enqueue a record nobody waits on (the WebSocket
    # push has already gone out by the time this runs). At 5-9k
    # responses/sec that's thousands of thread handoffs per second added
    # to the same event loop that's also doing all the Redis/WS work.
    # Now publish() just appends to an in-memory deque (O(1), no thread,
    # no future) and ONE background _drain_loop wakes every
    # _DRAIN_INTERVAL_S, takes everything queued, and hands the whole
    # batch to a single executor call that loops producer.send() -- same
    # topic, same payload, same per-topic ordering (single FIFO drain),
    # thousands fewer thread hops. The cold-topic metadata block that
    # publish()'s old comment describes still happens off the event loop
    # (now inside the drain's executor call), and only delays Kafka
    # archiving, never a user-facing response. The deque is bounded
    # (_QUEUE_MAX): Kafka here is an archive stream, so if it ever fell
    # that far behind, dropping the OLDEST archive records (logged) beats
    # exhausting the container's memory.
    _DRAIN_INTERVAL_S = 0.02
    _QUEUE_MAX = int(os.getenv("KAFKA_PUBLISH_QUEUE_MAX", "100000"))

    def __init__(self):
        self.producer = None
        self._queue = collections.deque(maxlen=self._QUEUE_MAX)
        self._dropped = 0
        self.dropped_total = 0   # never reset: exported as marketsim_kafka_dropped_total
        # Archive publishing runs in a CHILD PROCESS (kafka_archiver.py) so
        # kafka-python's threads never compete with the event loop for the
        # GIL. _arch_* hold the child, its stdin writer thread and config.
        self._arch_proc = None
        self._arch_cfg = None
        self._arch_frames = collections.deque(maxlen=int(os.getenv("KAFKA_ARCHIVER_MAX_FRAMES", "2000")))
        self._arch_cv = threading.Condition()
        self._arch_thread = None
        self._arch_dropped_frames = 0
        self._arch_next_restart = 0.0
        self._bootstrap = ""            # set by init(); used by broker_reachable()
        self._probe = (0.0, None)       # (monotonic time, reachable?) -- cached answer of broker_reachable()
        self._probe_lock = None

    async def broker_reachable(self) -> bool:
        """True when the bootstrap broker accepts a TCP connection (answer cached 10 s).

        The producer object alone proves nothing: it is created with a fixed api_version, so it never
        contacts the broker -- the dashboard used to show Kafka "Connected" with the broker down."""
        if not self.producer or not self._bootstrap:
            return False
        ts, ok = self._probe
        if ok is not None and time.monotonic() - ts < 10:
            return ok
        if self._probe_lock is None:
            self._probe_lock = asyncio.Lock()
        async with self._probe_lock:                      # one probe at a time; the others reuse its answer
            ts, ok = self._probe
            if ok is not None and time.monotonic() - ts < 10:
                return ok
            ok = False
            for hp in self._bootstrap.split(","):
                hp = hp.strip().split("://")[-1]
                host, _, port = hp.rpartition(":")
                if not host:
                    host, port = hp, "9092"
                try:
                    _r, w = await asyncio.wait_for(asyncio.open_connection(host.strip("[]"), int(port)), 1.5)
                    w.close()
                    ok = True
                    break
                except Exception:
                    continue
            self._probe = (time.monotonic(), ok)
            return ok

    async def init(self):
        if not HAS_KAFKA:
            logger.warning("⚠️ Kafka library not installed")
            return

        try:
            bootstrap_servers = await app_config_module.get_config("KAFKA_BOOTSTRAP_SERVERS")
        except Exception as e:
            logger.warning(f"app_config unavailable during Kafka init, using fallback: {e}")
            bootstrap_servers = settings.KAFKA_BOOTSTRAP_SERVERS

        # SECURITY (item 1, 2026-08): the broker previously ran fully
        # unauthenticated (PLAINTEXT) -- literally anyone on the network,
        # not just admins, could connect directly with any Kafka client
        # and read every user's messages, completely bypassing this app's
        # own auth. The "admin-only" Kafka dashboard button in the UI was
        # only ever hiding a button, not restricting the broker itself.
        #
        # SASL/SCRAM credentials are DB-configurable (KAFKA_SASL_USERNAME/
        # PASSWORD in app_config, set from Configuration -> System
        # Configuration) rather than hardcoded. As of item 6 (2026-09),
        # the broker itself now enforces SASL (see docker-compose.yml's
        # redpanda service + its kafka-init one-shot service, which
        # creates the "marketsim-app" account declared as a superuser) --
        # set the SAME username/password here as those two env vars so
        # this producer authenticates instead of falling back to
        # unauthenticated PLAINTEXT below. Note this is currently a
        # single shared service account (not yet a distinct
        # least-privilege one), since it needs to publish on behalf of
        # every user to their own per-user topics.
        sasl_kwargs = await self._sasl_kwargs()
        self._bootstrap = str(bootstrap_servers or "")

        for attempt in range(10):
            try:
                self.producer = KafkaProducer(
                    bootstrap_servers=[bootstrap_servers],
                    value_serializer=lambda v: json.dumps(v).encode('utf-8'),
                    request_timeout_ms=10000,
                    api_version=kafka_api_version(),
                    **sasl_kwargs,
                )
                logger.info(f"✅ Kafka connected{' (SASL/SCRAM)' if sasl_kwargs else ' (unauthenticated PLAINTEXT)'}")
                if os.getenv("KAFKA_ARCHIVER_PROCESS", "1") != "0":
                    self._arch_cfg = {"bootstrap": bootstrap_servers, "sasl": sasl_kwargs,
                                      "queue_max": self._QUEUE_MAX * 5}
                    self._start_archiver()
                return
            except Exception as e:
                if attempt == 9:
                    logger.error(f"❌ Kafka connection failed after 10 attempts: {e}")
                    return
                logger.warning(f"Kafka attempt {attempt + 1} failed, retrying...")
                await asyncio.sleep(2)

    @staticmethod
    async def _sasl_kwargs() -> dict:
        """Returns kafka-python SASL kwargs if KAFKA_SASL_USERNAME/PASSWORD
        are configured, else {} (unauthenticated PLAINTEXT, unchanged
        legacy behavior). Shared by both the producer here and the
        consumer in _list_user_kafka_topics_sync."""
        try:
            username = await app_config_module.get_config("KAFKA_SASL_USERNAME")
            password = await app_config_module.get_config("KAFKA_SASL_PASSWORD")
        except Exception:
            return {}
        if not username or not password:
            return {}
        return {
            "security_protocol": "SASL_PLAINTEXT",
            "sasl_mechanism": "SCRAM-SHA-256",
            "sasl_plain_username": username,
            "sasl_plain_password": password,
        }

    async def publish(self, user_id: int, hub_name: str, msg_type: str, data: dict):
        if not self.producer:
            return
        try:
            topic = topic_for(user_id, hub_name, msg_type)
            if _is_capped(topic):
                return
            # PERF FIX (2026-07): removed per-call flush() -- flush(timeout=1)
            # forced a real synchronous round-trip to the Kafka broker for
            # EVERY single message, discarding all of kafka-python's internal
            # batching. producer.send() alone enqueues the message; the
            # producer's own background I/O thread flushes batches on its
            # normal schedule (linger_ms / batch_size). A periodic background
            # flush (see _periodic_flush_loop, started once at startup) still
            # keeps end-to-end Kafka latency low without a round-trip per
            # message.
            #
            # PERF FIX (2026-09): producer.send() itself was still being
            # called directly here, un-offloaded, inside this `async def`.
            # kafka-python's send() is normally fast (it just enqueues onto
            # the producer's own internal buffer) -- EXCEPT the very first
            # time it's asked to publish to a topic it has no cached
            # metadata for yet, when it can block SYNCHRONOUSLY for a real
            # network round trip while the client fetches that topic's
            # metadata (and, since Redpanda's default auto-create-topics
            # behavior means this is also the first time the topic exists
            # on the broker at all, that round trip includes actual topic
            # creation). Every new hub SESSION uses a brand-new topic name
            # (user_id+hub_name+msg_type), so this cold-metadata cost was
            # being paid on literally the first message of every session --
            # and because this coroutine runs on the asyncio event loop
            # (launching it via asyncio.create_task only schedules WHEN it
            # runs, not WHERE -- it still executes on that same single
            # loop), a multi-second block here froze EVERY concurrent
            # request the backend was handling for that same span, not just
            # this one send. That matches exactly: "the first message takes
            # a few seconds, everything's fine from the second message on"
            # -- the second message reuses already-cached topic metadata
            # and returns immediately. run_in_executor moves the blocking
            # part off the event loop entirely, cold topic or not.
            # (see class comment: enqueue only -- _drain_loop does the
            # actual producer.send() calls, batched, off the event loop)
            if len(self._queue) == self._queue.maxlen:
                self._dropped += 1
                self.dropped_total += 1
            self._queue.append((topic, {
                "user_id": user_id,
                "hub_name": hub_name,
                "type": msg_type,
                "data": _slim(data),
                "timestamp": datetime.utcnow().isoformat()
            }))
        except Exception as e:
            logger.error(f"Kafka publish error: {e}")

    def publish_nowait(self, user_id: int, hub_name: str, msg_type: str, data: dict):
        """Synchronous twin of publish(): publish() never actually awaits
        anything (it only appends to the in-memory deque), so the hot
        response path calls this directly instead of paying for an
        asyncio Task per response just to run that append."""
        if not self.producer:
            return
        try:
            if len(self._queue) == self._queue.maxlen:
                self._dropped += 1
                self.dropped_total += 1
            _t = topic_for(user_id, hub_name, msg_type)
            if _is_capped(_t):
                return
            self._queue.append((_t, {
                "user_id": user_id,
                "hub_name": hub_name,
                "type": msg_type,
                "data": _slim(data),
                "timestamp": datetime.utcnow().isoformat()
            }))
        except Exception as e:
            logger.error(f"Kafka publish error: {e}")

    # ------------------------------------------------------------------
    # Child-process archiver (see kafka_archiver.py for the why)
    # ------------------------------------------------------------------
    def _start_archiver(self):
        import subprocess, struct
        try:
            here = os.path.dirname(os.path.abspath(__file__))
            proc = subprocess.Popen(
                [sys.executable, os.path.join(here, "kafka_archiver.py")],
                stdin=subprocess.PIPE, cwd=here, bufsize=0,
            )
            first = json.dumps(self._arch_cfg).encode()
            proc.stdin.write(struct.pack(">I", len(first)) + first)
            self._arch_proc = proc
            self._arch_thread = threading.Thread(
                target=self._archiver_writer, args=(proc,), name="kafka-archiver-writer", daemon=True)
            self._arch_thread.start()
            logger.info(f"Kafka archiver process started (pid {proc.pid})")
        except Exception as e:
            self._arch_proc = None
            logger.error(f"Kafka archiver process could not start, using in-process publisher: {e}")

    def _archiver_writer(self, proc):
        """Thread: pops serialized frames and writes them to the child's
        stdin. May block when the child is slow -- that only ever blocks THIS
        thread, never the event loop; frames queue (bounded) meanwhile."""
        import struct
        while proc.poll() is None:
            with self._arch_cv:
                while not self._arch_frames and proc.poll() is None:
                    self._arch_cv.wait(0.5)
                if not self._arch_frames:
                    continue
                blob = self._arch_frames.popleft()
            try:
                proc.stdin.write(struct.pack(">I", len(blob)) + blob)
            except Exception:
                break

    def _archiver_alive(self) -> bool:
        p = self._arch_proc
        return p is not None and p.poll() is None

    def _submit_to_archiver(self, batch) -> None:
        # One orjson call for the whole 20 ms batch (~1 us/record).
        blob = orjson.dumps([[t, p] for t, p in batch], default=str)
        with self._arch_cv:
            if len(self._arch_frames) == self._arch_frames.maxlen:
                self._arch_dropped_frames += 1
            self._arch_frames.append(blob)
            self._arch_cv.notify()

    def _send_batch_blocking(self, batch):
        """Runs in an executor thread. Same producer.send() per record as
        before -- just many per thread hop instead of one."""
        for topic, payload in batch:
            self.producer.send(topic, payload)

    async def _drain_loop(self):
        loop = asyncio.get_event_loop()
        while True:
            await asyncio.sleep(self._DRAIN_INTERVAL_S)
            if self._arch_cfg is not None and not self._archiver_alive():
                # Child crashed / never started: restart with a 5 s backoff.
                # Records stay queued (bounded) in the meantime.
                now = time.monotonic()
                if now >= self._arch_next_restart:
                    self._arch_next_restart = now + 5.0
                    logger.warning("Kafka archiver process is not running -- (re)starting it")
                    self._start_archiver()
            if not self._queue or not self.producer:
                continue
            if self._arch_cfg is not None and not self._archiver_alive():
                continue  # wait for the restart; do NOT fall back to GIL-heavy in-process sends
            batch = []
            try:
                while self._queue:
                    batch.append(self._queue.popleft())
            except IndexError:
                pass
            if self._dropped:
                logger.warning(f"Kafka publish queue overflowed: dropped {self._dropped} oldest archive record(s)")
                self._dropped = 0
            if self._arch_cfg is not None:
                try:
                    self._submit_to_archiver(batch)
                except Exception as e:
                    logger.error(f"Kafka archiver submit error ({len(batch)} records): {e}")
                continue
            try:
                await loop.run_in_executor(None, self._send_batch_blocking, batch)
            except Exception as e:
                logger.error(f"Kafka batch publish error ({len(batch)} records): {e}")

    async def _periodic_flush_loop(self):
        """Flush the producer's internal buffer on a fixed schedule instead
        of once per message -- keeps downstream Kafka consumers reasonably
        current without turning every publish() into a blocking round-trip."""
        loop = asyncio.get_event_loop()
        while True:
            await asyncio.sleep(1.0)
            if self.producer:
                try:
                    await loop.run_in_executor(None, lambda: self.producer.flush(timeout=2))
                except Exception as e:
                    logger.error(f"Kafka periodic flush error: {e}")

    async def warm_topics(self, user_id: int, hub_name: str):
        """
        PERF FIX (2026-09, multi-user connect-time stall): publish()'s own
        comment above already correctly diagnosed that the FIRST publish
        to a brand-new topic pays a real cost under the hood (a cold
        metadata fetch, plus Redpanda auto-creating the topic for the
        first time) and moved that cost off the event loop via
        run_in_executor -- but that only stops it from FREEZING the loop,
        it doesn't make the cost disappear, and does nothing to stop
        several of these cold-topic hits landing at once.

        Every NEW (user, hub) pair's very first burst of live traffic --
        a hub's own backlog replay right after connect, or a user's first
        bulk send -- can trigger SEVERAL different message types' topics
        going cold simultaneously, each one dispatched to its own
        executor thread, each one driving kafka-python's own
        metadata-refresh machinery (which is considerably heavier, and
        more coarsely locked, than a modern async Kafka client)
        concurrently against the ONE shared producer instance. Under real
        multi-user testing this showed up as exactly the reported
        symptom: a visible, multi-second stall for EVERY connected user
        (not just the one connecting), plus a genuine, measurable
        Redpanda CPU spike, specifically the moment a genuinely new
        (user, hub) pair started exchanging its first messages -- i.e.
        precisely "second user connects to a hub they/anyone hasn't used
        before, and everything slows down."

        Fired once as a background task right after a session connects
        (see create_session), BEFORE real order traffic has had any
        chance to start flowing for this (user, hub) pair -- so by the
        time messages actually arrive, metadata for every topic they
        might need is already cached client-side and every topic already
        exists. Uses the admin API directly (create_topics) rather than
        publishing a throwaway message, so no fake data ever lands in a
        real topic a user might look at. Every error (including "already
        exists" -- the overwhelmingly common case after the very first
        time any given user connects to any given hub) is swallowed: this
        is a pure optimization, never something a connect should fail or
        even slow down over -- it's dispatched and forgotten.
        """
        if not HAS_KAFKA or not self.producer:
            return
        try:
            bootstrap_servers = await app_config_module.get_config("KAFKA_BOOTSTRAP_SERVERS")
        except Exception:
            bootstrap_servers = settings.KAFKA_BOOTSTRAP_SERVERS
        sasl_kwargs = await self._sasl_kwargs()
        topic_names = sorted({topic_for(user_id, hub_name, mt) for mt in NSC_MESSAGE_TYPES})
        try:
            try:
                retention = str(int(float(await app_config_module.get_config("KAFKA_TOPIC_RETENTION_MS"))))
            except Exception:
                retention = str(7 * 24 * 3600 * 1000)
            _RECHECK_CTX["ctx"] = (bootstrap_servers, sasl_kwargs, retention)
            await asyncio.to_thread(_warm_kafka_topics_sync, bootstrap_servers, topic_names, sasl_kwargs, retention)
        except Exception as e:
            logger.debug(f"Kafka topic warm-up for user={user_id} hub={hub_name} skipped: {e}")

kafka_manager = KafkaManager()


