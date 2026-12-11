#!/usr/bin/env python3
"""Generate testdata/golden.json from the REAL Python MMTP implementation.

Run from anywhere:  python3 tools/hubd/scripts/gen_golden.py
The Go tests (mmtp/golden_test.go) then assert byte-for-byte equality of every frame hubd builds.
"""
import asyncio, json, os, sys
from datetime import datetime
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(HERE, "..", "..", "..", "backend", "app")
sys.path.insert(0, APP)
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")

from mmtp_service.mmtp_session import (MMTPSession, SessionConfig, SessionDataSide, SessionSide,
                                       MMTPDisconnectionReason, ErrorIndicatorErrorType, MMTPOptions)
from mmtp_service.dynamic_sender import DynamicMMTPSender


class Cap:
    def __init__(self): self.chunks = []
    def write(self, b): self.chunks.append(bytes(b))
    async def drain(self): pass
    def close(self): pass
    async def wait_closed(self): pass
    def take(self):
        out, self.chunks = self.chunks, []
        return [c.hex() for c in out]


async def main():
    g = {}
    s = MMTPSession()
    cap = Cap()
    s.writer = cap
    s.is_physically_connected = True
    cfg = SessionConfig(); cfg.data_side = SessionDataSide.SENDER; cfg.window_size = 4000
    s.set_session_config(cfg)

    await s.send_logical_connection_request("SIMUSER", "secret", [MMTPOptions.CHECK_SEQ]); g["conx_req"] = cap.take()
    s.is_logically_connected = True
    await s.send_start_request(""); g["start_req_empty"] = cap.take()
    await s.send_start_request("000123", start_with_next=False); g["start_req_id"] = cap.take()
    await s.send_start_request("", start_with_next=True); g["start_req_next"] = cap.take()
    await s.send_start_ack("ABC", 1); g["start_ack"] = cap.take()
    s.last_sequence_number = 77; s.last_msg_id = "000077".ljust(24)
    await s._send_sync_ack(); g["sync_ack"] = cap.take()
    await s.send_disconnection_request(MMTPDisconnectionReason.NORMAL); g["dcnx_req"] = cap.take()
    s.waiting_for_disconnection_ack = False
    s.is_physically_connected = True
    await s._send_message(b"", __import__("mmtp_service.mmtp_session", fromlist=["x"]).MMTPMessageType.HEARTBEAT); g["heartbeat"] = cap.take()
    await s.send_service_message("PING", b"1700000000000"); g["ping"] = cap.take()
    await s._send_error(ErrorIndicatorErrorType.MESSAGE_OUT_OF_CONTEXT, 0, 0); g["error_ind"] = cap.take()
    await s._send_error(ErrorIndicatorErrorType.A_FIELD_IS_INVALID, 3, 12345678); g["error_ind2"] = cap.take()
    s.is_physically_connected = True
    await s.send_sync_request()  # needs last_sync_request != last_seq
    g["sync_req"] = cap.take()

    # data messages
    s2 = MMTPSession(); cap2 = Cap(); s2.writer = cap2; s2.is_physically_connected = True; s2.is_logically_connected = True
    c2 = SessionConfig(); c2.data_side = SessionDataSide.SENDER; c2.window_size = 4000; s2.set_session_config(c2)
    s2.start_request_ok = True
    s2.last_sequence_number = 41; s2.last_synced_seq_nb = 41
    admin = bytes([0x4d, 0x30]) + b" " * 126
    app = (b"0000000000000001" + b"0001" + b"X" * 207)
    await s2.send_data_message(admin, app); g["data_single"] = cap2.take()
    r = await s2.send_data_messages_batch([(admin, app), (admin, b"0000000000000002" + b"0003" + b"Y" * 35)])
    g["data_batch"] = ["".join(cap2.take())]
    g["data_batch_results"] = r

    # sender helpers
    snd = DynamicMMTPSender("127.0.0.1", 1, "u", "p")
    ad, mid = snd.create_m0_admin_data("123")
    # normalise the time stamp (chars 26:38) to a fixed value for the golden comparison
    ad = bytearray(ad); ad[26:38] = b"101012345678"; ad = bytes(ad)
    g["m0_admin"] = {"admin_hex": ad.hex(), "msg_id": mid, "counter": 1, "send_time": "101012345678", "broker": "123"}
    brokers = []
    for app_s in [b"x" * 10,
                  b"0000000000000001" + b"0001" + b" " * 83 + b"BRK" + b" " * 120,
                  b"0000000000000001" + b"0002" + b" " * 83 + b"AB " + b" " * 120,
                  b"0000000000000001" + b"0003" + b" " * 14 + b"CAN" + b" " * 20,
                  b"0000000000000001" + b"0003" + b" " * 5,
                  b"0000000000000001" + b"9999" + b" " * 50]:
        brokers.append({"app_hex": app_s.hex(), "broker": snd.extract_broker_from_app_data(app_s)})
    g["brokers"] = brokers

    out = os.path.join(HERE, "..", "testdata", "golden.json")
    json.dump(g, open(out, "w"), indent=1, sort_keys=True)
    print("wrote", os.path.abspath(out), {k: (len(v) if isinstance(v, list) else 1) for k, v in g.items()})

asyncio.run(main())
