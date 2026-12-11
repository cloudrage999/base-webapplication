"""
hubd_client.py -- drop-in replacements for DynamicMMTPSender / DynamicMMTPReceiver that let the Go daemon
`hubd` own the hub sockets (see tools/hubd/main.go).

Enabled by HUBD_URL (e.g. http://hubd:9300); HUBD_TOKEN / HUBD_TOKEN_FILE is the bearer token. Without
HUBD_URL nothing here is used and the in-process Python sessions behave exactly as before.

The two classes expose the SAME surface main.py's MMTPManager already uses (ready_to_send,
send_orders_batch, send_order_with_counter, connect/disconnect, wait_until_started, get_stats and a
`.session` object with the few attributes the dashboard / monitor read), so the manager needs no other change.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from types import SimpleNamespace
from typing import Callable, Optional

import httpx

from mmtp_service.dynamic_sender import _resolve_target_app_data_size

logger = logging.getLogger(__name__)

# Responses without a per-order reference (see DynamicMMTPReceiver)
BROADCAST_MESSAGE_TYPES = {"0100", "0101", "0102", "0106", "0175", "0181"}

_client: Optional[httpx.AsyncClient] = None


def hubd_url() -> str:
    u = os.environ.get("HUBD_URL", "").strip()
    return "" if u.lower() in ("off", "0", "no", "none", "false") else u.rstrip("/")


def enabled() -> bool:
    return bool(hubd_url())


_health = {"ok": None, "at": 0.0}


async def available() -> bool:
    """hubd configured AND answering. New sessions use hubd only then; otherwise they open in-process (the Python sessions),
    so HUBD_URL can be on by default: a deployment whose hubd is down or not built still works, just slower. The answer is
    cached (10 s when up, 3 s when down) so this costs nothing on the connect path."""
    if not enabled():
        return False
    now = time.monotonic()
    if _health["ok"] is not None and now - _health["at"] < (10.0 if _health["ok"] else 3.0):
        return bool(_health["ok"])
    try:
        r = await _http().get("/healthz", timeout=2.0)
        ok = r.status_code == 200
    except Exception:
        ok = False
    if ok != _health["ok"]:
        (logger.info if ok else logger.warning)("hubd at %s is %s: new hub sessions use %s", hubd_url(), "up" if ok else "unreachable",
                                                "hubd" if ok else "the in-process Python sessions")
    _health.update(ok=ok, at=now)
    return ok


def _token() -> str:
    path = os.environ.get("HUBD_TOKEN_FILE")
    if path:
        with open(path) as f:
            return f.read().strip()
    return os.environ.get("HUBD_TOKEN", "")


def _http() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        headers = {"Authorization": f"Bearer {_token()}"} if _token() else {}
        _client = httpx.AsyncClient(
            base_url=hubd_url(), headers=headers,
            timeout=httpx.Timeout(connect=5.0, read=75.0, write=30.0, pool=10.0),
            limits=httpx.Limits(max_connections=64, max_keepalive_connections=16),
        )
    return _client


# ---- taking over a live session (backend failover / restart) -----------------------------------------------------
# hubd keeps the hub sockets when a backend dies, so the backend that takes the user over ATTACHES to them instead of
# opening new ones: no new START handshake, sequence numbers continue, and the receiver resumes reading responses at
# the cursor the previous backend last checkpointed in Redis (so nothing between its last read and the takeover is
# skipped; at worst a response the dead backend had read but not yet processed is handled again, which is harmless).
CURSOR_TTL_S = 86400
_checkpoint = None            # a redis.asyncio client, set by the manager (set_checkpoint_store)


async def _save_cursor(sid: str, cursor: int) -> None:
    if _checkpoint is None:
        return
    try:
        await _checkpoint.set(cursor_key(sid), cursor, ex=CURSOR_TTL_S)
    except Exception:          # Redis blip: the next batch saves it again; a takeover just resumes slightly earlier
        logger.debug("hubd cursor checkpoint failed for %s", sid, exc_info=True)


async def _load_cursor(sid: str) -> Optional[int]:
    if _checkpoint is None:
        return None
    try:
        raw = await _checkpoint.get(cursor_key(sid))
        return int(raw) if raw is not None else None
    except Exception:
        return None


def set_checkpoint_store(redis_client) -> None:
    global _checkpoint
    _checkpoint = redis_client


def cursor_key(sid: str) -> str:
    return f"hubd:cursor:{sid}"


class HubdNotAttachable(Exception):
    """There is no live hubd session with this id that matches the hub configuration: open a new one instead."""


class HubdError(Exception):
    pass


async def _req(method: str, path: str, **kw) -> dict:
    r = await _http().request(method, path, **kw)
    try:
        data = r.json()
    except Exception:
        data = {"error": r.text[:200]}
    if r.status_code == 404 and "page not found" in str(data.get("error", "")):
        # Go's default mux 404: the route does not exist, i.e. the hubd image is older than this backend.
        raise HubdError(f"hubd {method} {path}: route not found - the hubd container is running an OLDER image than the backend. "
                        "Rebuild and recreate it:  cd docker && docker compose build hubd && docker compose up -d hubd")
    if r.status_code >= 400:
        raise HubdError(f"hubd {method} {path}: {r.status_code} {data.get('error', data)}")
    return data


class _SessionView:
    """The attributes of MMTPSession that main.py reads, refreshed from hubd's stats."""

    def __init__(self, window: int):
        self.window = window
        # attributes the pipeline snapshot / Prometheus collector / dashboard read on an MMTPSession
        self.session_config = SimpleNamespace(window_size=window)
        self.reader = None
        self.writer = None
        self._input_buffer = b""
        self.sync_req_received = 0
        self.sync_reply_max_ms = 0.0
        self.sync_rtt_sum_ms = 0.0
        self.sync_rtt_samples = ()
        self.rtt_percentiles = None   # (p50, p99) from hubd; the collector prefers it over raw samples
        self.is_physically_connected = False
        self.is_logically_connected = False
        self.start_request_ok = False
        self.last_sequence_number = 0
        self.last_synced_seq_nb = 0
        self.sync_rtt_count = 0
        self.sync_rtt_last_ms = 0.0
        self.sync_rtt_max_ms = 0.0
        self.last_read_ns = 0
        self.last_wire_ns = 0

    @property
    def allowed_next_batch_size(self) -> int:
        return max(0, self.last_synced_seq_nb + self.window - self.last_sequence_number)

    def apply(self, view: dict) -> None:
        st = view.get("stats", {})
        self.is_physically_connected = bool(st.get("physical"))
        self.is_logically_connected = bool(st.get("logical"))
        self.start_request_ok = bool(st.get("ready"))
        self.last_sequence_number = int(st.get("last_seq", 0))
        self.last_synced_seq_nb = int(st.get("last_synced", 0))
        self.sync_rtt_last_ms = float(st.get("sync_rtt_last_ms", 0))
        self.sync_rtt_max_ms = float(st.get("sync_rtt_max_ms", 0))
        self.sync_rtt_count = int(st.get("sync_ack_received", 0))
        self.sync_rtt_sum_ms = float(st.get("sync_rtt_avg_ms", 0)) * self.sync_rtt_count
        self.sync_req_received = int(st.get("sync_req_received", 0))
        self.rtt_percentiles = (float(st.get("sync_rtt_p50_ms", 0)), float(st.get("sync_rtt_p99_ms", 0)))

    def get_stats(self) -> dict:
        return {"is_physically_connected": self.is_physically_connected,
                "is_logically_connected": self.is_logically_connected,
                "last_sequence_number": self.last_sequence_number,
                "last_synced_seq_nb": self.last_synced_seq_nb,
                "allowed_next_batch_size": self.allowed_next_batch_size,
                "start_request_ok": self.start_request_ok}


class _Base:
    ROLE = ""

    def __init__(self, server_ip: str, server_port: int, username: str, password: str,
                 session_id: str, owner: str, window_size: int = 4000):
        self.server_ip, self.server_port = server_ip, server_port
        self.username, self.password = username, password
        self.sid, self.owner = session_id, owner
        self.session = _SessionView(window_size)
        self._window = window_size
        self._stats_task: Optional[asyncio.Task] = None
        self._fails = 0
        self.connect_error: Optional[str] = None
        self.allow_faults = False        # set by the manager BEFORE connect (hub config opt-in AND the global switch)
        self.faults_at_open: list = []
        self.attach = False              # set by the manager: take over the live hubd session instead of opening one
        # While a takeover is in progress a failure must not close the live hubd session (the other role, or a later
        # attempt, may still need it): disconnect() then only stops the local tasks. Cleared once the session is registered.
        self.keep_remote = False

    async def _open(self, **extra) -> dict:
        spec = {"id": self.sid, "owner": self.owner, "role": self.ROLE,
                "addr": f"{self.server_ip}:{self.server_port}", "username": self.username,
                "password": self.password, "window": self._window, **extra}
        if self.allow_faults:
            spec["allow_faults"] = True
            if self.faults_at_open:
                spec["faults"] = list(self.faults_at_open)
        if self.attach:
            self.keep_remote = True      # from the first request on: whatever happens next, a takeover never closes it
            try:
                view = await _req("GET", f"/v1/sessions/{self.sid}")
            except HubdError as e:
                raise HubdNotAttachable(f"{self.sid}: {e}") from e
            st = view.get("stats") or {}
            if (view.get("role") != self.ROLE or view.get("owner") != self.owner or view.get("addr") != spec["addr"]
                    or not st.get("physical")):
                raise HubdNotAttachable(f"{self.sid}: the live session does not match (role={view.get('role')}, "
                                        f"addr={view.get('addr')}, connected={bool(st.get('physical'))})")
            self.session.apply(view)
            self._stats_task = asyncio.create_task(self._refresh_loop())
            logger.info("hubd: attached to live session %s (last_seq=%s)", self.sid, st.get("last_seq"))
            return view
        try:
            view = await _req("POST", "/v1/sessions", json=spec)
        except HubdError as e:
            if " 409 " in str(e):  # a stale session with this id (e.g. our previous run): replace it
                await _req("DELETE", f"/v1/sessions/{self.sid}")
                view = await _req("POST", "/v1/sessions", json=spec)
            else:
                raise
        self.session.apply(view)
        self._stats_task = asyncio.create_task(self._refresh_loop())
        return view

    async def _refresh_loop(self) -> None:
        # hubd owns the socket, so "is the hub still there" is learned by asking it; 3 misses = gone.
        while True:
            await asyncio.sleep(1.0)
            try:
                view = await _req("GET", f"/v1/sessions/{self.sid}")
                self._fails = 0
                self.session.apply(view)
            except HubdError as e:
                if " 404 " in str(e):
                    self.session.is_physically_connected = False
                    return
                self._fails += 1
            except Exception:
                self._fails += 1
            if self._fails >= 3:
                logger.error("hubd unreachable for %s -- treating the hub session as lost", self.sid)
                self.session.is_physically_connected = False
                return

    # ---- diagnostics (hubd keeps the event history and the fault state) ----
    async def events(self, after: int = 0, max_n: int = 0) -> dict:
        return await _req("GET", f"/v1/sessions/{self.sid}/events", params={"after": after, "max": max_n})

    async def fault(self, name: str, param: int = 0) -> dict:
        return await _req("POST", f"/v1/sessions/{self.sid}/fault", json={"fault": name, "param": param})

    async def disconnect(self) -> None:
        if self._stats_task:
            self._stats_task.cancel()
        if self.keep_remote:             # a takeover that did not complete: leave the live hubd session alone
            logger.info("hubd: detached from %s without closing it", self.sid)
        else:
            try:
                await _req("DELETE", f"/v1/sessions/{self.sid}")
            except Exception as e:
                logger.debug("hubd close %s: %s", self.sid, e)
        self.session.is_physically_connected = False
        self.session.is_logically_connected = False


class HubdSender(_Base):
    ROLE = "sender"

    def __init__(self, server_ip, server_port, username, password, window_size=4000, *, session_id, owner):
        super().__init__(server_ip, server_port, username, password, session_id, owner, window_size)
        self.lab_sink = None
        self._on_start_ack_callback: Optional[Callable] = None
        self._on_start_request_callback: Optional[Callable] = None

    def set_start_ack_callback(self, cb): self._on_start_ack_callback = cb
    def set_start_request_callback(self, cb): self._on_start_request_callback = cb

    @property
    def ready_to_send(self) -> bool:
        return self.session.is_physically_connected and self.session.start_request_ok

    async def connect(self, timeout_s: float = 15.0) -> bool:
        try:
            await self._open()
        except Exception as e:
            logger.error("Sender (hubd): connect failed: %s", e)
            self.connect_error = str(e)
            return False
        if self._on_start_ack_callback:
            try:
                self._on_start_ack_callback(self.session.last_sequence_number + 1)
            except Exception:
                logger.exception("START-ACK callback error")
        return True

    async def send_orders_batch(self, orders: list) -> list:
        """orders = [(internal_order_id, app_data_str)] -> [(ok, broker_code)] (same contract as DynamicMMTPSender)."""
        if not self.ready_to_send:
            return [(False, "")] * len(orders)
        body = [{"order_id": oid, "app_data": app, "size": _resolve_target_app_data_size(app)} for oid, app in orders]
        try:
            data = await _req("POST", f"/v1/sessions/{self.sid}/orders",
                              json={"orders": body, "timeout_ms": 60000})
        except HubdError as e:
            logger.error("Sender (hubd): batch failed: %s", e)
            return [(False, "")] * len(orders)
        res = data["results"]
        out = [(bool(r.get("ok")), r.get("broker", "") if r.get("ok") else "") for r in res]
        sink = self.lab_sink
        if sink is not None:
            ids = [o[0] for o, (ok, _) in zip(orders, out) if ok]
            if ids:
                sink(ids, time.perf_counter_ns())
        return out

    async def send_order_with_counter(self, internal_order_id: str, app_data_str: str):
        res = await self.send_orders_batch([(internal_order_id, app_data_str)])
        return res[0]

    async def send_raw_batch(self, items: list, layouts=None) -> list:
        """Same contract as DynamicMMTPSender.send_raw_batch; hubd fills the message id / time markers (one counter per session)."""
        import admin_data as _ad
        if not self.ready_to_send:
            return [(False, "sender not ready")] * len(items)
        body, idx, out = [], [], [(False, "")] * len(items)
        for i, (spec, app, member) in enumerate(items):
            try:
                adm = _ad.build(spec, 0, layouts, on_member=member, markers=True)
            except Exception as e:
                out[i] = (False, str(e)); continue
            if all(b < 128 for b in adm):
                body.append({"admin": adm.decode("ascii"), "app_data": str(app)})
            else:   # binary admin data (B1..B5, RR): exact bytes travel as hex (needs hubd with admin_hex support)
                body.append({"admin_hex": adm.hex(), "app_data": str(app)})
            idx.append(i)
        if body:
            try:
                data = await _req("POST", f"/v1/sessions/{self.sid}/raw", json={"messages": body, "timeout_ms": 60000})
            except HubdError as e:
                return [(False, str(e))] * len(items)
            for k, i in enumerate(idx):
                r = data["results"][k]
                out[i] = (bool(r.get("ok")), r.get("error", ""))
        return out

    def get_stats(self) -> dict:
        return {"ready_to_send": self.ready_to_send, "via": "hubd", **self.session.get_stats()}


class HubdReceiver(_Base):
    ROLE = "receiver"

    def __init__(self, server_ip, server_port, username, password, on_message_callback=None,
                 start_with_next=False, *, session_id, owner, push_provider=None, on_processed=None, feed_mode=False):
        super().__init__(server_ip, server_port, username, password, session_id, owner)
        self.on_message_callback = on_message_callback
        self.feed_mode = feed_mode      # receiver-only session: every message goes to the callback untouched (no order matching)
        # hubd -> respd push: push_provider() returns {"prefix","stats","ttl","start_counter"} once the
        # session's start counter is known (else None); responses hubd already gated and applied via
        # respd arrive flagged processed and go to on_processed(order_id, app, mtype) -- broadcast only.
        self.push_provider = push_provider
        self.on_processed = on_processed
        self.push_active = False
        self._push_sent = None
        self._push_task: Optional[asyncio.Task] = None
        self._push_paused = False
        self.start_with_next = start_with_next
        self.start_error: Optional[str] = None
        self.responses_received = self.responses_processed = self.responses_failed = 0
        self.responses_dropped = 0
        self._poll_task: Optional[asyncio.Task] = None
        self._cursor = 0

    async def connect(self) -> bool:
        try:
            view = await self._open(start_with_next=self.start_with_next)
        except Exception as e:
            logger.error("Receiver (hubd): connect failed: %s", e)
            self.start_error = str(e)
            return False
        if self.attach:
            head = int((view.get("ring") or {}).get("head", 0) or 0)
            saved = await _load_cursor(self.sid)
            if saved is not None and 0 <= saved <= head:
                self._cursor = saved
                logger.info("Receiver (hubd): resuming %s at cursor %d (%d response(s) waiting)", self.sid, saved, head - saved)
            else:
                self._cursor = head
                logger.warning("Receiver (hubd): no checkpoint for %s; resuming at the newest response (%d)", self.sid, head)
        self._poll_task = asyncio.create_task(self._poll_loop())
        if self.push_provider is not None and self.on_processed is not None:
            self._push_task = asyncio.create_task(self._push_cfg_loop())
        return True

    async def set_push_paused(self, paused: bool) -> None:
        """Design Scenarios records RAW responses: while a run is recording, hubd must not pre-apply them."""
        self._push_paused = paused
        if paused:
            if self.push_active or self._push_sent is not None:
                await _req("DELETE", f"/v1/sessions/{self.sid}/push")
            self._push_sent = None
        else:
            self._push_sent = None      # the config loop pushes it again

    async def _push_cfg_loop(self) -> None:
        """Tell hubd the push config as soon as the session's start counter exists, and again if it changes.
        Until then hubd hands responses over unprocessed and the backend's own path handles them."""
        while True:
            try:
                cfg = None if self._push_paused else self.push_provider()
                if cfg and cfg != self._push_sent:
                    res = await _req("POST", f"/v1/sessions/{self.sid}/push", json=cfg)
                    self._push_sent = cfg
                    self.push_active = bool(res.get("active"))
                    logger.info("Receiver (hubd): push to respd %s for %s",
                                "ACTIVE" if self.push_active else "not available (hubd has no RESPD_ADDR)", self.sid)
                    if not self.push_active:
                        return
            except asyncio.CancelledError:
                return
            except Exception as e:
                logger.warning("Receiver (hubd): push config failed (%s); backend keeps processing", e)
            await asyncio.sleep(0.2 if self._push_sent is None else 2.0)

    async def wait_until_started(self, timeout_s: float = 10.0):
        # hubd only answers the open request after the START handshake succeeded.
        if self.start_error:
            return (False, self.start_error)
        return (True, None)

    async def _poll_loop(self) -> None:
        errors = 0
        while True:
            try:
                data = await _req("GET", f"/v1/sessions/{self.sid}/responses",
                                  params={"after": self._cursor, "max": 5000, "wait": "20s"})
                errors = 0
            except asyncio.CancelledError:
                return
            except Exception as e:
                errors += 1
                if errors >= 3:
                    logger.error("Receiver (hubd): lost contact with hubd (%s)", e)
                    self.session.is_physically_connected = False
                    return
                await asyncio.sleep(0.5)
                continue
            if data.get("dropped"):
                self.responses_dropped += int(data["dropped"])
                logger.error("Receiver (hubd): %d hub responses were lost (consumer too slow for the ring)", data["dropped"])
            self._cursor = int(data.get("last", self._cursor))
            self.session.last_read_ns = time.perf_counter_ns()
            for r in data.get("responses", []):
                self._deliver(r)
            if data.get("responses"):
                await _save_cursor(self.sid, self._cursor)
            if data.get("closed"):
                self.session.is_physically_connected = False
                return

    def _deliver(self, r: dict) -> None:
        """Same rules as DynamicMMTPReceiver._on_data_received."""
        self.responses_received += 1
        app = r.get("app_data", "")
        mtype = r.get("message_type", "")
        if r.get("processed") and self.on_processed is not None:
            try:
                self.on_processed(r.get("order_id", ""), app, mtype)
                self.responses_processed += 1
            except Exception:
                logger.exception("Receiver (hubd): error broadcasting processed response")
                self.responses_failed += 1
            return
        try:
            if self.feed_mode:
                if self.on_message_callback:
                    self.on_message_callback(None, app, mtype)
                    self.responses_processed += 1
                return
            if mtype in BROADCAST_MESSAGE_TYPES:
                order_id = None
            else:
                stripped = app[:16].rstrip() if len(app) >= 16 else ""
                order_id = stripped if stripped.isdigit() else ""
                if not order_id:
                    order_id = str(r.get("msg_id", "")).strip()
                    logger.warning("Receiver (hubd): fell back to MMTP msg_id=%r (type %r)", order_id, mtype)
            if self.on_message_callback:
                self.on_message_callback(order_id, app, mtype)
                self.responses_processed += 1
            else:
                self.responses_failed += 1
        except Exception:
            logger.exception("Receiver (hubd): error processing response #%d", self.responses_received)
            self.responses_failed += 1

    async def disconnect(self) -> None:
        if self._poll_task:
            self._poll_task.cancel()
        if self._push_task:
            self._push_task.cancel()
        if not self.keep_remote and _checkpoint is not None:
            try:
                await _checkpoint.delete(cursor_key(self.sid))
            except Exception:
                logger.debug("hubd cursor cleanup failed for %s", self.sid, exc_info=True)
        await super().disconnect()

    def get_stats(self) -> dict:
        rate = (self.responses_processed / self.responses_received * 100) if self.responses_received else 0.0
        return {"responses_received": self.responses_received, "responses_processed": self.responses_processed,
                "responses_failed": self.responses_failed, "responses_dropped": self.responses_dropped,
                "success_rate": round(rate, 2), "via": "hubd", **self.session.get_stats()}
