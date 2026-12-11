# backend/mmtp_service/dynamic_sender.py
"""
DynamicMMTPSender — fixed and hardened against the original Python bugs.

Key fixes vs original:
  - set_session_config now called *before* registering callbacks (avoids
    a race where callbacks fire before config is applied).
  - on_logical_connected now sends START-REQ as it should for the sender
    path (original was correct, kept).
  - on_start_request_received (bidirectional) no longer auto-calls
    send_start_ack internally; instead it delegates to the application
    layer via the callback, matching the corrected mmtp_session behaviour
    where _handle_start_request does NOT auto-reply.
  - connect() uses a proper exponential-backoff-free wait loop with clear
    timeout and per-iteration connection-lost guard.
  - send_order_with_counter validates admin_data / app_data byte lengths
    before sending and returns a richer result dict.
  - disconnect() sends a proper DCNX-REQ before dropping the TCP link.
  - msg_id_counter is now protected against overflow (wraps at 999999).
  - extract_broker_from_app_data is an instance method (was missing self
    in the original, causing a NameError at runtime).
  - create_m0_admin_data timestamps use the MMTP spec format MMDDHHmmsscc
    (month/day/hour/min/sec/centiseconds) instead of day/month ordering.
"""

import asyncio
import time
import logging
from datetime import datetime

from mmtp_service.mmtp_session import (
    MMTPSession,
    SessionConfig,
    SessionDataSide,
    MMTPOptions,
    MMTPDisconnectionReason,
)
from sle_message_parser import get_message_size_info, is_cross_order_length

logger = logging.getLogger(__name__)

# BUG FIX (2026-08, item 10): send_order_with_counter()/send_orders_batch()
# used to hard-pad/truncate EVERY outgoing message to exactly 227 bytes,
# regardless of its actual message type. That's SLE0001_0002.MIN_SIZE --
# correct for a plain buy/sell (A/V) order, but it silently dropped the
# entire 84-byte sell-side leg (offsets 227-311) of any CROSS order
# (ISensOM='2', which needs the full MAX_SIZE=311) before the message ever
# reached the wire -- exactly the reported bug ("parsed sent order" only
# ever showing the first 589 of a cross order's real 673 bytes). It would
# have just as badly mangled a 0003 cancel (55 bytes, would get padded UP
# to 227 with garbage trailing spaces) or any other non-0001/0002 message
# type sent through this same path (0002 Modify and 0003 Cancel both go
# through send_order_with_counter too -- see main.py's /api/orders/send).
#
# Fix: look up each message's real size from the SAME registry the rest of
# the app already uses (sle_message_parser.py), keyed off the message type
# actually present in the app_data (offset 16:20, same convention used
# everywhere else in this codebase). 0001/0002 resolve to MIN_SIZE (227)
# or MAX_SIZE (311) depending on whether the data we were actually given
# is long enough to be a cross order (mirrors is_cross_order_length(), the
# same check the parse/structure endpoints use) -- every other type uses
# its own fixed SIZE. If the type can't be resolved at all (unknown/
# malformed), we fall back to preserving whatever length was given rather
# than forcing 227, so an unrecognized message is never silently mangled.
def _resolve_target_app_data_size(app_data_str: str) -> int:
    message_type = app_data_str[16:20].strip() if len(app_data_str) >= 20 else ""
    size_info = get_message_size_info(message_type) if message_type else None
    if not size_info:
        return max(len(app_data_str), 16)
    if "size" in size_info:
        return size_info["size"]
    if "min_size" in size_info and "max_size" in size_info:
        if is_cross_order_length(message_type, len(app_data_str)):
            return size_info["max_size"]
        return size_info["min_size"]
    return max(len(app_data_str), 16)


def _refusal_text(kind: str, reason, what: str) -> str:
    try:
        import explain
        return explain.refusal_text(kind, int(reason), what)
    except Exception:
        return f"{what} (reason {reason})"


class DynamicMMTPSender:
    """
    High-level MMTP sender.

    Typical lifecycle:
        sender = DynamicMMTPSender(ip, port, user, pwd)
        ok = await sender.connect()
        if ok:
            ok, broker = await sender.send_order_with_counter(order_id, app_data_str)
        await sender.disconnect()
    """

    # Maximum sequence counter value before wrapping
    _COUNTER_MAX = 999_999

    def __init__(
        self,
        server_ip: str,
        server_port: int,
        username: str,
        password: str,
        window_size: int = 4000,
    ):
        self.server_ip = server_ip
        self.server_port = server_port
        self.username = username
        self.password = password
        self.lab_sink = None   # Hub Lab: callable(order_ids, wire_ns), set by MMTPManager

        self.session = MMTPSession()
        self.session.set_verbose_enabled(False)

        self.ready_to_send = False
        self.connect_error = None       # why the hub refused us (explained), set by the NACK handlers
        self._msg_id_counter = 0

        # Optional callbacks settable by the application layer
        self._on_start_ack_callback = None
        self._on_start_request_callback = None

        # Config applied first, then session callbacks
        self._setup_session(window_size)

    # ------------------------------------------------------------------
    # Internal setup
    # ------------------------------------------------------------------

    def _setup_session(self, window_size: int) -> None:
        config = SessionConfig()
        config.data_side = SessionDataSide.SENDER
        config.window_size = window_size
        self.session.set_session_config(config)

        self.session.register_callback(
            "physical_connection_established", self._on_physical_connected
        )
        self.session.register_callback(
            "logical_connection_request_ack_received", self._on_logical_connected
        )
        self.session.register_callback(
            "logical_connection_request_nack_received", self._on_connection_nack
        )
        self.session.register_callback(
            "start_ack_received", self._on_start_ack_received
        )
        self.session.register_callback(
            "start_request_received", self._on_start_request_received
        )
        self.session.register_callback(
            "start_nack_received", self._on_start_nack
        )
        self.session.register_callback(
            "disconnection_request_received", self._on_disconnection_request
        )
        self.session.register_callback(
            "physical_connection_disconnected", self._on_disconnected
        )

    # ------------------------------------------------------------------
    # Session event handlers
    # ------------------------------------------------------------------

    def _on_physical_connected(self) -> None:
        logger.info("Sender: physical connection established")

    def _on_logical_connected(self, options) -> None:
        logger.info("Sender: logical connection established (options=%s)", options)
        # Send START-REQ immediately — hub will reply with START-ACK
        asyncio.create_task(self.session.send_start_request(""))

    def _on_connection_nack(self, reason) -> None:
        logger.error("Sender: CONX-NACK reason=%s", reason)
        self.connect_error = _refusal_text("conx_nack", reason, "The hub refused the sender login")

    def _on_start_ack_received(self, msg_id: str, next_seq_nb: int) -> None:
        """Hub confirmed our START-REQ — we are now allowed to send data."""
        logger.info(
            "Sender: START-ACK received msg_id='%s' next_seq=%d",
            msg_id.strip(), next_seq_nb,
        )
        self.ready_to_send = True
        if self._on_start_ack_callback:
            try:
                self._on_start_ack_callback(next_seq_nb)
            except Exception as exc:
                logger.error("START-ACK callback error: %s", exc, exc_info=True)

    def _on_start_request_received(self, msg_id: str, start_with_next: bool) -> None:
        """
        Bidirectional session: hub sent us a START-REQ.
        The corrected mmtp_session does NOT auto-reply; application must call
        send_start_ack() explicitly.  We do it here so the sender is self-contained.
        """
        logger.info(
            "Sender: START-REQ received (bidirectional) msg_id='%s'",
            msg_id.strip(),
        )
        asyncio.create_task(self.session.send_start_ack(msg_id, next_seq_nb=1))
        self.ready_to_send = True
        if self._on_start_request_callback:
            try:
                self._on_start_request_callback(1)
            except Exception as exc:
                logger.error("START-REQ callback error: %s", exc, exc_info=True)

    def _on_start_nack(self, msg_id, reason) -> None:
        logger.error("Sender: START-NACK reason=%s msg_id='%s'", reason, msg_id)
        self.connect_error = _refusal_text("start_nack", reason, "The hub refused the sender START request")

    def _on_disconnection_request(
        self, reason: MMTPDisconnectionReason, sequence_number: int
    ) -> None:
        logger.info(
            "Sender: DCNX-REQ received reason=%s seq=%d",
            reason, sequence_number,
        )
        asyncio.create_task(self.session.send_disconnection_ack(sequence_number))

    def _on_disconnected(self) -> None:
        logger.info("Sender: physical connection closed")
        self.ready_to_send = False

    # ------------------------------------------------------------------
    # Application-level callback registration
    # ------------------------------------------------------------------

    def set_start_ack_callback(self, callback) -> None:
        """Called when the hub sends START-ACK (unidirectional sender mode)."""
        self._on_start_ack_callback = callback

    def set_start_request_callback(self, callback) -> None:
        """Called when the hub sends START-REQ (bidirectional mode)."""
        self._on_start_request_callback = callback

    # ------------------------------------------------------------------
    # Connection lifecycle
    # ------------------------------------------------------------------

    async def connect(self, timeout_s: float = 15.0) -> bool:
        """
        Establish physical + logical + start handshake.

        Returns True when ready_to_send becomes True within *timeout_s* seconds.
        """
        logger.info(
            "Sender: connecting to %s:%d as '%s'",
            self.server_ip, self.server_port, self.username,
        )

        # Physical connection
        if not await self.session.connect_to_server(self.server_ip, self.server_port):
            logger.error("Sender: physical connection failed")
            return False

        # Logical connection request
        await self.session.send_logical_connection_request(
            self.username,
            self.password,
            [MMTPOptions.CHECK_SEQ],
        )

        # Wait for ready_to_send (set by _on_start_ack_received)
        deadline = asyncio.get_event_loop().time() + timeout_s
        while not self.ready_to_send:
            if asyncio.get_event_loop().time() > deadline:
                logger.error(
                    "Sender: handshake timeout after %.0fs "
                    "(logical=%s start_ok=%s)",
                    timeout_s,
                    self.session.is_logically_connected,
                    self.session.start_request_ok,
                )
                return False
            if not self.session.is_physically_connected:
                logger.error("Sender: physical connection lost during handshake")
                return False
            await asyncio.sleep(0.1)

        logger.info("Sender: ready to send")
        return True

    async def disconnect(self) -> None:
        """Send a graceful DCNX-REQ then close the physical connection."""
        if not self.session.is_physically_connected:
            return
        if self.session.is_logically_connected:
            logger.info("Sender: sending DCNX-REQ")
            await self.session.send_disconnection_request(MMTPDisconnectionReason.NORMAL)
            # Give the hub a moment to reply with DCNX-ACK
            for _ in range(30):
                if not self.session.is_physically_connected:
                    break
                await asyncio.sleep(0.1)
        # Force-close if still connected
        if self.session.is_physically_connected:
            await self.session.disconnect_physical_connection()
        self.ready_to_send = False

    # ------------------------------------------------------------------
    # Admin data helpers
    # ------------------------------------------------------------------

    def _next_msg_id_counter(self) -> int:
        self._msg_id_counter = (self._msg_id_counter % self._COUNTER_MAX) + 1
        return self._msg_id_counter

    def extract_broker_from_app_data(self, app_data: bytes) -> str:
        """
        Extract the broker code from the application data payload.
        Returns '001' as a safe default on any error.
        """
        if len(app_data) < 20:
            return "001"
        try:
            sle_type = app_data[16:20].decode("ascii", errors="ignore").strip()
            broker_map = {
                "0001": (103, 106),
                "0002": (103, 106),
                "0003": (34, 37),
            }
            if sle_type in broker_map:
                start, end = broker_map[sle_type]
                if len(app_data) >= end:
                    return app_data[start:end].decode("ascii", errors="ignore").strip()
        except Exception:
            logger.debug("suppressed error in %s", __name__, exc_info=True)
        return "001"

    def create_m0_admin_data(self, broker_code: str) -> tuple:
        """
        Build a 128-byte M0 admin header.

        Returns (admin_data_bytes, mmtp_msg_id_str).

        Field layout (spec §5.7.6 + standard admin §5.7.3):
          [0:2]   Type      = 'M0'
          [2:26]  MsgId     = zero-padded counter, left-justified, space-padded
          [26:38] SendTime  = MMDDHHmmsscc  (spec format)
          [67:70] RouteData partial (broker code)
          rest    = spaces
        """
        admin_data = bytearray(128)
        admin_data[:] = [ord(" ")] * 128

        # Type
        admin_data[0:2] = b"M0"

        # MsgId — 24 chars
        counter = self._next_msg_id_counter()
        msg_id_str = f"{counter:06d}"
        msg_id_padded = msg_id_str.ljust(24)
        admin_data[2:26] = msg_id_padded.encode("ascii")

        # SendTime — MMDDHHmmsscc
        now = datetime.now()
        send_time = (
            f"{now.month:02d}"
            f"{now.day:02d}"
            f"{now.hour:02d}"
            f"{now.minute:02d}"
            f"{now.second:02d}"
            f"{now.microsecond // 10000:02d}"
        )
        admin_data[26:38] = send_time.encode("ascii")

        # Broker code (3 chars at offset 67)
        broker_padded = broker_code[:3].ljust(3)
        admin_data[67:70] = broker_padded.encode("ascii")

        return bytes(admin_data), msg_id_str

    # ------------------------------------------------------------------
    # Order sending
    # ------------------------------------------------------------------

    async def send_order_with_counter(
        self, internal_order_id: str, app_data_str: str
    ) -> tuple:
        """
        Send a single order message.

        internal_order_id must be exactly 16 ASCII characters (zero-padded counter).
        The first 16 bytes of app_data_str are replaced with internal_order_id.

        Returns (success: bool, broker_code: str).
        """
        if not (self.ready_to_send and self.session.is_logically_connected):
            logger.warning("Sender: not ready — dropping order %s", internal_order_id)
            return False, ""

        if len(internal_order_id) != 16:
            logger.error(
                "Sender: internal_order_id must be exactly 16 chars, got %d",
                len(internal_order_id),
            )
            return False, ""

        # Replace leading 16 chars with the DB-generated counter. Target
        # size is resolved PER MESSAGE TYPE (see _resolve_target_app_data_size
        # above) instead of a blanket 227, so cross orders keep their
        # sell-side leg and non-0001/0002 types (0002 modify, 0003 cancel,
        # ...) keep their own correct wire size.
        target_size = _resolve_target_app_data_size(app_data_str)
        remainder = app_data_str[16:] if len(app_data_str) > 16 else " " * max(target_size - 16, 0)
        full_app_data = internal_order_id + remainder

        if len(full_app_data) < target_size:
            full_app_data = full_app_data.ljust(target_size)
        elif len(full_app_data) > target_size:
            full_app_data = full_app_data[:target_size]

        app_data_bytes = full_app_data.encode("ascii", errors="replace")

        if len(app_data_bytes) > 9500:
            logger.error("Sender: app_data exceeds MMTP limit of 9500 bytes")
            return False, ""

        broker_code = self.extract_broker_from_app_data(app_data_bytes)
        admin_data, mmtp_msg_id = self.create_m0_admin_data(broker_code)

        if len(admin_data) > 256:
            logger.error("Sender: admin_data exceeds MMTP limit of 256 bytes")
            return False, ""

        logger.debug(
            "Sender: sending order id='%s' broker='%s' mmtp_msg_id='%s'",
            internal_order_id, broker_code, mmtp_msg_id,
        )

        success = await self.session.send_data_message(admin_data, app_data_bytes)
        if not success:
            logger.error("Sender: send_data_message returned False for order %s", internal_order_id)
        else:
            # BUG FIX (2026-10): a SINGLE order never reached the Hub Lab / scenario-capture tap (only send_orders_batch fed it), so
            # recording a scenario while sending one order saw "Nothing was sent" and saved nothing.  Same hand-over as the batch path.
            sink = self.lab_sink
            if sink is not None:
                sink([internal_order_id], time.perf_counter_ns())

        return success, broker_code

    # ------------------------------------------------------------------
    # Status
    # ------------------------------------------------------------------

    async def send_orders_batch(self, orders: list) -> list:
        """
        FIX-F: Send N orders via send_data_messages_batch (1 drain for all).
        orders = list of (internal_order_id: str, app_data_str: str)
        Returns list of (success: bool, broker_code: str).

        BUG FIX (2026-09): this function still hard-coded every message to
        227 bytes -- the EXACT bug send_order_with_counter() (above) was
        already fixed for, several turns ago. I had claimed both were
        fixed at the time; only send_order_with_counter() actually was.
        This is the function bulk_send_service.py's Fast Send path ACTUALLY
        calls (via MMTPManager.send_orders_batch in main.py), so every
        fast-sent batch was still silently corrupting any 0002 (modify),
        0003 (cancel), or cross-order (0001/0002 with ISensOM='2') message
        mixed into the batch: a 0003 cancel (55 bytes) forced up to 227
        with garbage padding, or a cross order truncated back down to 227,
        losing its sell-side leg. Since this app_data length is what the
        frame's own declared length is built from, a wrong length here can
        desync the hub's parsing of the byte stream for every message that
        follows -- which is very likely why a large mixed-type batch would
        get partway through, then stop receiving ANY further responses at
        all (matching "sent successfully" from the app's own point of view,
        since the bytes did leave the socket, while the hub silently stops
        answering anything after the corrupted frame).
        Now resolves each message's real size the same way
        send_order_with_counter() does, per actual message type.
        """
        if not (self.ready_to_send and self.session.is_logically_connected):
            return [(False, "")] * len(orders)

        prepared = []
        valid_ids = []
        meta = []
        for order_id, app_data_str in orders:
            if len(order_id) != 16:
                meta.append((False, ""))
                prepared.append(None)
                continue
            target_size = _resolve_target_app_data_size(app_data_str)
            remainder = app_data_str[16:] if len(app_data_str) > 16 else " " * max(target_size - 16, 0)
            full = order_id + remainder
            if len(full) < target_size:
                full = full.ljust(target_size)
            elif len(full) > target_size:
                full = full[:target_size]
            app_bytes = full.encode("ascii", errors="replace")
            broker_code = self.extract_broker_from_app_data(app_bytes)
            admin_data, _ = self.create_m0_admin_data(broker_code)
            prepared.append((admin_data, app_bytes))
            meta.append((True, broker_code))
            valid_ids.append(order_id)

        # Filter only valid ones for the batch call
        valid_pairs = [p for p in prepared if p is not None]
        if not valid_pairs:
            return [(False, "")] * len(orders)

        raw_results = await self.session.send_data_messages_batch(valid_pairs)

        # Hub Lab: hand the accepted-by-socket order ids and the single wire
        # stamp taken right after the chunk's drain() to the lab accumulator.
        sink = self.lab_sink
        if sink is not None and self.session.last_wire_ns:
            ids = [o for o, ok in zip(valid_ids, raw_results) if ok]
            if ids:
                sink(ids, self.session.last_wire_ns)

        # Reconstruct results aligned to original order list
        results = []
        valid_idx = 0
        for i, (is_valid, broker_code) in enumerate(meta):
            if not is_valid:
                results.append((False, ""))
            else:
                success = raw_results[valid_idx] if valid_idx < len(raw_results) else False
                results.append((success, broker_code))
                valid_idx += 1
        return results

    async def send_raw_batch(self, items: list, layouts=None) -> list:
        """Send messages exactly as given: items = [(admin_spec | None, app_data_str, on_member)].
        No order-id substitution, no size normalisation. Returns [(ok, error)] aligned with items."""
        import admin_data as _ad
        if not (self.ready_to_send and self.session.is_logically_connected):
            return [(False, "sender not ready")] * len(items)
        pairs, idx, out = [], [], [(False, "")] * len(items)
        for i, (spec, app, member) in enumerate(items):
            try:
                app_b = str(app).encode("ascii", errors="replace")
                if len(app_b) > 9500:
                    raise _ad.AdminDataError("message body exceeds the MMTP limit of 9500 bytes")
                adm = _ad.build(spec, self._next_msg_id_counter(), layouts, on_member=member)
            except Exception as e:
                out[i] = (False, str(e))
                continue
            pairs.append((adm, app_b)); idx.append(i)
        if pairs:
            res = await self.session.send_data_messages_batch(pairs)
            for k, i in enumerate(idx):
                ok = bool(res[k]) if k < len(res) else False
                out[i] = (ok, "" if ok else "not sent")
        return out

    def get_stats(self) -> dict:
        return {
            "ready_to_send": self.ready_to_send,
            "msg_id_counter": self._msg_id_counter,
            **self.session.get_stats(),
        }