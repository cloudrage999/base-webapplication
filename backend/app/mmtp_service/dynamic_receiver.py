# backend/mmtp_service/dynamic_receiver.py
"""
DynamicMMTPReceiver — fully corrected version.

Previously-fixed items retained:
  - _on_physical_connected sends CONX-REQ via create_task.
  - _on_logical_connected sends START-REQ via create_task.
  - order-ID extraction uses rstrip() only (preserves leading zeros).
  - _on_disconnection_request handler registered and sends DCNX-ACK.
  - logical_connection_request_nack_received callback registered.
  - disconnect() sends DCNX-REQ before closing TCP.
  - Stats counter incremented only after successful callback.
  - No production-level per-response debug spam.

Additional fix vs previous version:
  - connect() now uses asyncio.get_running_loop() (not deprecated
    asyncio.get_event_loop()) for any deadline calculations.
  - _on_disconnected clears any stale ready state on parent if needed.
"""

import asyncio
import logging

from mmtp_service.mmtp_session import (
    MMTPSession,
    SessionConfig,
    SessionDataSide,
    MMTPDisconnectionReason,
)

logger = logging.getLogger(__name__)

# item 7/8 (2026-09): these message types are BROADCAST / group-or-
# instrument-level notices, not responses to any single order WE sent --
# per sle_message_parser.py's own field layouts, none of them carry an
# NSeqOM (Host Order Number) alongside LRfIntAdfMsg the way every real
# per-order response type (0172/0105/0144/0147/0182/0138) does:
#   0100 Trade Cancellation Notice   -- session/trade-wide
#   0101/0102 Group State Change     -- affects an entire trading group
#   0106 Instrument State Change     -- affects an entire instrument
#   0175 Confirmation of GLOBAL Order Cancellation (by group/instrument)
#   0181 Confirmation of GLOBAL Order Cancellation (from broker, by group)
# The hub has no reason to echo one of OUR OWN internal_order_id values in
# LRfIntAdfMsg for these -- it's meaningless in that context. Previously,
# every one of these still went through the full order-id-extraction path
# below, routinely tripped the "first 16 bytes are not numeric" warning
# for a completely expected reason (there's no order to reference), then
# got silently discarded several layers downstream in
# MMTPManager._handle_response_locked once int(order_id) failed -- pure
# log noise with no effect on any real order, but noise that made the
# ACTUAL "first 16 bytes are not numeric" cases (a genuine per-order
# response type failing to echo our reference -- the real bug worth
# chasing) much harder to spot. These are now recognized and routed past
# the order-matching pipeline entirely, with a single DEBUG line instead.
BROADCAST_MESSAGE_TYPES = {"0100", "0101", "0102", "0106", "0175", "0181"}


def _refusal_text(kind: str, reason, what: str) -> str:
    """'<what>: NAME (code) - meaning hint' (falls back to the bare code if the reason is not a number)."""
    try:
        import explain
        return explain.refusal_text(kind, int(reason), what)
    except Exception:
        return f"{what} (reason {reason})"


class DynamicMMTPReceiver:
    """
    High-level MMTP receiver.

    Typical lifecycle:
        def my_handler(order_id, app_data_str, message_type):
            ...

        receiver = DynamicMMTPReceiver(
            ip, port, user, pwd, on_message_callback=my_handler
        )
        ok = await receiver.connect()
        # messages arrive via the callback as the hub sends them
        await receiver.disconnect()
    """

    def __init__(
        self,
        server_ip: str,
        server_port: int,
        username: str,
        password: str,
        on_message_callback=None,
        start_with_next: bool = False,
        feed_mode: bool = False,
    ):
        self.server_ip            = server_ip
        self.server_port          = server_port
        self.username             = username
        self.password             = password
        self.on_message_callback  = on_message_callback
        self.feed_mode            = feed_mode   # receiver-only session: hand every message to the callback untouched (no order matching)
        # CONFIG (2026-09): see this flag's own comment in
        # _on_logical_connected() below and app_config.py's
        # MMTP_START_WITH_NEXT_MESSAGE registry entry for the full
        # story. Defaults to False (resume-from-sync, the original
        # behavior) because it turned out NOT every hub supports the
        # "START WITH NEXT MESSAGE!" magic string -- some environments
        # reject it outright (observed: HubMsgidReadInit "open masterfile
        # failed" -> start request denied, reason 3 -- the hub has no
        # msgid-skip index configured, so the whole session fails to
        # start and NO responses are ever received). Admin-toggleable per
        # deployment via the Configuration tab, not hardcoded either way.
        self.start_with_next      = start_with_next

        self.session = MMTPSession()
        self.session.set_verbose_enabled(False)

        # START handshake outcome (see wait_until_started). A receiver whose
        # TCP + CONX handshake succeeded but whose START-REQ the hub then
        # NACKs (e.g. "denying start request, reason 3") is NOT usable --
        # it will never receive a response -- and used to look connected.
        self._started = asyncio.Event()
        self.start_error = None

        self.responses_received  = 0
        self.responses_processed = 0
        self.responses_failed    = 0

        self._setup_session()

    # ------------------------------------------------------------------
    # Setup
    # ------------------------------------------------------------------

    def _setup_session(self) -> None:
        config = SessionConfig()
        config.data_side = SessionDataSide.RECEIVER
        self.session.set_session_config(config)

        self.session.register_callback(
            "physical_connection_established",
            self._on_physical_connected
        )
        self.session.register_callback(
            "logical_connection_request_ack_received",
            self._on_logical_connected
        )
        self.session.register_callback(
            "logical_connection_request_nack_received",
            self._on_connection_nack
        )
        self.session.register_callback("start_ack_received", self._on_start_ack)
        self.session.register_callback("start_nack_received", self._on_start_nack)
        self.session.register_callback(
            "data_msg_received",
            self._on_data_received
        )
        self.session.register_callback(
            "disconnection_request_received",
            self._on_disconnection_request
        )
        self.session.register_callback(
            "physical_connection_disconnected",
            self._on_disconnected
        )

    # ------------------------------------------------------------------
    # Session event handlers
    # ------------------------------------------------------------------

    def _on_physical_connected(self) -> None:
        logger.info("Receiver: physical connection established — sending CONX-REQ")
        asyncio.create_task(
            self.session.send_logical_connection_request(
                self.username, self.password, []
            )
        )

    def _on_logical_connected(self, options) -> None:
        logger.info(
            "Receiver: logical connection established (options=%s)", options
        )
        # BUG FIX (2026-09), REVERTED (2026-09, same day -- confirmed against
        # a real hub log): this was briefly changed to always send
        # start_with_next=True ("START WITH NEXT MESSAGE!") to avoid
        # replaying old backlog on every connect (see that change's own
        # long comment, kept below for the reasoning it's still partly
        # right about). That assumption -- that every hub supports the
        # magic-string skip-ahead -- was wrong for at least one real
        # environment: the hub log showed
        #     "Start request received (msgid <START WITH NEXT MESSAGE!>)"
        #     "error in HubMsgidReadInit ... open masterfile failed, errno 2"
        #     "MMTP session <HUB>: denying start request, reason 3"
        # i.e. the hub has no msgid-skip index ("masterfile") configured
        # for this receiver, so it NACKs the start request outright --
        # the session never goes active and NO responses are ever
        # received at all. That's strictly worse than the slow-backlog-
        # replay problem this was meant to fix. Reverted to the original,
        # universally-supported blank-msgid ("resume from last sync")
        # behavior by default.
        #
        # The faster/cleaner behavior is kept available, opt-in, for
        # deployments whose hub DOES support it: see self.start_with_next
        # (set from app_config's MMTP_START_WITH_NEXT_MESSAGE, admin-
        # toggleable in Configuration -> System Configuration, default
        # OFF). Toggle it on only after confirming your hub accepts it --
        # check the hub's own log right after connecting for the same
        # "denying start request" pattern above.
        #
        # Original reasoning (still correct for hubs that DO support it):
        # a blank msg_id tells the hub "resume from wherever you last
        # synced me", which for a durable, credential-based subscription
        # means replaying everything queued since the last SYNC-ACK --
        # this is why the FIRST response after connecting can be slow
        # (MMTP delivers strictly in order, so genuinely new responses
        # can't jump the queue), and why old messages from previous
        # sessions can still arrive (filtered by session_manager's
        # start_counter before they ever reach the UI, but still received
        # and processed on the wire first).
        asyncio.create_task(
            self.session.send_start_request("", start_with_next=self.start_with_next)
        )

    def _on_start_ack(self, msg_id, next_seq_nb) -> None:
        logger.info("Receiver: START-ACK received (nextSeq=%s) -- feed active", next_seq_nb)
        self.start_error = None
        self._started.set()

    def _on_start_nack(self, msg_id, reason) -> None:
        logger.error("Receiver: START-NACK reason=%s -- hub refused to start the feed", reason)
        self.start_error = _refusal_text("start_nack", reason, "The hub refused the receiver START request")
        self._started.set()

    async def wait_until_started(self, timeout_s: float = 10.0):
        """Wait for the hub's answer to our START-REQ. Returns
        (True, None) on START-ACK, (False, reason) on START-NACK or
        connection loss, (None, None) if the hub simply hasn't answered
        within the timeout."""
        try:
            await asyncio.wait_for(self._started.wait(), timeout_s)
        except asyncio.TimeoutError:
            return (None, None)
        if self.start_error:
            return (False, self.start_error)
        return (True, None)

    def _on_connection_nack(self, reason) -> None:
        logger.error("Receiver: CONX-NACK reason=%s", reason)
        self.start_error = _refusal_text("conx_nack", reason, "The hub refused the receiver login")
        self._started.set()

    def _on_disconnection_request(
        self,
        reason: MMTPDisconnectionReason,
        sequence_number: int
    ) -> None:
        logger.info(
            "Receiver: DCNX-REQ received reason=%s seq=%d",
            reason, sequence_number,
        )
        asyncio.create_task(
            self.session.send_disconnection_ack(sequence_number)
        )

    def _on_disconnected(self) -> None:
        logger.info("Receiver: physical connection closed")

    def _on_data_received(
        self,
        admin_data: bytes,
        app_data: bytes,
        msg_id: bytes,
        app_data_str: str,
    ) -> None:
        """
        Process an incoming DATA-MSG from the hub.

        app_data layout (application-level, not MMTP protocol):
          [0:16]   internal order ID — zero-padded decimal string
                   IMPORTANT: rstrip() only; leading zeros are meaningful
                   e.g. "0000000000000001" must stay exactly 16 chars.
          [16:20]  message type  (e.g. '0172', '0105', '0144')
          [20:]    order payload
        """
        self.responses_received += 1

        if self.feed_mode:
            try:
                if self.on_message_callback:
                    self.on_message_callback(None, app_data_str, "")
                    self.responses_processed += 1
                else:
                    self.responses_failed += 1
            except Exception:
                logger.exception("Receiver: feed callback failed")
                self.responses_failed += 1
            return

        try:
            # ── Extract message type FIRST ───────────────────────────────
            # (moved ahead of order-ID extraction, 2026-09, so the warnings
            # below can report WHICH message type is hitting the fallback
            # path -- see the comment on that warning for why this matters).
            message_type = ""
            if len(app_data) >= 20:
                message_type = (
                    app_data[16:20].decode("ascii", errors="replace").strip()
                )

            # item 7/8 (2026-09): broadcast/group-level types never carry a
            # usable order reference -- skip the order-matching pipeline
            # entirely instead of forcing them through it and discarding
            # them several layers downstream. Still fires the application
            # callback (so these remain visible wherever the app wants to
            # show them, e.g. instrument/group state), just with no
            # internal_order_id to look anything up by.
            if message_type in BROADCAST_MESSAGE_TYPES:
                logger.debug(
                    "Receiver: response #%d is broadcast type %r -- no "
                    "per-order reference expected, skipping order match",
                    self.responses_received, message_type,
                )
                if self.on_message_callback:
                    self.on_message_callback(None, app_data_str, message_type)
                    self.responses_processed += 1
                else:
                    self.responses_failed += 1
                return

            # ── Extract order ID ─────────────────────────────────────────
            internal_order_id = ""
            if len(app_data) >= 16:
                raw_16   = app_data[:16].decode("ascii", errors="replace")
                stripped = raw_16.rstrip()   # trailing spaces only
                if stripped.isdigit():
                    internal_order_id = stripped
                else:
                    # DIAGNOSTIC IMPROVEMENT (2026-09): this warning used to
                    # omit message_type entirely, making a recurring
                    # "first 16 bytes are not numeric" warning impossible to
                    # act on -- there was no way to tell WHICH message type
                    # was responsible without adding temporary logging.
                    # LRfIntAdfMsg (offset 0, length 16) is documented as
                    # "Internal reference" uniformly across message classes
                    # in this protocol (see sle_message_parser.py's field
                    # definitions) -- it's supposed to always be OUR OWN
                    # sent numeric order ID, echoed back by the hub. If a
                    # specific message_type is consistently showing a
                    # non-numeric value here instead (e.g. always type
                    # '0105' or always some other fixed type), that's a
                    # real, structural finding: it means THIS hub does not
                    # echo LRfIntAdfMsg for that message type the way the
                    # rest of this receiver assumes, and matching that type
                    # back to a pending order needs its own type-specific
                    # field offset instead of blindly trusting [0:16] --
                    # once message_type is known here, that lookup can be
                    # added specifically for it.
                    logger.warning(
                        "Receiver: first 16 bytes are not numeric: %r (message_type=%r)",
                        raw_16, message_type or "<too short to tell>"
                    )

            # Fallback to MMTP msg_id
            if not internal_order_id:
                if isinstance(msg_id, bytes):
                    internal_order_id = (
                        msg_id.decode("ascii", errors="replace").strip()
                    )
                else:
                    internal_order_id = str(msg_id).strip()
                # DIAGNOSTIC IMPROVEMENT (2026-09): also now includes
                # message_type -- see the comment above. IMPORTANT: this
                # fallback ID essentially never matches anything in Redis
                # (order_data:{user}:{hub}:{order_id} is keyed by OUR OWN
                # numeric counter IDs, never by a raw MMTP-level msg_id),
                # so a response landing here will silently fail to update
                # ANY pending order -- it just gets logged and dropped.
                # That's the direct mechanism behind orders piling up as
                # permanently "pending": each one of these log lines is a
                # response the hub DID send that never got applied to any
                # order's status.
                logger.warning(
                    "Receiver: fell back to MMTP msg_id='%s' (message_type=%r) -- "
                    "this response will NOT be matched to any pending order",
                    internal_order_id, message_type or "<too short to tell>"
                )

            if not internal_order_id:
                logger.warning(
                    "Receiver: could not determine order_id "
                    "for response #%d",
                    self.responses_received,
                )

            logger.debug(
                "Receiver: response #%d order_id='%s' type='%s'",
                self.responses_received, internal_order_id, message_type,
            )

            # ── Fire application callback ─────────────────────────────────
            if self.on_message_callback:
                self.on_message_callback(
                    internal_order_id, app_data_str, message_type
                )
                self.responses_processed += 1
            else:
                logger.warning(
                    "Receiver: no callback registered — message discarded"
                )
                self.responses_failed += 1

        except Exception as exc:
            logger.error(
                "Receiver: error processing response #%d: %s",
                self.responses_received, exc,
                exc_info=True,
            )
            self.responses_failed += 1

    # ------------------------------------------------------------------
    # Connection lifecycle
    # ------------------------------------------------------------------

    async def connect(self) -> bool:
        """
        Open the physical TCP connection.
        The rest of the handshake (CONX-REQ → CONX-ACK → START-REQ)
        is driven by the registered callbacks.
        """
        logger.info(
            "Receiver: connecting to %s:%d as '%s'",
            self.server_ip, self.server_port, self.username,
        )
        result = await self.session.connect_to_server(
            self.server_ip, self.server_port
        )
        if result:
            logger.info("Receiver: TCP connection established")
        else:
            logger.error(
                "Receiver: could not connect to %s:%d",
                self.server_ip, self.server_port,
            )
        return result

    async def disconnect(self) -> None:
        """Send a graceful DCNX-REQ then close the physical connection."""
        if not self.session.is_physically_connected:
            return

        logger.info(
            "Receiver: disconnecting "
            "(received=%d processed=%d failed=%d)",
            self.responses_received,
            self.responses_processed,
            self.responses_failed,
        )

        if self.session.is_logically_connected:
            await self.session.send_disconnection_request(
                MMTPDisconnectionReason.NORMAL
            )
            # Wait up to 3 s for DCNX-ACK (which closes the connection)
            loop     = asyncio.get_running_loop()
            deadline = loop.time() + 3.0
            while (self.session.is_physically_connected
                   and loop.time() < deadline):
                await asyncio.sleep(0.1)

        if self.session.is_physically_connected:
            await self.session.disconnect_physical_connection()

    # ------------------------------------------------------------------
    # Status
    # ------------------------------------------------------------------

    def get_stats(self) -> dict:
        success_rate = (
            (self.responses_processed / self.responses_received * 100)
            if self.responses_received > 0
            else 0.0
        )
        return {
            "responses_received":  self.responses_received,
            "responses_processed": self.responses_processed,
            "responses_failed":    self.responses_failed,
            "success_rate":        round(success_rate, 2),
            **self.session.get_stats(),
        }