"""Kafka health must follow the broker, not the existence of the producer object (which is created without contacting it)."""
import asyncio
import socket

import kafka_manager as km


def _free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def test_reachable_follows_the_broker():
    async def run():
        m = km.KafkaManager()
        m.producer = object()                      # what the old check looked at: "exists" even with the broker down
        port = _free_port()
        m._bootstrap = f"127.0.0.1:{port}"
        assert await m.broker_reachable() is False  # nothing listening

        server = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", port)
        m._probe = (0.0, None)                      # drop the cached answer
        assert await m.broker_reachable() is True
        server.close(); await server.wait_closed()
        assert await m.broker_reachable() is True   # cached for 10 s: health polls do not hammer the broker
        m._probe = (0.0, None)
        assert await m.broker_reachable() is False

        m.producer = None                          # no producer at all: not connected, without probing
        assert await m.broker_reachable() is False
        m.producer = object(); m._bootstrap = f"SASL_PLAINTEXT://127.0.0.1:{port}"; m._probe = (0.0, None)
        assert await m.broker_reachable() is False  # scheme prefix is understood
    asyncio.run(run())
