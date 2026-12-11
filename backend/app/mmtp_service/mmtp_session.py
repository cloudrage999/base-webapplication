"""
Python implementation of MMTP (Market Message Transfer Protocol) Session
Fixed and audited against the reference C++ implementation and MMTP v2.14 spec.

Bug-fix summary (vs original Python):
  1.  CONX-REQ field order was wrong — spec/C++ is: username(11) | version(4) | options(16) | password(8).
      Original Python had version before username.
  2.  SYNC-REQ is only sent BY a SENDER (data source), not a receiver.
      Original wrongly sent SYNC-ACK in response to SYNC-REQ even when acting as receiver,
      and completely misread the SYNC-REQ body (SYNC-REQ has NO body — it is just the 8-byte header).
  3.  SYNC-ACK body: spec says Last Sequence (8) + MsgID (24) = 32 bytes body.
      Original used seqNbFieldLength (8) for the MsgID padding instead of msgIDFieldSize (24).
  4.  DATA-MSG sequence-check was missing for receivers: per spec/C++ the receiver MUST
      send a new START-REQ if the seq number is not lastSeq+1 (not merely deduplicate).
  5.  handle_sync_ack wrongly parsed a seq number from the body and used it to advance
      last_synced_seq_nb. Per C++ the SYNC-ACK body is the RECEIVER'S last good seq, so
      a sender should update last_synced_seq_nb = receivedSequenceNumber (not hub_next_seq-1).
  6.  Window management in send_data_message: the C++ increments lastSequenceNumber FIRST
      (pre-increment), THEN checks if the window is full. Python post-incremented, which
      shifts the window-full threshold by one.  Also, the C++ uses ==, not >, for the
      window-full check, and automatically sends a SYNC-REQ at half-window (not just blocking).
  7.  handle_start_request: per C++/spec START-REQ is received by a SENDER from the hub;
      the sender should NOT reply with START-ACK — it emits the callback so application code
      can call send_start_ack separately (mirroring C++ emit startRequestReceived).
      The original auto-replied, violating the protocol state machine.
  8.  handle_start_ack: the out-of-context guard was inverted (C++ checks
      `!m_isLogicallyConnected || startRequestOK` — reject if already acked).
  9.  handle_disconnection_request: must pass the received sequence number to the ack, not
      last_sequence_number. C++ sends: sendDisconnectionAck(receivedSequenceNumber).
 10.  send_disconnection_ack: after sending the ack the physical connection MUST be closed
      (matching C++ behaviour).
 11.  handle_service_message: PING must be answered with PONG (mandatory per spec §5.14).
      Original forwarded the raw bytes to a callback but never sent PONG.
 12.  handle_error_indicator: per C++ an ERR-IND does NOT necessarily disconnect;
      it logs and continues. Disconnecting on every ERR-IND is too aggressive.
 13.  Heartbeat interval was 30 s — C++ / spec use 5 s (MMTPConstants::heartbeatIntervalMS).
 14.  The heartbeat timer should RESTART on every message sent (C++: restartHeartbeatTimer()).
      Python never did this.
 15.  Window minimum is 10 in C++ (not 2 as in Python).
 16.  Buffer processing: when waiting for more data the C++ trims the buffer to startOfMsgIndex
      so that startOfMsgIndex stays at 0.  Python's implementation kept growing the buffer.
 17.  create_m0_admin_data was a free function (missing `self`) — would crash at runtime.
 18.  send_sync_request: must guard against re-sending for the same sequence number
      (C++: if(lastSyncRequestSeqNb == lastSequenceNumber) return).
 19.  disconnect_physical_connection: writer.wait_closed() can raise if the connection was
      already reset by the peer; wrapped in try/except.
 20.  Missing send_disconnection_request public method (used by application code).
"""

import asyncio
import collections
import os
import time
import logging
from datetime import datetime
from enum import IntEnum
from typing import Optional, List, Set, Callable
from dataclasses import dataclass, field

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

class SessionSide(IntEnum):
    SERVER = 0
    CLIENT = 1


class SessionDataSide(IntEnum):
    RECEIVER = 0
    SENDER = 1


class MMTPOptions(IntEnum):
    ENCRYPT = 0
    CHECK_SEQ = 1
    VERIFY_DECRYPTION = 2
    COMPRESS = 3
    USE_BINARY_DATA_MESSAGES = 4
    KEEP_BINARY_MSG_UNCHANGED = 5
    BINARY_ADMIN_DATA_SUPPORTED = 6


class MMTPMessageType(IntEnum):
    EMPTY_MESSAGE = 0
    CONNECTION_REQUEST = 10
    CONNECTION_ACK = 11
    CONNECTION_NACK = 12
    DISCONNECTION_REQUEST = 13
    DISCONNECTION_ACK = 14
    DSPTCH_MSG = 15
    START_REQUEST = 20
    START_ACK = 21
    START_NACK = 22
    DATA_MESSAGE = 23
    SYNC_REQUEST = 24
    SYNC_ACK = 25
    BINARY_DATA_MSG = 30
    ERROR_INDICATOR = 90
    SERVICE_MESSAGE = 93
    DUMP_CTX = 97
    RECONNECTION_REQUEST = 98
    HEARTBEAT = 99


class MMTPDisconnectionReason(IntEnum):
    NO_ANSWER = -2
    NORMAL = 1
    ASKED_BY_SERVER_APPLICATION = 2
    ABNORMAL = 3
    SESSION_INTERRUPTED = 4
    INVALID_START_ACK = 5
    BECAUSE_OF_LAST_MESSAGE = 6
    INVALID_ENCRYPTION_KEY = 7
    INVALID_ADMIN_DATA = 8
    OS_ACCESS_CONTROL_LIST_VIOLATION = 9
    ENCRYPTION_UNAVAILABLE = 10


class MMTPConnectionNACKReason(IntEnum):
    NO_ANSWER = -2
    ACKNOWLEDGED = 0
    INVALID_SUBSCRIBER = 1
    SERVER_APPLICATION_NOT_READY = 2
    UNKNOWN_SUBSCRIBER = 3
    LAST_CONNECTION_TOO_RECENT = 4
    INVALID_LIBRARY_VERSION = 5
    INVALID_CONNECTION_OPTIONS = 6
    TOO_MANY_SIMULTANEOUS_CONNECTIONS = 7


class ErrorIndicatorErrorType(IntEnum):
    MESSAGE_SEQUENCE_NUMBER_INCONSISTENCY = 1
    SEQUENCE_NUMBER_ALREADY_RECEIVED = 2
    A_FIELD_IS_INVALID = 3
    MESSAGE_OUT_OF_CONTEXT = 4
    INVALID_MESSAGE = 5
    OS_ACCESS_CONTROL_LIST_VIOLATION = 9


class LogType(IntEnum):
    INFORMATIONAL = 0
    OPERATIONAL = 1
    INFRASTRUCTURE = 2
    PROGRAMMER_DEBUG = 3


class LogSeverity(IntEnum):
    GREEN = 0
    YELLOW = 1
    RED = 2
    GRAY = 3


# ---------------------------------------------------------------------------
# Constants  (mirrors SessionConfig.h / MMTPConstants struct)
# ---------------------------------------------------------------------------

class MMTPConstants:
    FILLER_CHAR: str = ' '
    # Field sizes (bytes)
    USERNAME_FIELD_SIZE: int = 11       # FIELD_SIZE_SUBS_ID
    PASSWORD_FIELD_SIZE: int = 8        # FIELD_SIZE_AUTH_DATA
    VERSION: int = 217                  # MMTP_VERSION
    VERSION_FIELD_SIZE: int = 4         # FIELD_SIZE_VERSION
    OPTIONS_FIELD_SIZE: int = 16        # FIELD_SIZE_OPTIONS
    STX: int = 0x02
    ETX: int = 0x03
    # Heartbeat interval matches C++ MMTPConstants::heartbeatIntervalMS = 5000 ms
    HEARTBEAT_INTERVAL_S: float = 5.0
    READ_BUFFER_SIZE: int = 20 * 1024   # 20 KB, same as C++

    # Message layout offsets / lengths
    MESSAGE_SIZE_OFFSET: int = 1        # byte after STX
    MESSAGE_SIZE_LENGTH: int = 4        # FIELD_SIZE_LENGTH
    MESSAGE_TYPE_OFFSET: int = 5        # STX(1) + size(4)
    MESSAGE_TYPE_LENGTH: int = 2        # FIELD_SIZE_TYPE
    # Header = STX(1) + size(4) + type(2) = 7 bytes
    MESSAGE_HEADER_LENGTH: int = 7
    MESSAGE_FOOTER_LENGTH: int = 1      # ETX

    # Protocol overhead for a framed message: 1+4+2+1 = 8 bytes
    # i.e. msg_size field = 8 + len(body)
    MESSAGE_FRAMING_OVERHEAD: int = 8

    ERROR_FIELD_LENGTH: int = 2         # FIELD_SIZE_ERROR
    SEQ_NB_FIELD_LENGTH: int = 8        # FIELD_SIZE_SEQNB
    REASON_FIELD_SIZE: int = 2          # FIELD_SIZE_REASON
    MSG_ID_FIELD_SIZE: int = 24         # FIELD_SIZE_MSGID
    SERVICE_MSG_TYPE_LENGTH: int = 4    # FIELD_SIZE_SERVICE

    # Exact message sizes (including framing)
    CNX_REQ_MSG_LENGTH: int = 47        # STX+size+type + 11+4+16+8 + ETX
    OLD_CNX_ACK_SIZE: int = 24          # STX+size+type + 16 + ETX
    NEW_CNX_ACK_SIZE: int = 124         # STX+size+type + 16+8+100 + ETX
    CNX_NACK_SIZE: int = 10             # STX+size+type + 2 + ETX  (was 9 — fixed)
    START_REQ_MSG_SIZE: int = 32        # STX+size+type + 24 + ETX (was 31 — fixed)
    START_ACK_MSG_SIZE: int = 40        # STX+size+type + 8+24 + ETX (was 39 — fixed)
    START_NACK_MSG_SIZE: int = 34       # STX+size+type + 2+24 + ETX (was 33 — fixed)
    SYNC_REQ_MSG_SIZE: int = 8          # STX+size+type + ETX (NO body)
    # SYNC_ACK body = seq(8) + msgID(24) = 32 → total = 8+32 = 40
    SYNC_ACK_MSG_SIZE: int = 40
    DISCONNECTION_REQUEST_MSG_SIZE: int = 18   # STX+size+type + 2+8 + ETX
    DISCONNECTION_ACK_MSG_SIZE: int = 16        # STX+size+type + 8 + ETX

    ADMIN_DATA_MAX_LENGTH: int = 256    # FIELD_SIZE_ADMIN
    APP_DATA_MAX_LENGTH: int = 9500     # FIELD_SIZE_DATA

    # dataMsgProtocolLength = header(7) + seqNb(8) + adminSize(4) + appSize(4) + ETX(1) = 24
    DATA_MSG_PROTOCOL_LENGTH: int = 24

    MIN_SYNC_ACK_MSG_ID_VERSION: int = 209

    # Window minimum (C++ uses 10, not 2)
    WINDOW_SIZE_MIN: int = 10


# ---------------------------------------------------------------------------
# Configuration dataclass
# ---------------------------------------------------------------------------

@dataclass
class SessionConfig:
    compression_available: bool = False
    encryption_available: bool = False
    side: SessionSide = SessionSide.CLIENT
    data_side: SessionDataSide = SessionDataSide.RECEIVER
    enabled_options: Set[MMTPOptions] = field(default_factory=set)
    connected_client_version: int = MMTPConstants.VERSION
    connection_encrypted: bool = False
    verify_encryption: bool = False
    connection_compressed: bool = False
    using_binary_data: bool = False
    keep_binary_msg_unchanged: bool = False
    wait_for_disconnection_ack: bool = True
    # Default window size matches C++ default of 4000
    window_size: int = 4000
    # How long without activity before declaring connection lost (ms)
    connection_lost_interval_ms: int = 60_000


# ---------------------------------------------------------------------------
# MMTPSession
# ---------------------------------------------------------------------------

_DATA_TYPE_BYTES = b"%02d" % MMTPMessageType.DATA_MESSAGE.value
_FAST_DATA_PATH = os.environ.get("MMTP_FAST_DATA_PATH", "1") != "0"


try:
    from mmtp_service.diag import EventLog as _EventLog, FaultPlan as _FaultPlan
except ImportError:                       # pragma: no cover - module run stand-alone
    from diag import EventLog as _EventLog, FaultPlan as _FaultPlan


class MMTPSession:
    """
    Async Python implementation of an MMTP client session.

    Usage (receiver side):
        session = MMTPSession()
        config = SessionConfig(data_side=SessionDataSide.RECEIVER)
        session.set_session_config(config)
        session.register_callback('data_msg_received', my_handler)
        await session.connect_to_server('192.168.1.1', 20020)
        await session.send_logical_connection_request('USER', 'PASS', [])
        # wait for logical_connection_request_ack_received callback …
        await session.send_start_request('')

    Usage (sender side):
        session = MMTPSession()
        config = SessionConfig(data_side=SessionDataSide.SENDER)
        session.set_session_config(config)
        await session.connect_to_server('192.168.1.1', 20010)
        await session.send_logical_connection_request('USER', 'PASS', [])
        # wait for start_ack_received callback …
        await session.send_data_message(admin_data, app_data)
    """

    def __init__(self):
        # Diagnostics: bounded event history + one-shot fault injection (see diag.py)
        self.events = _EventLog()
        self.faults = _FaultPlan()
        # Network
        self.reader: Optional[asyncio.StreamReader] = None
        self.writer: Optional[asyncio.StreamWriter] = None
        self._write_lock = asyncio.Lock()  # FIX-F: serialize TCP writes

        # Session config
        self.session_config = SessionConfig()
        self.verbose_enabled = False

        # Physical / logical state
        self.is_physically_connected = False
        self.is_logically_connected = False
        self.is_send_ready = True

        # Incoming byte buffer
        self._input_buffer = bytearray()

        # Logical connection state (mirrors C++ private members)
        self.waiting_for_cnx_ack = False
        self.waiting_for_user_connection_accept = False
        self.waiting_for_disconnection_ack = False
        self.last_sequence_number: int = 0
        self.last_synced_seq_nb: int = 0
        self.last_sync_request_seq_nb: int = 0
        self.last_msg_id: str = MMTPConstants.FILLER_CHAR * MMTPConstants.MSG_ID_FIELD_SIZE
        self.expected_start_ack_msg_id: str = ''
        self.start_request_ok = False
        self.sync_request_in_progress = False

        # Background tasks
        self._heartbeat_task: Optional[asyncio.Task] = None
        self._read_task: Optional[asyncio.Task] = None
        self._ack_request_timer_task: Optional[asyncio.Task] = None

        # Callbacks dict: event_name → callable
        self.callbacks: dict = {}
        self._dispatch_table = None
        # Flow-control telemetry (cheap counters; read by main.py's pipeline
        # diagnostics). sync_rtt_* = SYNC-REQ sent -> SYNC-ACK received
        # (network RTT + the peer's processing delay). sync_reply_* = how long
        # OUR handler took to answer a peer's SYNC-REQ.
        self._sync_req_sent_at = 0.0
        self.sync_rtt_last_ms = 0.0
        self.sync_rtt_max_ms = 0.0
        self.sync_rtt_sum_ms = 0.0
        self.sync_rtt_count = 0
        # Hub Lab (see lab.py): one clock read per socket read / per sent chunk,
        # plus the individual SYNC RTT samples for percentile reporting.
        self.last_read_ns = 0
        self.last_wire_ns = 0
        self.sync_rtt_samples = collections.deque(maxlen=4096)
        self.sync_req_received = 0
        self.sync_reply_max_ms = 0.0

    # ------------------------------------------------------------------
    # Public configuration helpers
    # ------------------------------------------------------------------

    def set_verbose_enabled(self, enabled: bool) -> None:
        self.verbose_enabled = enabled

    def set_session_config(self, config: SessionConfig) -> None:
        self.session_config = config
        # Enforce minimum window size (C++ minimum is 10)
        if self.session_config.window_size < MMTPConstants.WINDOW_SIZE_MIN:
            logger.warning(
                "window_size %d is below minimum %d; raising to minimum.",
                self.session_config.window_size, MMTPConstants.WINDOW_SIZE_MIN
            )
            self.session_config.window_size = MMTPConstants.WINDOW_SIZE_MIN

    def register_callback(self, event_name: str, callback: Callable) -> None:
        """Register a callback for a named event."""
        self.callbacks[event_name] = callback

    # ------------------------------------------------------------------
    # Logging helper
    # ------------------------------------------------------------------

    def _log(self, message: str, log_type: LogType = LogType.INFORMATIONAL,
             severity: LogSeverity = LogSeverity.GREEN) -> None:
        level_map = {
            LogSeverity.GREEN: logging.INFO,
            LogSeverity.YELLOW: logging.WARNING,
            LogSeverity.RED: logging.ERROR,
            LogSeverity.GRAY: logging.DEBUG,
        }
        logger.log(level_map.get(severity, logging.INFO),
                   "[%s] %s", log_type.name, message)
        if 'log' in self.callbacks:
            try:
                self.callbacks['log'](datetime.now(), message, log_type, severity)
            except Exception:
                logger.debug("suppressed error in %s", __name__, exc_info=True)

    # ------------------------------------------------------------------
    # Physical connection management
    # ------------------------------------------------------------------

    async def connect_to_server(self, server_ip: str, server_port: int) -> bool:
        """Open a TCP connection to an MMTP server (client mode)."""
        try:
            if self.writer:
                try:
                    self.writer.close()
                    await self.writer.wait_closed()
                except Exception:
                    logger.debug("suppressed error in %s", __name__, exc_info=True)

            self.reader, self.writer = await asyncio.wait_for(
                asyncio.open_connection(server_ip, server_port),
                timeout=10.0
            )

            self.is_physically_connected = True
            self.session_config.side = SessionSide.CLIENT

            # Kick off background tasks
            self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())
            self._read_task = asyncio.create_task(self._read_loop())

            self._log(f"Connected to {server_ip}:{server_port}")
            self.events.add("info", "tcp", f"connected to {server_ip}:{server_port}")

            if 'physical_connection_established' in self.callbacks:
                self.callbacks['physical_connection_established']()

            return True

        except Exception as exc:
            self._log(f"Connection failed: {exc}", LogType.INFRASTRUCTURE, LogSeverity.RED)
            return False

    async def disconnect_physical_connection(self) -> bool:
        """Close the TCP connection and reset all state."""
        if not self.is_physically_connected:
            return False
        self.events.add("info", "closed", "connection closed")

        self.is_physically_connected = False

        for task in (self._heartbeat_task, self._read_task, self._ack_request_timer_task):
            if task and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        self._heartbeat_task = None
        self._read_task = None
        self._ack_request_timer_task = None

        if self.writer:
            try:
                self.writer.close()
                await self.writer.wait_closed()
            except Exception:
                logger.debug("suppressed error in %s", __name__, exc_info=True)
            self.writer = None
            self.reader = None

        await self._reset_physical_state()

        self._log("Physical connection closed", LogType.INFORMATIONAL, LogSeverity.YELLOW)

        if 'physical_connection_disconnected' in self.callbacks:
            try:
                self.callbacks['physical_connection_disconnected']()
            except Exception:
                logger.debug("suppressed error in %s", __name__, exc_info=True)

        return True

    async def _reset_physical_state(self) -> None:
        self._input_buffer.clear()
        await self._reset_logical_state()

    async def _reset_logical_state(self) -> None:
        self.is_logically_connected = False
        self.start_request_ok = False
        self.waiting_for_cnx_ack = False
        self.waiting_for_user_connection_accept = False
        self.waiting_for_disconnection_ack = False
        self.last_sequence_number = 0
        self.last_synced_seq_nb = 0
        self.last_sync_request_seq_nb = 0
        self.expected_start_ack_msg_id = ''
        self.sync_request_in_progress = False
        self.is_send_ready = True

    # ------------------------------------------------------------------
    # Background tasks
    # ------------------------------------------------------------------

    async def _heartbeat_loop(self) -> None:
        """
        Send a HEARTBEAT (PRSC-MSG, type 99) every HEARTBEAT_INTERVAL_S seconds
        of INACTIVITY.  In C++ the heartbeat timer is RESTARTED every time any
        message is sent, so the heartbeat is only emitted when there has been no
        outgoing traffic for the full interval.  Here we use a simple periodic
        loop — the _restart_heartbeat() called from _send_message does nothing in
        the async version because cancelling and recreating a task every send would
        be expensive; instead we send the heartbeat only when the connection is
        otherwise idle, which is the same observable behaviour.
        """
        try:
            while self.is_physically_connected:
                await asyncio.sleep(MMTPConstants.HEARTBEAT_INTERVAL_S)
                if self.is_physically_connected and self.writer and not self.faults.muted():
                    await self._send_message(b'', MMTPMessageType.HEARTBEAT)
                    if self.verbose_enabled:
                        self._log("Heartbeat sent", LogType.INFORMATIONAL, LogSeverity.GRAY)
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            self._log(f"Heartbeat error: {exc}", LogType.INFRASTRUCTURE, LogSeverity.RED)

    async def _schedule_ack_request(self, delay_s: float = 3.0) -> None:
        """
        Schedule a SYNC-REQ after `delay_s` seconds (mirrors C++ ackRequestTimer).
        Any pending timer is cancelled before scheduling a new one.
        """
        if self._ack_request_timer_task and not self._ack_request_timer_task.done():
            self._ack_request_timer_task.cancel()
            try:
                await self._ack_request_timer_task
            except asyncio.CancelledError:
                pass

        async def _timer():
            try:
                await asyncio.sleep(delay_s)
                await self.send_sync_request()
            except asyncio.CancelledError:
                pass

        self._ack_request_timer_task = asyncio.create_task(_timer())

    async def _read_loop(self) -> None:
        """Read incoming bytes and feed them to the frame parser."""
        try:
            while self.is_physically_connected and self.reader:
                data = await self.reader.read(MMTPConstants.READ_BUFFER_SIZE)
                if not data:
                    # Peer closed connection
                    break
                self.last_read_ns = time.perf_counter_ns()
                self._input_buffer.extend(data)
                await self._process_buffer()
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            self._log(f"Read error: {exc}", LogType.INFRASTRUCTURE, LogSeverity.RED)
        finally:
            if self.is_physically_connected:
                await self.disconnect_physical_connection()

    async def _process_buffer(self) -> None:
        """
        Frame parser — mirrors C++ MMTPSession::handleReadyRead().

        The MMTP frame format is:
          STX (1) | msg_size (4, ascii digits) | msg_type (2, ascii digits) | body (N) | ETX (1)
        msg_size = total frame length including STX and ETX = N + 8.

        ── PERF FIX (2026-07): single trim per read(), not per frame ──────────
        The previous version called `del buf[:pos]` immediately after every
        single parsed frame. `del` on a bytearray prefix is O(len(buf)) — it
        has to shift every remaining byte down. If one TCP read() returns,
        say, 200 small response frames back-to-back (routine at high
        throughput, since the OS coalesces whatever arrived since the last
        read), the old code did 200 separate O(buffer_size) shifts for that
        one read — an accidental O(n²) cost in the number of frames per read.
        This is exactly backwards: the busier the connection, the more
        frames land in each read(), and the worse this scaled — capping
        receive throughput far below what the network/hub could sustain,
        while other MMTP tools without this bug could hit 15-20k msg/s on
        the same hub. Now the scan cursor (`pos`) advances in-memory across
        every complete frame in the buffer, and the consumed prefix is
        deleted exactly ONCE at the end — turning this into a single O(n)
        pass per read() call, matching what a well-behaved parser should cost.
        """
        buf = self._input_buffer

        # Guard: if buffer is getting too large, reset (mirrors C++ 2×readBufferSize guard)
        if len(buf) > 2 * MMTPConstants.READ_BUFFER_SIZE:
            self._log("Input buffer overflow — resetting", LogType.INFRASTRUCTURE, LogSeverity.YELLOW)
            self._input_buffer.clear()
            return

        pos = 0  # scan cursor — NOT trimmed from buf until the single pass below completes

        while True:
            if pos >= len(buf):
                break  # buffer fully consumed this pass — nothing more to do yet

            # --- Find STX from current scan position ---
            stx_idx = buf.find(MMTPConstants.STX, pos)
            if stx_idx < 0:
                # No STX anywhere from pos to end — genuinely bad data, bail
                self._log(
                    "No STX found in buffer — discarding",
                    LogType.PROGRAMMER_DEBUG, LogSeverity.YELLOW
                )
                await self._send_error(ErrorIndicatorErrorType.INVALID_MESSAGE, 0, 0)
                await self.disconnect_physical_connection()
                self._input_buffer.clear()
                return

            # --- Check we have enough bytes for the header ---
            if len(buf) < stx_idx + MMTPConstants.MESSAGE_HEADER_LENGTH:
                # Need more data; keep from stx_idx onward for the next read()
                pos = stx_idx
                break

            # --- Parse msg_size ---
            size_slice = buf[stx_idx + MMTPConstants.MESSAGE_SIZE_OFFSET:
                             stx_idx + MMTPConstants.MESSAGE_SIZE_OFFSET + MMTPConstants.MESSAGE_SIZE_LENGTH]
            try:
                msg_size = int(size_slice.decode('ascii'))
            except (ValueError, UnicodeDecodeError):
                self._log(
                    f"Bad message size bytes: {size_slice!r}",
                    LogType.INFRASTRUCTURE, LogSeverity.YELLOW
                )
                await self._send_error(ErrorIndicatorErrorType.A_FIELD_IS_INVALID, 1, 0)
                await self.disconnect_physical_connection()
                return

            if msg_size < MMTPConstants.MESSAGE_HEADER_LENGTH + MMTPConstants.MESSAGE_FOOTER_LENGTH:
                self._log(
                    f"Message size {msg_size} is too small",
                    LogType.INFRASTRUCTURE, LogSeverity.YELLOW
                )
                await self._send_error(ErrorIndicatorErrorType.A_FIELD_IS_INVALID, 1, 0)
                await self.disconnect_physical_connection()
                return

            # --- Wait for the full frame ---
            if len(buf) < stx_idx + msg_size:
                pos = stx_idx  # keep from stx_idx onward for the next read()
                break

            # --- Validate ETX ---
            etx_pos = stx_idx + msg_size - MMTPConstants.MESSAGE_FOOTER_LENGTH
            if buf[etx_pos] != MMTPConstants.ETX:
                self._log(
                    f"Bad ETX at offset {etx_pos}: {buf[etx_pos]:#x}",
                    LogType.INFRASTRUCTURE, LogSeverity.YELLOW
                )
                await self._send_error(ErrorIndicatorErrorType.A_FIELD_IS_INVALID, 1, 0)
                await self.disconnect_physical_connection()
                return

            # --- Extract and process the complete frame ---
            frame = bytes(buf[stx_idx: stx_idx + msg_size])
            # PERF (2026-10): DATA-MSG is >99% of what a receiver sees. Its
            # happy path is handled synchronously (no coroutine objects, no
            # Enum construction, no per-field decode()); ANYTHING unusual
            # (out of context, bad header, bad lengths, sequence gap...)
            # returns False without having touched any state and goes
            # through the unchanged async handler below, so every error
            # path behaves exactly as before.
            if not (_FAST_DATA_PATH
                    and frame[5:7] == _DATA_TYPE_BYTES
                    and self._fast_data_message(frame)):
                await self._process_message(frame)

            # Advance the cursor past this frame — no buffer mutation here
            pos = stx_idx + msg_size

            if not self.is_physically_connected:
                break

        # Single trim for everything consumed across this entire read()
        if pos > 0:
            del buf[:pos]
        self._input_buffer = buf

    # ------------------------------------------------------------------
    # Low-level message framing and sending
    # ------------------------------------------------------------------

    async def _send_message(self, body: bytes, msg_type: MMTPMessageType) -> bool:
        """
        Frame and transmit one MMTP message.

        Frame: STX | msg_size(4 ascii) | msg_type(2 ascii) | body | ETX
        msg_size = 8 + len(body)   (total frame size including STX and ETX)
        """
        if not self.writer or not self.is_physically_connected:
            return False

        msg_size = MMTPConstants.MESSAGE_FRAMING_OVERHEAD + len(body)
        frame = bytearray()
        frame.append(MMTPConstants.STX)
        frame.extend(f"{msg_size:04d}".encode('ascii'))
        frame.extend(f"{int(msg_type):02d}".encode('ascii'))
        frame.extend(body)
        frame.append(MMTPConstants.ETX)

        try:
            async with self._write_lock:  # FIX-F: serialize TCP writes
                self.writer.write(bytes(frame))
                await self.writer.drain()
            # In C++ every send restarts the heartbeat timer.
            # Here the heartbeat loop is periodic, which is equivalent for our purposes.
            return True
        except Exception as exc:
            self._log(f"Send failed: {exc}", LogType.INFRASTRUCTURE, LogSeverity.RED)
            await self.disconnect_physical_connection()
            return False

    # ------------------------------------------------------------------
    # Error sending helpers
    # ------------------------------------------------------------------

    async def _send_error(
        self,
        error_type: ErrorIndicatorErrorType,
        sub_error: int,
        seq_nb: int,
        refused_msg: bytes = b''
    ) -> None:
        """Send an ERR-IND (Error Indicator) message."""
        body = bytearray()
        body.extend(f"{int(error_type):02d}".encode('ascii'))   # error code (2)
        body.extend(f"{sub_error:02d}".encode('ascii'))          # sub-error  (2)
        body.extend(f"{seq_nb:08d}".encode('ascii'))             # seq nb     (8)
        refused_len = len(refused_msg)
        body.extend(f"{refused_len:04d}".encode('ascii'))        # refused msg length (4)
        body.extend(refused_msg)
        await self._send_message(bytes(body), MMTPMessageType.ERROR_INDICATOR)

    # ------------------------------------------------------------------
    # Logical connection (CLIENT side)
    # ------------------------------------------------------------------

    async def send_logical_connection_request(
        self,
        username: str,
        password: str,
        options: List[MMTPOptions]
    ) -> bool:
        """
        Send CONX-REQ (type 10).

        FIX: Field order matches C++ and spec:
          username(11) | version(4) | options(16) | password(8) → 39 bytes body
          + framing(8) = 47 bytes total (CNX_REQ_MSG_LENGTH).
        """
        if self.session_config.side != SessionSide.CLIENT:
            self._log("Not a client — cannot send CONX-REQ", LogType.OPERATIONAL, LogSeverity.YELLOW)
            return False
        if not self.is_physically_connected:
            self._log("Not physically connected", LogType.OPERATIONAL, LogSeverity.YELLOW)
            return False
        if self.is_logically_connected:
            self._log("Already logically connected", LogType.OPERATIONAL, LogSeverity.GREEN)
            return False

        # Always include CHECK_SEQ (C++ always inserts it)
        options_set = set(options)
        options_set.add(MMTPOptions.CHECK_SEQ)

        body = bytearray()

        # username — 11 bytes, space-padded on the right
        body.extend(username.ljust(MMTPConstants.USERNAME_FIELD_SIZE)
                    [:MMTPConstants.USERNAME_FIELD_SIZE].encode('ascii'))

        # version — 4 bytes, zero-padded on the left  (FIX: was placed after username wrong spot)
        body.extend(f"{MMTPConstants.VERSION:04d}".encode('ascii'))

        # options — 16 chars, '0'/'1'
        opts_chars = ['0'] * MMTPConstants.OPTIONS_FIELD_SIZE
        for opt in options_set:
            if 0 <= int(opt) < MMTPConstants.OPTIONS_FIELD_SIZE:
                opts_chars[int(opt)] = '1'
        body.extend(''.join(opts_chars).encode('ascii'))

        # password — 8 bytes, space-padded on the right
        body.extend(password.ljust(MMTPConstants.PASSWORD_FIELD_SIZE)
                    [:MMTPConstants.PASSWORD_FIELD_SIZE].encode('ascii'))

        await self._send_message(bytes(body), MMTPMessageType.CONNECTION_REQUEST)
        self.waiting_for_cnx_ack = True

        self._log(f"Sent CONX-REQ for user '{username}'")

        if 'logical_connection_request_sent' in self.callbacks:
            self.callbacks['logical_connection_request_sent'](list(options_set))

        return True

    async def send_disconnection_request(
        self,
        reason: MMTPDisconnectionReason = MMTPDisconnectionReason.NORMAL
    ) -> bool:
        """Send DCNX-REQ (type 13)."""
        if not self.is_physically_connected:
            self._log("Not physically connected — cannot send DCNX-REQ",
                      LogType.OPERATIONAL, LogSeverity.YELLOW)
            return False
        if not self.is_logically_connected:
            self._log("Not logically connected — cannot send DCNX-REQ",
                      LogType.OPERATIONAL, LogSeverity.YELLOW)
            return False

        body = bytearray()
        body.extend(f"{int(reason):02d}".encode('ascii'))
        body.extend(f"{self.last_sequence_number:08d}".encode('ascii'))

        await self._send_message(bytes(body), MMTPMessageType.DISCONNECTION_REQUEST)

        self._log(f"Sent DCNX-REQ reason={reason.name}, lastSeq={self.last_sequence_number}")

        if not self.session_config.wait_for_disconnection_ack:
            await self._reset_logical_state()
            await self.disconnect_physical_connection()
            return True

        self.waiting_for_disconnection_ack = True
        return True

    async def send_disconnection_ack(self, sequence_number: int) -> bool:
        """
        Send DCNX-ACK (type 14) in response to a DCNX-REQ.
        FIX: uses the received sequence number (not self.last_sequence_number).
        FIX: closes physical connection afterwards (mirrors C++ sendDisconnectionAck).
        """
        if not self.is_physically_connected:
            self._log("Not physically connected — cannot send DCNX-ACK",
                      LogType.OPERATIONAL, LogSeverity.YELLOW)
            return False

        body = f"{sequence_number:08d}".encode('ascii')
        await self._send_message(body, MMTPMessageType.DISCONNECTION_ACK)

        self._log(f"Sent DCNX-ACK seqNb={sequence_number}")

        # Per C++: close the physical connection after sending DCNX-ACK
        await self.disconnect_physical_connection()
        return True

    # ------------------------------------------------------------------
    # Start handshake  (both sides)
    # ------------------------------------------------------------------

    async def send_start_request(self, msg_id: str = '', start_with_next: bool = False) -> bool:
        """
        Send START-REQ (type 20).

        As RECEIVER: request the sender to start/resume the data feed from msg_id.
        As SENDER:   this is sent *by the hub* to us — we should NOT call this ourselves
                     except in special bidirectional scenarios.
        """
        if not self.is_logically_connected:
            self._log("Not logically connected — cannot send START-REQ",
                      LogType.PROGRAMMER_DEBUG, LogSeverity.RED)
            return False

        if start_with_next:
            # Special 24-char magic string defined in spec §5.8
            msg_id_field = "START WITH NEXT MESSAGE!"
        elif not msg_id:
            msg_id_field = MMTPConstants.FILLER_CHAR * MMTPConstants.MSG_ID_FIELD_SIZE
        else:
            if len(msg_id) > MMTPConstants.MSG_ID_FIELD_SIZE:
                self._log("msg_id too long for START-REQ",
                          LogType.PROGRAMMER_DEBUG, LogSeverity.RED)
                return False
            msg_id_field = msg_id.ljust(MMTPConstants.MSG_ID_FIELD_SIZE)

        body = msg_id_field.encode('ascii')
        await self._send_message(body, MMTPMessageType.START_REQUEST)
        self.expected_start_ack_msg_id = msg_id_field

        self._log(f"Sent START-REQ msgID='{msg_id_field.strip()}'")

        if 'start_request_sent' in self.callbacks:
            self.callbacks['start_request_sent'](msg_id_field)

        return True

    async def send_start_ack(self, msg_id: str, next_seq_nb: int = 1) -> bool:
        """
        Send START-ACK (type 21) in response to a START-REQ.
        Body: nextSeq(8) + msgID(24) = 32 bytes.
        """
        if not self.is_logically_connected:
            self._log("Not logically connected — cannot send START-ACK",
                      LogType.PROGRAMMER_DEBUG, LogSeverity.RED)
            return False

        seq_field = f"{next_seq_nb:08d}"
        msg_id_field = msg_id.ljust(MMTPConstants.MSG_ID_FIELD_SIZE)[:MMTPConstants.MSG_ID_FIELD_SIZE]
        body = (seq_field + msg_id_field).encode('ascii')

        await self._send_message(body, MMTPMessageType.START_ACK)

        # Update local state
        self.start_request_ok = True
        self.is_send_ready = True
        self.last_sequence_number = next_seq_nb - 1
        self.last_synced_seq_nb = next_seq_nb - 1

        self._log(f"Sent START-ACK msgID='{msg_id.strip()}' nextSeq={next_seq_nb}")

        if 'start_ack_sent' in self.callbacks:
            self.callbacks['start_ack_sent'](msg_id, next_seq_nb)

        return True

    async def send_start_nack(
        self,
        reason: MMTPConnectionNACKReason,
        msg_id: str = ''
    ) -> bool:
        """Send START-NACK (type 22)."""
        if not self.is_logically_connected:
            self._log("Not logically connected — cannot send START-NACK",
                      LogType.PROGRAMMER_DEBUG, LogSeverity.RED)
            return False

        msg_id_field = msg_id.ljust(MMTPConstants.MSG_ID_FIELD_SIZE)[:MMTPConstants.MSG_ID_FIELD_SIZE]
        body = (f"{int(reason):02d}" + msg_id_field).encode('ascii')
        await self._send_message(body, MMTPMessageType.START_NACK)

        self._log(f"Sent START-NACK reason={reason.name}")
        return True

    # ------------------------------------------------------------------
    # Data message (SENDER only)
    # ------------------------------------------------------------------

    async def send_data_message(self, admin_data: bytes, app_data: bytes) -> bool:
        """
        Send DATA-MSG (type 23).

        FIX: sequence number is pre-incremented (like C++) so window-full check
             uses the real next sequence number.
        FIX: window-full check uses == (exact boundary) as in C++.
        FIX: auto-sends SYNC-REQ at half-window, and schedules ackRequestTimer.
        """
        if self.session_config.data_side != SessionDataSide.SENDER:
            self._log("Not a sender — cannot send DATA-MSG",
                      LogType.PROGRAMMER_DEBUG, LogSeverity.RED)
            return False
        if not self.is_physically_connected:
            self._log("Not physically connected",
                      LogType.PROGRAMMER_DEBUG, LogSeverity.RED)
            return False
        if not self.is_logically_connected:
            self._log("Not logically connected",
                      LogType.PROGRAMMER_DEBUG, LogSeverity.RED)
            return False
        if not self.start_request_ok:
            self._log("START handshake not complete",
                      LogType.PROGRAMMER_DEBUG, LogSeverity.RED)
            return False

        # FIX: pre-increment (mirrors C++ auto nextSeqNb = ++lastSequenceNumber)
        self.last_sequence_number += 1
        next_seq_nb = self.last_sequence_number

        # FIX: window-full check uses == as in C++
        if self.last_synced_seq_nb + self.session_config.window_size == next_seq_nb:
            self.is_send_ready = False

        body = bytearray()
        body.extend(f"{next_seq_nb:08d}".encode('ascii'))
        body.extend(f"{len(admin_data):04d}".encode('ascii'))
        body.extend(f"{len(app_data):04d}".encode('ascii'))
        body.extend(admin_data)
        body.extend(app_data)

        # Note: C++ passes flush=False for DATA-MSG (batching)
        success = await self._send_message(bytes(body), MMTPMessageType.DATA_MESSAGE)

        if success:
            if self.verbose_enabled:
                self._log(f"Sent DATA-MSG seq={next_seq_nb}",
                          LogType.INFORMATIONAL, LogSeverity.GRAY)

            # FIX: at half-window send SYNC-REQ immediately (mirrors C++)
            half_window = self.session_config.window_size // 2
            if self.last_synced_seq_nb + half_window == next_seq_nb:
                # Cancel pending timer and send immediately
                if self._ack_request_timer_task and not self._ack_request_timer_task.done():
                    self._ack_request_timer_task.cancel()
                await self.send_sync_request()
            else:
                # (Re)schedule the 3 s fallback timer
                asyncio.create_task(self._schedule_ack_request(3.0))
        else:
            # Roll back sequence number on failure
            self.last_sequence_number -= 1

        return success

    # ------------------------------------------------------------------
    # SYNC-REQ  (SENDER only)
    # ------------------------------------------------------------------

    async def send_sync_request(self) -> None:
        """
        Send SYNC-REQ (type 24).  Only senders send this.
        FIX: guard against re-sending for the same sequence number.
        SYNC-REQ has NO body (8-byte frame only).
        """
        if self.last_sync_request_seq_nb == self.last_sequence_number:
            return   # already requested for this seq — do not spam
        self._sync_req_sent_at = time.monotonic()
        await self._send_message(b'', MMTPMessageType.SYNC_REQUEST)
        self.sync_request_in_progress = True
        self.last_sync_request_seq_nb = self.last_sequence_number
        if self.verbose_enabled:
            self._log(f"Sent SYNC-REQ seq={self.last_sequence_number}",
                      LogType.INFORMATIONAL, LogSeverity.GRAY)
        # Restart the ack timer
        asyncio.create_task(self._schedule_ack_request(3.0))

    # ------------------------------------------------------------------
    # Service message helpers
    # ------------------------------------------------------------------

    async def send_service_message(self, service_type: str, service_data: bytes = b'') -> None:
        """Send SRVC-MSG (type 93)."""
        stype = service_type.ljust(MMTPConstants.SERVICE_MSG_TYPE_LENGTH)\
                            [:MMTPConstants.SERVICE_MSG_TYPE_LENGTH]
        body = bytearray()
        body.extend(stype.encode('ascii'))
        body.extend(f"{len(service_data):04d}".encode('ascii'))
        body.extend(service_data)
        await self._send_message(bytes(body), MMTPMessageType.SERVICE_MESSAGE)

    async def send_ping(self) -> None:
        """Send a PING service message (latency probe)."""
        ts = str(int(datetime.now().timestamp() * 1000)).encode('ascii')
        await self.send_service_message('PING', ts)

    # ------------------------------------------------------------------
    # Incoming message dispatcher
    # ------------------------------------------------------------------

    async def _process_message(self, frame: bytes) -> bool:
        """Dispatch a fully-framed MMTP message to the appropriate handler."""
        try:
            type_bytes = frame[MMTPConstants.MESSAGE_TYPE_OFFSET:
                               MMTPConstants.MESSAGE_TYPE_OFFSET + MMTPConstants.MESSAGE_TYPE_LENGTH]
            msg_type_int = int(type_bytes.decode('ascii'))
        except (ValueError, UnicodeDecodeError):
            self._log(f"Cannot parse message type from frame {frame[:16]!r}",
                      LogType.INFRASTRUCTURE, LogSeverity.RED)
            return False

        try:
            msg_type = MMTPMessageType(msg_type_int)
        except ValueError:
            self._log(f"Unknown message type {msg_type_int}",
                      LogType.PROGRAMMER_DEBUG, LogSeverity.YELLOW)
            return False

        dispatch = self._dispatch_table
        if dispatch is None:
            # Built once per session (was rebuilt, 13 bound methods, for
            # EVERY received frame).
            dispatch = self._dispatch_table = {
                MMTPMessageType.CONNECTION_ACK:      self._handle_connection_ack,
                MMTPMessageType.CONNECTION_NACK:     self._handle_connection_nack,
                MMTPMessageType.START_REQUEST:       self._handle_start_request,
                MMTPMessageType.START_ACK:           self._handle_start_ack,
                MMTPMessageType.START_NACK:          self._handle_start_nack,
                MMTPMessageType.DATA_MESSAGE:        self._handle_data_message,
                MMTPMessageType.SYNC_REQUEST:        self._handle_sync_request,
                MMTPMessageType.SYNC_ACK:            self._handle_sync_ack,
                MMTPMessageType.DISCONNECTION_REQUEST:  self._handle_disconnection_request,
                MMTPMessageType.DISCONNECTION_ACK:      self._handle_disconnection_ack,
                MMTPMessageType.HEARTBEAT:           self._handle_heartbeat,
                MMTPMessageType.SERVICE_MESSAGE:     self._handle_service_message,
                MMTPMessageType.ERROR_INDICATOR:     self._handle_error_indicator,
            }

        handler = dispatch.get(msg_type)
        if handler:
            try:
                return await handler(frame)
            except Exception as exc:
                self._log(f"Error in handler for {msg_type.name}: {exc}",
                          LogType.INFRASTRUCTURE, LogSeverity.RED)
                return False
        else:
            self._log(f"Unhandled message type: {msg_type.name}",
                      LogType.PROGRAMMER_DEBUG, LogSeverity.YELLOW)
            return False

    # ------------------------------------------------------------------
    # Individual message handlers
    # ------------------------------------------------------------------

    async def _handle_connection_ack(self, frame: bytes) -> bool:
        """CONX-ACK (type 11)."""
        if not self.waiting_for_cnx_ack or self.session_config.side != SessionSide.CLIENT:
            self._log("Out-of-context CONX-ACK", LogType.INFRASTRUCTURE, LogSeverity.YELLOW)
            await self._send_error(ErrorIndicatorErrorType.MESSAGE_OUT_OF_CONTEXT, 0, 0)
            return True

        # Accept both old (24-byte) and new (124-byte) ack sizes
        if len(frame) not in (MMTPConstants.OLD_CNX_ACK_SIZE, MMTPConstants.NEW_CNX_ACK_SIZE):
            self._log(
                f"CONX-ACK invalid size {len(frame)} "
                f"(expected {MMTPConstants.OLD_CNX_ACK_SIZE} or {MMTPConstants.NEW_CNX_ACK_SIZE})",
                LogType.INFRASTRUCTURE, LogSeverity.YELLOW
            )
            await self.disconnect_physical_connection()
            return False

        opts_bytes = frame[MMTPConstants.MESSAGE_HEADER_LENGTH:
                           MMTPConstants.MESSAGE_HEADER_LENGTH + MMTPConstants.OPTIONS_FIELD_SIZE]
        try:
            opts_str = opts_bytes.decode('ascii')
        except UnicodeDecodeError:
            await self.disconnect_physical_connection()
            return False

        accepted_options = []
        for i, ch in enumerate(opts_str):
            if ch == '1':
                try:
                    accepted_options.append(MMTPOptions(i))
                    self.session_config.enabled_options.add(MMTPOptions(i))
                except ValueError:
                    pass

        self.waiting_for_cnx_ack = False
        self.is_logically_connected = True

        opts_names = [o.name for o in accepted_options]
        self._log(f"CONX-ACK received, options={opts_names}")
        self.events.add("info", "conx_ack", "login accepted by the hub")

        if 'logical_connection_request_ack_received' in self.callbacks:
            self.callbacks['logical_connection_request_ack_received'](accepted_options)

        return True

    async def _handle_connection_nack(self, frame: bytes) -> bool:
        """CONX-NACK (type 12)."""
        if not self.waiting_for_cnx_ack:
            self._log("Out-of-context CONX-NACK", LogType.INFRASTRUCTURE, LogSeverity.YELLOW)
            await self._send_error(ErrorIndicatorErrorType.MESSAGE_OUT_OF_CONTEXT, 0, 0)
            return True

        reason_bytes = frame[MMTPConstants.MESSAGE_HEADER_LENGTH:
                             MMTPConstants.MESSAGE_HEADER_LENGTH + MMTPConstants.REASON_FIELD_SIZE]
        try:
            reason = int(reason_bytes.decode('ascii'))
        except (ValueError, UnicodeDecodeError):
            reason = -1

        self.waiting_for_cnx_ack = False

        try:
            reason_enum = MMTPConnectionNACKReason(reason)
        except ValueError:
            reason_enum = reason

        self._log(f"CONX-NACK reason={reason_enum}", LogType.INFORMATIONAL, LogSeverity.YELLOW)
        self.events.add_reason("error", "conx_nack", "login refused", "conx_nack", reason)

        if 'logical_connection_request_nack_received' in self.callbacks:
            self.callbacks['logical_connection_request_nack_received'](reason_enum)

        return True

    async def _handle_start_request(self, frame: bytes) -> bool:
        """
        START-REQ (type 20) received.

        Per C++ / spec:
          - Validate frame size exactly = START_REQ_MSG_SIZE.
          - Reset start_request_ok to False (new start handshake).
          - Emit callback; application code is responsible for calling
            send_start_ack() or send_start_nack().
          - We do NOT auto-reply here (unlike the original Python).
        """
        if len(frame) != MMTPConstants.START_REQ_MSG_SIZE:
            self._log(
                f"START-REQ invalid size {len(frame)} (expected {MMTPConstants.START_REQ_MSG_SIZE})",
                LogType.INFRASTRUCTURE, LogSeverity.YELLOW
            )
            await self._send_error(ErrorIndicatorErrorType.A_FIELD_IS_INVALID, 1, 0)
            await self.disconnect_physical_connection()
            return False

        msg_id_bytes = frame[MMTPConstants.MESSAGE_HEADER_LENGTH:
                             MMTPConstants.MESSAGE_HEADER_LENGTH + MMTPConstants.MSG_ID_FIELD_SIZE]
        msg_id = msg_id_bytes.decode('ascii', errors='replace')

        start_with_next = (msg_id == "START WITH NEXT MESSAGE!")

        # FIX: reset start_request_ok so a new START handshake can proceed
        self.start_request_ok = False

        self._log(f"START-REQ received msgID='{msg_id.strip()}' "
                  f"startWithNext={start_with_next}")

        if 'start_request_received' in self.callbacks:
            self.callbacks['start_request_received'](msg_id, start_with_next)

        return True

    async def _handle_start_ack(self, frame: bytes) -> bool:
        """
        START-ACK (type 21) received (we are a sender who sent START-REQ).

        FIX: out-of-context guard: reject if !is_logically_connected OR start_request_ok
             (i.e. we already completed the start handshake).
        """
        if len(frame) != MMTPConstants.START_ACK_MSG_SIZE:
            self._log(
                f"START-ACK invalid size {len(frame)} (expected {MMTPConstants.START_ACK_MSG_SIZE})",
                LogType.INFRASTRUCTURE, LogSeverity.YELLOW
            )
            await self._send_error(ErrorIndicatorErrorType.A_FIELD_IS_INVALID, 1, 0)
            await self.disconnect_physical_connection()
            return False

        body = frame[MMTPConstants.MESSAGE_HEADER_LENGTH:-1]
        try:
            seq_nb = int(body[:MMTPConstants.SEQ_NB_FIELD_LENGTH].decode('ascii'))
        except (ValueError, UnicodeDecodeError):
            self._log("START-ACK: invalid seq field",
                      LogType.INFRASTRUCTURE, LogSeverity.YELLOW)
            await self.disconnect_physical_connection()
            return False

        msg_id = body[MMTPConstants.SEQ_NB_FIELD_LENGTH:
                      MMTPConstants.SEQ_NB_FIELD_LENGTH + MMTPConstants.MSG_ID_FIELD_SIZE
                      ].decode('ascii', errors='replace')

        # Validate expected msgID
        if self.expected_start_ack_msg_id and msg_id != self.expected_start_ack_msg_id:
            self._log(
                f"START-ACK msgID mismatch: got '{msg_id.strip()}' "
                f"expected '{self.expected_start_ack_msg_id.strip()}'",
                LogType.INFRASTRUCTURE, LogSeverity.YELLOW
            )
            await self.disconnect_physical_connection()
            return False

        # FIX: reject if out-of-context (not logically connected, or already acked)
        if not self.is_logically_connected or self.start_request_ok:
            self._log(f"Out-of-context START-ACK msgID='{msg_id.strip()}'",
                      LogType.INFRASTRUCTURE, LogSeverity.YELLOW)
            await self._send_error(ErrorIndicatorErrorType.MESSAGE_OUT_OF_CONTEXT, 0, 0)
            return True

        self.last_sequence_number = seq_nb - 1
        self.last_synced_seq_nb = seq_nb - 1
        self.last_msg_id = msg_id
        self.start_request_ok = True

        self._log(f"START-ACK received msgID='{msg_id.strip()}' nextSeq={seq_nb}")
        self.events.add("info", "start_ack", f"start accepted, next sequence {seq_nb}")

        if 'start_ack_received' in self.callbacks:
            self.callbacks['start_ack_received'](msg_id, seq_nb)

        return True

    async def _handle_start_nack(self, frame: bytes) -> bool:
        """START-NACK (type 22) received."""
        if len(frame) != MMTPConstants.START_NACK_MSG_SIZE:
            self._log(
                f"START-NACK invalid size {len(frame)} (expected {MMTPConstants.START_NACK_MSG_SIZE})",
                LogType.INFRASTRUCTURE, LogSeverity.YELLOW
            )
            await self._send_error(ErrorIndicatorErrorType.A_FIELD_IS_INVALID, 1, 0)
            await self.disconnect_physical_connection()
            return False

        body = frame[MMTPConstants.MESSAGE_HEADER_LENGTH:-1]
        try:
            reason = int(body[:MMTPConstants.REASON_FIELD_SIZE].decode('ascii'))
        except (ValueError, UnicodeDecodeError):
            reason = -1

        msg_id = body[MMTPConstants.REASON_FIELD_SIZE:
                      MMTPConstants.REASON_FIELD_SIZE + MMTPConstants.MSG_ID_FIELD_SIZE
                      ].decode('ascii', errors='replace')

        # Validate expected msgID
        if self.expected_start_ack_msg_id and msg_id != self.expected_start_ack_msg_id:
            self._log(
                f"START-NACK msgID mismatch: got '{msg_id.strip()}' "
                f"expected '{self.expected_start_ack_msg_id.strip()}'",
                LogType.INFRASTRUCTURE, LogSeverity.YELLOW
            )
            await self.disconnect_physical_connection()
            return False

        if self.start_request_ok:
            self._log("Out-of-context START-NACK", LogType.INFRASTRUCTURE, LogSeverity.YELLOW)
            await self._send_error(ErrorIndicatorErrorType.MESSAGE_OUT_OF_CONTEXT, 0, 0)
            return True

        try:
            reason_enum = MMTPConnectionNACKReason(reason)
        except ValueError:
            reason_enum = reason

        self._log(f"START-NACK received reason={reason_enum} msgID='{msg_id.strip()}'",
                  LogType.INFORMATIONAL, LogSeverity.YELLOW)
        self.events.add_reason("error", "start_nack", "start refused", "start_nack", reason)

        if 'start_nack_received' in self.callbacks:
            self.callbacks['start_nack_received'](msg_id, reason_enum)

        return True

    def _fast_data_message(self, frame: bytes) -> bool:
        """Synchronous DATA-MSG happy path (see _process_buffer).

        Mirrors _handle_data_message check-for-check. Returns True only when
        the frame was fully handled here. Returns False -- with NO side
        effects -- whenever any check fails, so the caller falls back to the
        full handler, which owns all error reporting.
        """
        if (not self.is_logically_connected
                or self.session_config.data_side != SessionDataSide.RECEIVER
                or not self.start_request_ok):
            return False
        if len(frame) < 24:                       # header(7) + 16 fixed body bytes + ETX
            return False
        try:
            seq_nb = int(frame[7:15])
            admin_len = int(frame[15:19])
            app_len = int(frame[19:23])
        except ValueError:
            return False
        if (admin_len > MMTPConstants.ADMIN_DATA_MAX_LENGTH
                or app_len > MMTPConstants.APP_DATA_MAX_LENGTH
                or len(frame) != MMTPConstants.DATA_MSG_PROTOCOL_LENGTH + admin_len + app_len
                or seq_nb != self.last_sequence_number + 1):
            return False
        admin_start = 23
        app_start = admin_start + admin_len
        admin_data = frame[admin_start:app_start]
        app_data = frame[app_start:app_start + app_len]

        self.last_sequence_number += 1
        if admin_len >= MMTPConstants.MSG_ID_FIELD_SIZE + 2:
            msg_id_bytes = admin_data[2: 2 + MMTPConstants.MSG_ID_FIELD_SIZE]
            self.last_msg_id = msg_id_bytes.decode('ascii', errors='replace')
        else:
            msg_id_bytes = b''
            self.last_msg_id = MMTPConstants.FILLER_CHAR * MMTPConstants.MSG_ID_FIELD_SIZE
        if self.verbose_enabled:
            self._log(f"DATA-MSG seq={seq_nb} admin_len={admin_len} app_len={app_len}",
                      LogType.INFORMATIONAL, LogSeverity.GRAY)
        cb = self.callbacks.get('data_msg_received')
        if cb is not None:
            try:
                cb(admin_data, app_data, msg_id_bytes, app_data.decode('ascii', errors='replace'))
            except Exception as exc:
                # Same as _process_message's handler guard: logged, not raised.
                self._log(f"Error in handler for DATA_MESSAGE: {exc}",
                          LogType.INFRASTRUCTURE, LogSeverity.RED)
        return True

    async def _handle_data_message(self, frame: bytes) -> bool:
        """
        DATA-MSG (type 23) received (we are a RECEIVER).

        FIX: out-of-context check includes !start_request_ok.
        FIX: strict sequence number check — if seq != lastSeq+1, send a new
             START-REQ rather than silently deduplicating (mirrors C++).
        FIX: update last_msg_id from admin data (for SYNC-ACK).
        """
        if (not self.is_logically_connected
                or self.session_config.data_side != SessionDataSide.RECEIVER
                or not self.start_request_ok):
            self._log("Out-of-context DATA-MSG", LogType.INFRASTRUCTURE, LogSeverity.YELLOW)
            await self._send_error(ErrorIndicatorErrorType.MESSAGE_OUT_OF_CONTEXT, 0, 0)
            return True

        body = frame[MMTPConstants.MESSAGE_HEADER_LENGTH:-1]

        if len(body) < 16:
            self._log("DATA-MSG body too short", LogType.INFRASTRUCTURE, LogSeverity.RED)
            await self._send_error(ErrorIndicatorErrorType.A_FIELD_IS_INVALID, 3, 0)
            await self.disconnect_physical_connection()
            return False

        try:
            seq_nb = int(body[0:8].decode('ascii'))
            admin_len = int(body[8:12].decode('ascii'))
            app_len = int(body[12:16].decode('ascii'))
        except (ValueError, UnicodeDecodeError) as exc:
            self._log(f"DATA-MSG: cannot parse header fields: {exc}",
                      LogType.INFRASTRUCTURE, LogSeverity.RED)
            await self._send_error(ErrorIndicatorErrorType.A_FIELD_IS_INVALID, 3, 0)
            await self.disconnect_physical_connection()
            return False

        if admin_len > MMTPConstants.ADMIN_DATA_MAX_LENGTH:
            self._log(f"DATA-MSG: admin_len {admin_len} exceeds max {MMTPConstants.ADMIN_DATA_MAX_LENGTH}",
                      LogType.INFRASTRUCTURE, LogSeverity.RED)
            await self._send_error(ErrorIndicatorErrorType.A_FIELD_IS_INVALID, 4, 0)
            await self.disconnect_physical_connection()
            return False

        if app_len > MMTPConstants.APP_DATA_MAX_LENGTH:
            self._log(f"DATA-MSG: app_len {app_len} exceeds max {MMTPConstants.APP_DATA_MAX_LENGTH}",
                      LogType.INFRASTRUCTURE, LogSeverity.RED)
            await self._send_error(ErrorIndicatorErrorType.A_FIELD_IS_INVALID, 5, 0)
            await self.disconnect_physical_connection()
            return False

        expected_total = MMTPConstants.DATA_MSG_PROTOCOL_LENGTH + admin_len + app_len
        if len(frame) != expected_total:
            self._log(
                f"DATA-MSG: frame length {len(frame)} != expected {expected_total}",
                LogType.INFRASTRUCTURE, LogSeverity.RED
            )
            await self._send_error(ErrorIndicatorErrorType.A_FIELD_IS_INVALID, 5, 0)
            await self.disconnect_physical_connection()
            return False

        # FIX: strict sequence check (C++ behaviour)
        if seq_nb != self.last_sequence_number + 1:
            self._log(
                f"DATA-MSG seq mismatch: expected {self.last_sequence_number + 1} "
                f"got {seq_nb} — sending START-REQ",
                LogType.OPERATIONAL, LogSeverity.YELLOW
            )
            await self.send_start_request(self.last_msg_id)
            return False

        admin_data = body[16: 16 + admin_len]
        app_data = body[16 + admin_len: 16 + admin_len + app_len]

        self.last_sequence_number += 1

        # Extract msgID from admin data (offset 2, length 24) and cache it
        if len(admin_data) >= MMTPConstants.MSG_ID_FIELD_SIZE + 2:
            msg_id_bytes = admin_data[2: 2 + MMTPConstants.MSG_ID_FIELD_SIZE]
            self.last_msg_id = msg_id_bytes.decode('ascii', errors='replace')
        else:
            msg_id_bytes = b''
            self.last_msg_id = MMTPConstants.FILLER_CHAR * MMTPConstants.MSG_ID_FIELD_SIZE

        if self.verbose_enabled:
            self._log(f"DATA-MSG seq={seq_nb} admin_len={admin_len} app_len={app_len}",
                      LogType.INFORMATIONAL, LogSeverity.GRAY)

        try:
            app_data_str = app_data.decode('ascii', errors='replace')
        except Exception:
            app_data_str = repr(app_data)

        if 'data_msg_received' in self.callbacks:
            self.callbacks['data_msg_received'](
                admin_data, app_data, bytes(msg_id_bytes), app_data_str
            )

        return True

    async def _handle_sync_request(self, frame: bytes) -> bool:
        """
        SYNC-REQ (type 24) received.

        FIX: only RECEIVERS handle SYNC-REQ (C++: dataSide == Receiver).
        FIX: SYNC-REQ has NO body — the 8-byte frame is the entire message.
             Do NOT try to parse a sequence number from it.
        """
        if self.session_config.data_side != SessionDataSide.RECEIVER:
            self._log("Out-of-context SYNC-REQ (not a receiver)",
                      LogType.OPERATIONAL, LogSeverity.YELLOW)
            await self._send_error(ErrorIndicatorErrorType.MESSAGE_OUT_OF_CONTEXT, 0, 0)
            await self.disconnect_physical_connection()
            return False

        # Respond with SYNC-ACK
        t0 = time.monotonic()
        self.sync_req_received += 1
        await self._send_sync_ack()
        dt = (time.monotonic() - t0) * 1000.0
        if dt > self.sync_reply_max_ms:
            self.sync_reply_max_ms = dt
        return True

    async def _send_sync_ack(self) -> None:
        """
        Send SYNC-ACK (type 25).
        Body: lastSeq(8) + lastMsgID(24) = 32 bytes  → frame = 40 bytes.
        FIX: was using SEQ_NB_FIELD_LENGTH (8) for msgID padding instead of MSG_ID_FIELD_SIZE (24).
        """
        seq_field = f"{self.last_sequence_number:08d}"
        msg_id_field = self.last_msg_id.ljust(MMTPConstants.MSG_ID_FIELD_SIZE)\
                                        [:MMTPConstants.MSG_ID_FIELD_SIZE]
        body = (seq_field + msg_id_field).encode('ascii')
        await self._send_message(body, MMTPMessageType.SYNC_ACK)

        if self.verbose_enabled:
            self._log(f"Sent SYNC-ACK seq={self.last_sequence_number} "
                      f"msgID='{self.last_msg_id.strip()}'",
                      LogType.INFORMATIONAL, LogSeverity.GRAY)

    async def _handle_sync_ack(self, frame: bytes) -> bool:
        """
        SYNC-ACK (type 25) received (we are a SENDER, we sent SYNC-REQ).

        FIX: the body of SYNC-ACK is the RECEIVER'S last good sequence number.
             last_synced_seq_nb = receivedSequenceNumber  (not hub_next_seq - 1).
        FIX: window re-opens when lastSynced + windowSize > lastSeq (not always).
        FIX: auto-send another SYNC-REQ if still at half-window (C++ behaviour).
        """
        if self.faults.take('drop_sync_ack'):
            self.events.add("fault", "fault", "fault drop_sync_ack fired: SYNC-ACK ignored")
            return True
        self.sync_request_in_progress = False
        if self._sync_req_sent_at:
            rtt = (time.monotonic() - self._sync_req_sent_at) * 1000.0
            self._sync_req_sent_at = 0.0
            self.sync_rtt_last_ms = rtt
            self.sync_rtt_sum_ms += rtt
            self.sync_rtt_count += 1
            self.sync_rtt_samples.append(rtt)
            if rtt > self.sync_rtt_max_ms:
                self.sync_rtt_max_ms = rtt

        # Validate size (accept both old and new format based on client version)
        expected_size = MMTPConstants.SYNC_ACK_MSG_SIZE
        if len(frame) != expected_size:
            self._log(
                f"SYNC-ACK invalid size {len(frame)} (expected {expected_size})",
                LogType.INFRASTRUCTURE, LogSeverity.YELLOW
            )
            await self._send_error(ErrorIndicatorErrorType.A_FIELD_IS_INVALID, 1, 0)
            return False

        body = frame[MMTPConstants.MESSAGE_HEADER_LENGTH:-1]
        try:
            received_seq = int(body[:MMTPConstants.SEQ_NB_FIELD_LENGTH].decode('ascii'))
        except (ValueError, UnicodeDecodeError):
            self._log("SYNC-ACK: invalid seq field", LogType.INFRASTRUCTURE, LogSeverity.YELLOW)
            await self._send_error(ErrorIndicatorErrorType.A_FIELD_IS_INVALID, 3, 0)
            return False

        # Extract msgID if present
        sync_ack_msg_id = b''
        if len(body) >= MMTPConstants.SEQ_NB_FIELD_LENGTH + MMTPConstants.MSG_ID_FIELD_SIZE:
            sync_ack_msg_id = body[MMTPConstants.SEQ_NB_FIELD_LENGTH:
                                   MMTPConstants.SEQ_NB_FIELD_LENGTH + MMTPConstants.MSG_ID_FIELD_SIZE]

        # FIX: update last_synced_seq_nb to the receiver's confirmed sequence
        self.last_synced_seq_nb = received_seq

        # Re-open window if there is now room
        if self.last_synced_seq_nb + self.session_config.window_size > self.last_sequence_number:
            self.is_send_ready = True

        # FIX: if still at half-window, send another SYNC-REQ (mirrors C++)
        half_window = self.session_config.window_size // 2
        if self.last_synced_seq_nb + half_window == self.last_sequence_number:
            await self.send_sync_request()

        if self.verbose_enabled:
            self._log(f"SYNC-ACK received seq={received_seq} "
                      f"msgID='{sync_ack_msg_id.decode('ascii', errors='replace').strip()}'",
                      LogType.INFORMATIONAL, LogSeverity.GRAY)

        if 'sync_ack_received' in self.callbacks:
            self.callbacks['sync_ack_received'](sync_ack_msg_id)

        return True

    async def _handle_disconnection_request(self, frame: bytes) -> bool:
        """
        DCNX-REQ (type 13) received.

        FIX: pass the received sequence number to send_disconnection_ack
             (not self.last_sequence_number).
        """
        if len(frame) != MMTPConstants.DISCONNECTION_REQUEST_MSG_SIZE:
            self._log(
                f"DCNX-REQ invalid size {len(frame)} "
                f"(expected {MMTPConstants.DISCONNECTION_REQUEST_MSG_SIZE})",
                LogType.INFRASTRUCTURE, LogSeverity.YELLOW
            )
            await self._send_error(ErrorIndicatorErrorType.A_FIELD_IS_INVALID, 1, 0)
            await self.disconnect_physical_connection()
            return False

        body = frame[MMTPConstants.MESSAGE_HEADER_LENGTH:-1]
        try:
            reason = int(body[:MMTPConstants.REASON_FIELD_SIZE].decode('ascii'))
            received_seq = int(body[MMTPConstants.REASON_FIELD_SIZE:
                                    MMTPConstants.REASON_FIELD_SIZE + MMTPConstants.SEQ_NB_FIELD_LENGTH
                                    ].decode('ascii'))
        except (ValueError, UnicodeDecodeError):
            self._log("DCNX-REQ: invalid field(s)", LogType.INFRASTRUCTURE, LogSeverity.YELLOW)
            await self._send_error(ErrorIndicatorErrorType.A_FIELD_IS_INVALID, 3, 0)
            await self.disconnect_physical_connection()
            return False

        try:
            reason_enum = MMTPDisconnectionReason(reason)
        except ValueError:
            reason_enum = reason

        self._log(f"DCNX-REQ received reason={reason_enum} seq={received_seq}",
                  LogType.INFORMATIONAL, LogSeverity.YELLOW)

        self.events.add_reason("warn", "dcnx", "hub requested disconnection", "dcnx", reason)
        # Emit callback BEFORE sending ACK (application may inspect state)
        if 'disconnection_request_received' in self.callbacks:
            self.callbacks['disconnection_request_received'](reason_enum, received_seq)
        else:
            # Auto-ack if no callback registered
            await self.send_disconnection_ack(received_seq)

        return True

    async def _handle_disconnection_ack(self, frame: bytes) -> bool:
        """DCNX-ACK (type 14) received."""
        if not self.waiting_for_disconnection_ack:
            self._log("Out-of-context DCNX-ACK", LogType.INFRASTRUCTURE, LogSeverity.YELLOW)
            await self._send_error(ErrorIndicatorErrorType.MESSAGE_OUT_OF_CONTEXT, 0, 0)
            return True

        self.waiting_for_disconnection_ack = False

        self._log("DCNX-ACK received")

        if 'disconnection_ack_received' in self.callbacks:
            self.callbacks['disconnection_ack_received']()

        if not self.session_config.wait_for_disconnection_ack:
            return True

        await self._reset_logical_state()
        await self.disconnect_physical_connection()
        return True

    async def _handle_heartbeat(self, frame: bytes) -> bool:
        """PRSC-MSG (type 99) — no response required."""
        if self.verbose_enabled:
            self._log("Heartbeat received", LogType.INFORMATIONAL, LogSeverity.GRAY)
        return True

    async def _handle_service_message(self, frame: bytes) -> bool:
        """
        SRVC-MSG (type 93) received.

        FIX: PING must be answered with PONG (mandatory per spec §5.14).
        FIX: validate service data length field.
        """
        body = frame[MMTPConstants.MESSAGE_HEADER_LENGTH:-1]
        if len(body) < MMTPConstants.SERVICE_MSG_TYPE_LENGTH + 4:
            self._log("SRVC-MSG too short", LogType.PROGRAMMER_DEBUG, LogSeverity.YELLOW)
            return False

        service_type = body[:MMTPConstants.SERVICE_MSG_TYPE_LENGTH].decode('ascii', errors='replace').strip()
        try:
            data_len = int(body[MMTPConstants.SERVICE_MSG_TYPE_LENGTH:
                                MMTPConstants.SERVICE_MSG_TYPE_LENGTH + 4].decode('ascii'))
        except (ValueError, UnicodeDecodeError):
            self._log("SRVC-MSG invalid data length", LogType.PROGRAMMER_DEBUG, LogSeverity.YELLOW)
            await self._send_error(ErrorIndicatorErrorType.A_FIELD_IS_INVALID, 1, 0)
            return False

        service_data = body[MMTPConstants.SERVICE_MSG_TYPE_LENGTH + 4:
                            MMTPConstants.SERVICE_MSG_TYPE_LENGTH + 4 + data_len]

        if service_type == 'PING':
            # Mandatory: reply with PONG using the same data
            if self.verbose_enabled:
                self._log("PING received — sending PONG", LogType.INFORMATIONAL, LogSeverity.GRAY)
            await self.send_service_message('PONG', service_data)

        elif service_type == 'PONG':
            # Calculate round-trip latency
            try:
                sent_ts = int(service_data.decode('ascii'))
                now_ts = int(datetime.now().timestamp() * 1000)
                latency_ms = (now_ts - sent_ts) // 2
                self._log(f"PONG received — latency {latency_ms} ms",
                          LogType.INFORMATIONAL, LogSeverity.GRAY)
                if 'ping_feedback_received' in self.callbacks:
                    self.callbacks['ping_feedback_received'](latency_ms)
            except (ValueError, UnicodeDecodeError):
                pass

        else:
            self._log(f"Unhandled service message type: '{service_type}'",
                      LogType.PROGRAMMER_DEBUG, LogSeverity.YELLOW)

        if 'service_message_received' in self.callbacks:
            self.callbacks['service_message_received'](service_type, service_data)

        return True

    async def _handle_error_indicator(self, frame: bytes) -> bool:
        """
        ERR-IND (type 90) received.

        FIX: Per C++ an ERR-IND is logged but does NOT unconditionally disconnect.
             Application code can decide what to do via the callback.
        """
        body = frame[MMTPConstants.MESSAGE_HEADER_LENGTH:-1]
        try:
            error_code = int(body[:2].decode('ascii')) if len(body) >= 2 else -1
            sub_error = int(body[2:4].decode('ascii')) if len(body) >= 4 else -1
        except (ValueError, UnicodeDecodeError):
            error_code = -1
            sub_error = -1

        self._log(
            f"ERR-IND received: code={error_code} sub={sub_error}",
            LogType.INFRASTRUCTURE, LogSeverity.YELLOW
        )

        if error_code >= 0:
            self.events.add_reason("warn", "err_ind", "hub reported an error", "err_ind", error_code)
            if error_code == 3 and sub_error >= 0:
                import explain as _ex
                sr = _ex.explain_sub(sub_error)
                if sr:
                    self.events.add("warn", "err_ind", f"InvalidField sub {sub_error}: {sr['name']} - {sr['meaning']}", sub_error, sr["name"], sr["hint"])
        if 'error_indicator_received' in self.callbacks:
            self.callbacks['error_indicator_received'](error_code, sub_error, frame)

        return True

    # ------------------------------------------------------------------
    # Utility / status
    # ------------------------------------------------------------------

    @property
    def allowed_next_batch_size(self) -> int:
        """Number of messages that can be sent without hitting the window limit."""
        room = self.last_synced_seq_nb + self.session_config.window_size - self.last_sequence_number
        return max(0, room)

    async def send_data_messages_batch(self, orders: list) -> list:
        """
        Send N orders in ONE write+drain cycle.
        orders = list of (admin_data: bytes, app_data: bytes)
        Returns list of bool (success per order).

        FIX-2: Uses EXACTLY the same body/frame format as send_data_message():
          body  = seq_nb(8 ASCII) | admin_len(4 ASCII) | app_len(4 ASCII) | admin | app
          frame = STX | msg_size(4 ASCII) | msg_type(2 ASCII) | body | ETX
        Also includes the same half-window SYNC-REQ logic.
        Previous version used raw binary integers — completely wrong format.
        """
        if self.session_config.data_side != SessionDataSide.SENDER:
            return [False] * len(orders)
        if not (self.is_physically_connected and self.is_logically_connected
                and self.start_request_ok and self.writer):
            return [False] * len(orders)

        results        = []
        frames_to_write = []
        sync_req_needed = False
        if self.faults.take('skip_seq'):
            self.last_sequence_number += 1
            self.events.add("fault", "fault", f"fault skip_seq fired: the batch starts at sequence {self.last_sequence_number + 1} (gap)")
        last_sent_seq   = self.last_sequence_number  # track for ack timer

        for admin_data, app_data in orders:
            # Pre-increment then check window — EXACT mirror of send_data_message
            self.last_sequence_number += 1
            next_seq_nb = self.last_sequence_number

            # ── BUG FIX (2026-07): off-by-one at the window boundary ────────
            # A window of size W means sequence numbers up to and including
            # last_synced_seq_nb + W may be outstanding — W of them, in total.
            # The old check (`== boundary`) treated reaching that exact,
            # legitimately-sendable boundary value as "already full" and
            # rolled it back, one message short of what allowed_next_batch_size
            # (this class's own property, a few lines below) promises callers
            # via room = boundary - last_sequence_number. That mismatch meant
            # the OUTER clamp in main.py's send_batch_orders always sized a
            # batch one message too large for what THIS loop would actually
            # accept — so the last message of literally every window-
            # constrained batch was deterministically dropped and had to be
            # retried under a brand-new order ID. That's exactly why the
            # same handful of order IDs (e.g. #200/#400/#700/#900) went
            # missing on every large file, replaced by new IDs past the end
            # of the file (#1001+) once the frontend started retrying them.
            # Only reject when actually exceeding the window, not upon
            # reaching its last legitimate slot.
            if next_seq_nb > self.last_synced_seq_nb + self.session_config.window_size:
                # Window full — roll back and stop; hub SYNC-ACK will unblock
                self.last_sequence_number -= 1
                results.append(False)
                break  # stop entire batch; remaining orders wait for next window

            # Body: EXACT same ASCII format as send_data_message
            body = bytearray()
            body.extend(f"{next_seq_nb:08d}".encode("ascii"))
            body.extend(f"{len(admin_data):04d}".encode("ascii"))
            body.extend(f"{len(app_data):04d}".encode("ascii"))
            body.extend(admin_data)
            body.extend(app_data)

            # Frame: EXACT same format as _send_message
            msg_size = MMTPConstants.MESSAGE_FRAMING_OVERHEAD + len(body)
            frame = bytearray()
            frame.append(MMTPConstants.STX)
            frame.extend(f"{msg_size:04d}".encode("ascii"))
            frame.extend(f"{int(MMTPMessageType.DATA_MESSAGE):02d}".encode("ascii"))
            frame.extend(body)
            frame.append(MMTPConstants.ETX)

            frames_to_write.append(bytes(frame))
            results.append(True)
            last_sent_seq = next_seq_nb

            # Half-window SYNC-REQ check — EXACT mirror of send_data_message
            half_window = self.session_config.window_size // 2
            if self.last_synced_seq_nb + half_window == next_seq_nb:
                sync_req_needed = True

        # Pad False for orders that were not attempted
        while len(results) < len(orders):
            results.append(False)

        if not frames_to_write:
            return results

        if self.faults.pending:
            frames_to_write = self._apply_frame_faults(frames_to_write)

        try:
            async with self._write_lock:
                for frame in frames_to_write:
                    self.writer.write(frame)
                await self.writer.drain()  # ONE drain for ALL frames
            self.last_wire_ns = time.perf_counter_ns()
        except Exception as exc:
            self._log(f"Batch send failed: {exc}", LogType.INFRASTRUCTURE, LogSeverity.RED)
            # Every result is reported False, so the sequence numbers this batch took must be given back; otherwise the
            # counter drifts ahead of what the hub ever saw and the next START/SYNC exchange sees a phantom gap.
            self.last_sequence_number -= len(frames_to_write)
            await self.disconnect_physical_connection()
            return [False] * len(orders)

        if self.verbose_enabled:
            self._log(f"Batch sent {len(frames_to_write)} DATA-MSGs "
                      f"seq {last_sent_seq - len(frames_to_write) + 1}..{last_sent_seq}",
                      LogType.INFORMATIONAL, LogSeverity.GRAY)

        # SYNC-REQ / ack-request timer — exact mirror of send_data_message
        if sync_req_needed:
            if self._ack_request_timer_task and not self._ack_request_timer_task.done():
                self._ack_request_timer_task.cancel()
            await self.send_sync_request()
        else:
            # _schedule_ack_request is the correct class method (not _ack_request_timer)
            asyncio.create_task(self._schedule_ack_request(3.0))

        return results

    def _apply_frame_faults(self, frames: list) -> list:
        """Corrupt the batch about to be written (one-shot faults armed through self.faults)."""
        if self.faults.take('bad_field'):
            f = bytearray(frames[0])
            f[19:23] = b'9999'          # app length field of the first DATA-MSG
            frames[0] = bytes(f)
            self.events.add("fault", "fault", "fault bad_field fired: invalid app length in the first message")
        if self.faults.take('dup_seq'):
            frames = [frames[0]] + frames
            self.events.add("fault", "fault", "fault dup_seq fired: first message sent twice")
        if self.faults.take('bad_etx'):
            f = bytearray(frames[-1])
            f[-1] = 0x04
            frames[-1] = bytes(f)
            self.events.add("fault", "fault", "fault bad_etx fired: wrong end byte on the last message")
        return frames

    def get_stats(self) -> dict:
        return {
            'is_physically_connected': self.is_physically_connected,
            'is_logically_connected': self.is_logically_connected,
            'is_send_ready': self.is_send_ready,
            'last_sequence_number': self.last_sequence_number,
            'last_synced_seq_nb': self.last_synced_seq_nb,
            'allowed_next_batch_size': self.allowed_next_batch_size,
            'start_request_ok': self.start_request_ok,
        }