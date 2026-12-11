"""respd_client must not reuse a socket opened on an event loop that has since finished (a restarted loop, a script, or
the next asyncio.run in tests): it used to fail with "Future attached to a different loop" instead of reconnecting."""
import asyncio
import struct

import respd_client


async def _serve(reader, writer):
    while True:
        try:
            hdr = await reader.readexactly(4)
        except asyncio.IncompleteReadError:
            return
        await reader.readexactly(struct.unpack(">I", hdr)[0])
        body = b"\x00" + struct.pack(">I", 1) + struct.pack(">I", 0)   # ok, one index: 0
        writer.write(struct.pack(">I", len(body)) + body)
        await writer.drain()


def test_new_event_loop_gets_a_new_connection():
    c = None

    async def once():
        nonlocal c
        srv = await asyncio.start_server(_serve, "127.0.0.1", 0)
        port = srv.sockets[0].getsockname()[1]
        if c is None:
            c = respd_client.RespdClient(f"127.0.0.1:{port}")
        c.port = port
        async with srv:
            got = await c.process("p:", "s", 60, "now", [("1", "x", "0101")])
        return got

    assert asyncio.run(once()) == [0]
    assert len(c._free) == 1            # the first loop's socket stayed pooled
    assert asyncio.run(once()) == [0]   # a second loop must not try to reuse it
    assert c.calls == 2
