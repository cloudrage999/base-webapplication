"""Kafka archive publisher, run as a CHILD PROCESS of the backend.

Why this exists
---------------
kafka-python is pure Python and threaded: every producer.send() takes locks
and builds batches on the calling thread, and its background sender thread
does more Python work per request.  When that producer lives inside the
backend process, those threads fight the asyncio event loop for the GIL.
Measured with the real producer against a fake broker (see the report that
shipped with this change), the same receive-path workload dropped from
~189k to ~55k responses/s and p99 batch latency rose from 3 ms to ~83 ms.
On a 2.7 GHz server core that is the difference between "instant" and
"terribly slow".

Running the producer in its own process gives it its own GIL and its own
core.  The backend only serialises one blob per 20 ms drain tick and writes
it to this process's stdin.

Client choice: the child prefers confluent-kafka (librdkafka, C) because the
pure-Python kafka-python client costs ~60-100 us of CPU per record (measured)
while librdkafka costs ~3 us.  If confluent-kafka is not installed it falls
back to kafka-python, so the image keeps working either way.

Wire format (parent -> child, on stdin, binary):
    frame  := 4-byte big-endian length, then that many bytes
    frame 0: JSON {"bootstrap": "...", "sasl": {...}, "queue_max": N}
    frame n: orjson array of [topic, payload_dict] records

The child exits when stdin reaches EOF (i.e. when the backend dies), so it
can never be orphaned.
"""
import collections
import json
import os
import struct
import sys
import threading
import time

import orjson


def _kafka_api_version() -> tuple:
    """Same rule as config.kafka_api_version (this module runs in its own process and must not import config):
    never claim a protocol newer than Redpanda v22.3 serves (Metadata v7)."""
    try:
        return tuple(int(x) for x in os.getenv("KAFKA_API_VERSION", "2.1.0").split("."))
    except ValueError:
        return (2, 1, 0)


def _log(msg: str) -> None:
    sys.stderr.write(f"[kafka-archiver] {msg}\n")
    sys.stderr.flush()


def _read_exact(stream, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = stream.read(n - len(buf))
        if not chunk:
            raise EOFError
        buf += chunk
    return bytes(buf)


def _read_frame(stream) -> bytes:
    (length,) = struct.unpack(">I", _read_exact(stream, 4))
    return _read_exact(stream, length)


def main() -> None:
    stdin = sys.stdin.buffer
    cfg = json.loads(_read_frame(stdin))
    sasl = cfg.get("sasl") or {}
    stats = {"sent": 0, "delivered": 0, "errors": 0, "dropped": 0}
    stop = threading.Event()
    backend = None
    producer = None

    try:
        from confluent_kafka import Producer as CKProducer
        ck_conf = {
            "bootstrap.servers": cfg["bootstrap"],
            "linger.ms": int(os.getenv("KAFKA_LINGER_MS", "50")),
            "batch.size": 512 * 1024,
            "queue.buffering.max.messages": 1_000_000,
            "queue.buffering.max.kbytes": 512 * 1024,
            "acks": os.getenv("KAFKA_ACKS", "1") if os.getenv("KAFKA_ACKS", "1") in ("0", "1", "all", "-1") else "1",   # "all" = survive a broker loss (needs >1 broker); default 1 as before
            "compression.type": os.getenv("KAFKA_COMPRESSION", "lz4"),   # JSON compresses ~4x; lz4 costs almost no CPU
            "log_level": 4,
        }
        if sasl:
            ck_conf.update({
                "security.protocol": sasl.get("security_protocol", "SASL_PLAINTEXT"),
                "sasl.mechanism": sasl.get("sasl_mechanism", "SCRAM-SHA-256"),
                "sasl.username": sasl.get("sasl_plain_username"),
                "sasl.password": sasl.get("sasl_plain_password"),
            })
        producer = CKProducer(ck_conf)
        backend = "confluent-kafka"
    except ImportError:
        producer = None

    if producer is None:
        from kafka import KafkaProducer  # imported here so a missing lib fails the child, not the backend
        for attempt in range(30):
            try:
                producer = KafkaProducer(
                    bootstrap_servers=[cfg["bootstrap"]],
                    value_serializer=orjson.dumps,
                    request_timeout_ms=10000,
                    api_version=_kafka_api_version(),
                    linger_ms=int(os.getenv("KAFKA_LINGER_MS", "100")),
                    batch_size=512 * 1024,
                    buffer_memory=256 * 1024 * 1024,
                    max_in_flight_requests_per_connection=5,
                    **sasl,
                )
                break
            except Exception as e:  # broker not up yet
                _log(f"producer init attempt {attempt + 1} failed: {e}")
                time.sleep(2)
        if producer is None:
            _log("giving up: could not create producer")
            sys.exit(2)
        backend = "kafka-python"
    _log(f"producer ready ({backend})")

    pending = collections.deque(maxlen=int(cfg.get("queue_max") or 500_000))
    cv = threading.Condition()

    def _on_err(exc):
        stats["errors"] += 1

    def _ck_cb(err, msg):
        if err is not None:
            stats["errors"] += 1
        else:
            stats["delivered"] += 1

    def _key_of(payload):
        # keyed by order id: same order -> same partition (ordering survives a later partition increase) and the log can be compacted
        try:
            k = payload["data"].get("internal_order_id")
            return str(k).encode() if k is not None else None
        except Exception:
            return None

    def _send_one(topic, payload) -> None:
        if backend == "confluent-kafka":
            data = orjson.dumps(payload)
            for _ in range(60):  # local queue full (broker down/slow): back off briefly, then drop
                try:
                    producer.produce(topic, value=data, key=_key_of(payload), on_delivery=_ck_cb)
                    stats["sent"] += 1
                    return
                except BufferError:
                    producer.poll(0.05)
            stats["dropped"] += 1
        else:
            producer.send(topic, payload, key=_key_of(payload)).add_errback(_on_err)
            stats["sent"] += 1

    def _flush(timeout: float) -> None:
        try:
            if backend == "confluent-kafka":
                producer.flush(timeout)
            else:
                producer.flush(timeout=timeout)
        except Exception:
            pass

    def sender() -> None:
        last_flush = time.time()
        last_report = time.time()
        reported = 0
        while True:
            with cv:
                while not pending and not stop.is_set():
                    cv.wait(0.2)
                    if backend == "confluent-kafka":
                        producer.poll(0)  # serve delivery callbacks while idle
                if not pending and stop.is_set():
                    break
                items = []
                while pending and len(items) < 5000:
                    items.append(pending.popleft())
            for topic, payload in items:
                try:
                    _send_one(topic, payload)
                except Exception as e:
                    stats["errors"] += 1
                    if stats["errors"] <= 5:
                        _log(f"send failed: {e}")
            if backend == "confluent-kafka":
                producer.poll(0)
            now = time.time()
            if now - last_flush > 1.0 and backend != "confluent-kafka":
                _flush(2)
                last_flush = now
            if now - last_report > 30 and stats["sent"] != reported:
                _log(f"sent={stats['sent']} delivered={stats['delivered']} errors={stats['errors']} dropped={stats['dropped']} backlog={len(pending)}")
                reported = stats["sent"]
                last_report = now
        _flush(10)

    t = threading.Thread(target=sender, name="archiver-sender", daemon=False)
    t.start()

    try:
        while True:
            records = orjson.loads(_read_frame(stdin))
            with cv:
                overflow = len(pending) + len(records) - pending.maxlen
                if overflow > 0:
                    stats["dropped"] += overflow
                pending.extend((r[0], r[1]) for r in records)
                cv.notify()
    except EOFError:
        pass
    finally:
        stop.set()
        with cv:
            cv.notify()
        t.join(timeout=10)
        _log(f"exiting: sent={stats['sent']} delivered={stats['delivered']} errors={stats['errors']} dropped={stats['dropped']}")


if __name__ == "__main__":
    main()
