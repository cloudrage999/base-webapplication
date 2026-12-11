#!/usr/bin/env python3
"""fakehub: a wire-level MMTP hub for trying the whole application without the real hub.

Two listeners, like the real hub: the SENDER port (the application sends orders to it) and the RECEIVER port (it pushes the
answers).  Every order that arrives on the sender port is answered by the built-in matching model of the scenario engine
(scenarios/fakehub.py: 0172 accepted, 0144 rejected, 0105 trades), and the answers are pushed to whoever is connected to
the receiver port, as DATA-MSGs with the right sequence numbers.  SYNC, START, heartbeat and disconnect are answered.

  python3 tools/fakehub/fakehub.py --sender-port 20010 --receiver-port 20020 [--latency-ms 2]

It is a model, not the real hub: never read what it answers as a statement about the real system.
"""
import argparse
import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend" / "app"))
from scenarios.fakehub import SimHub  # noqa: E402

STX, ETX = b"\x02", b"\x03"
T_CONN_REQ, T_CONN_ACK, T_DCNX_REQ, T_DCNX_ACK, T_START_REQ, T_START_ACK, T_DATA, T_SYNC_REQ, T_SYNC_ACK = 10, 11, 13, 14, 20, 21, 23, 24, 25


def frame(typ: int, body: bytes = b"") -> bytes:
    return STX + b"%04d" % (8 + len(body)) + b"%02d" % typ + body + ETX


def data_frame(seq: int, admin: bytes, app: bytes) -> bytes:
    return STX + b"%04d" % (24 + len(admin) + len(app)) + b"23" + b"%08d" % seq + b"%04d" % len(admin) + b"%04d" % len(app) + admin + app + ETX


class Hub:
    def __init__(self, latency_ms: float, variant: str, band_low: float = 1.0, band_high: float = 1_000_000.0):
        self.latency = latency_ms / 1000
        # the price band the model accepts: wide enough for the simulated Oracle's instruments (they trade at ~5,000-13,000)
        self.sim = SimHub(variant, band_low=band_low, band_high=band_high)
        self.rx_writer = None          # the receiver-side connection answers go to
        self.push_seq = 0
        self.received = 0
        self.answered = 0
        self.lock = asyncio.Lock()
        self.msg_counter = 0

    async def push(self, app: str) -> None:
        w = self.rx_writer
        if w is None or w.is_closing():
            return
        self.push_seq += 1
        self.msg_counter = self.msg_counter % 999999 + 1
        admin = bytearray(b" " * 128)
        admin[0:2] = b"M0"
        admin[2:26] = (b"%06d" % self.msg_counter).ljust(24)
        admin[26:38] = time.strftime("%m%d%H%M%S").encode() + b"00"
        w.write(data_frame(self.push_seq, bytes(admin), app.encode("latin-1")))
        await w.drain()

    async def on_orders(self, app: bytes) -> None:
        msg = app.decode("latin-1")
        async with self.lock:
            for _pos, _typ, data in self.sim.respond([(msg[:16], msg)]):
                self.answered += 1
                await self.push(data)

    def serve(self, role: str):
        async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
            if role == "receiver":
                self.rx_writer, self.push_seq = writer, 0
            got = 0
            last_id = ""
            try:
                while True:
                    hdr = await reader.readexactly(7)
                    size, typ = int(hdr[1:5]), int(hdr[5:7])
                    rest = await reader.readexactly(size - 7)
                    body = rest[:-1]
                    if typ == T_CONN_REQ:
                        writer.write(frame(T_CONN_ACK, body[15:31]))
                    elif typ == T_START_REQ:
                        writer.write(frame(T_START_ACK, b"%08d" % 1 + body[:24].ljust(24)))
                        got = 0
                    elif typ == T_DATA and role == "sender":
                        seq, al, pl = int(body[0:8]), int(body[8:12]), int(body[12:16])
                        if seq == got + 1:
                            got = seq
                            self.received += 1
                            last_id = body[16:16 + al][2:26].decode("latin-1")
                            asyncio.create_task(self.on_orders(body[16 + al:16 + al + pl]))
                    elif typ == T_SYNC_REQ:
                        if self.latency:
                            await asyncio.sleep(self.latency)
                        writer.write(frame(T_SYNC_ACK, b"%08d" % got + last_id.ljust(24).encode()))
                    elif typ == T_DCNX_REQ:
                        writer.write(frame(T_DCNX_ACK, body[2:10]))
                        await writer.drain()
                        break
                    await writer.drain()
            except (asyncio.IncompleteReadError, ConnectionError):
                pass
            finally:
                if self.rx_writer is writer:
                    self.rx_writer = None
                writer.close()
        return handle


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--sender-port", type=int, default=20010)
    ap.add_argument("--receiver-port", type=int, default=20020)
    ap.add_argument("--latency-ms", type=float, default=2)
    ap.add_argument("--variant", choices=("clean", "mutated"), default="clean")
    ap.add_argument("--band-low", type=float, default=1.0, help="lowest accepted limit price")
    ap.add_argument("--band-high", type=float, default=1_000_000.0, help="highest accepted limit price")
    a = ap.parse_args()
    hub = Hub(a.latency_ms, a.variant, a.band_low, a.band_high)
    s1 = await asyncio.start_server(hub.serve("sender"), a.host, a.sender_port)
    s2 = await asyncio.start_server(hub.serve("receiver"), a.host, a.receiver_port)
    print(f"fakehub: sender {a.host}:{a.sender_port}  receiver {a.host}:{a.receiver_port}", flush=True)
    async with s1, s2:
        async def stats():
            while True:
                await asyncio.sleep(5)
                print(f"fakehub: received {hub.received} answered {hub.answered}", flush=True)
        await asyncio.gather(s1.serve_forever(), s2.serve_forever(), stats())


if __name__ == "__main__":
    asyncio.run(main())
