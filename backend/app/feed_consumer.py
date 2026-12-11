"""Consumer side of the Redpanda feed (run as its own service: `python feed_consumer.py`).

The backends PRODUCE one record per order/response into `user_<id>_hub_<hub>` (kafka_archiver.py). Until now nothing
consumed them, so Kafka was a one-way log. This consumer group (`ms-feed-stats`, scale it by running more replicas; the
topic regex covers every user's topic) closes the loop and gives three things nobody had before:

  * proof that the pipeline works end to end:  marketsim_feed_messages_total{type}, marketsim_feed_bytes_total
  * the real producer->consumer latency:       marketsim_feed_latency_seconds (histogram, from the record's timestamp)
  * consumer lag, so a stuck or overloaded broker shows up in Prometheus/alerts: marketsim_feed_consumer_lag

Metrics only carry the message TYPE as a label (never user or hub: that would be unbounded cardinality).
Env: KAFKA_BOOTSTRAP_SERVERS (redpanda:29092), KAFKA_FEED_GROUP, KAFKA_FEED_FROM=latest|earliest, FEED_METRICS_PORT (9410),
KAFKA_SASL_USERNAME / KAFKA_SASL_PASSWORD (or *_FILE) when the broker requires SCRAM.
"""
import json
import logging
import os
import re
import signal
import threading
import time
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import datetime, timezone

logger = logging.getLogger("feed_consumer")
BUCKETS = (0.005, 0.02, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 15, 60)
TOPIC_RE = "^user_[0-9]+_hub_.*"


class FeedStats:
    """Pure bookkeeping (no Kafka): feed it raw record values, read Prometheus text. Thread-safe."""

    def __init__(self):
        self.lock = threading.Lock()
        self.messages = defaultdict(int)
        self.bytes = 0
        self.decode_errors = 0
        self.lat_counts = [0] * (len(BUCKETS) + 1)
        self.lat_sum = 0.0
        self.lat_n = 0
        self.lag = 0
        self.last_message_ts = 0.0
        self.last_poll_ts = time.time()
        self.topics_assigned = 0

    def process(self, value: bytes, now: float | None = None) -> None:
        now = now if now is not None else time.time()
        with self.lock:
            self.bytes += len(value)
            self.last_message_ts = now
            try:
                rec = json.loads(value)
                mtype = str(rec.get("type", "unknown"))[:12]
            except (ValueError, AttributeError):
                self.decode_errors += 1
                return
            self.messages[mtype] += 1
            ts = rec.get("timestamp")
            if ts:
                try:
                    sent = datetime.fromisoformat(ts)
                    if sent.tzinfo is None:                       # the producer writes naive UTC
                        sent = sent.replace(tzinfo=timezone.utc)
                    lat = max(0.0, now - sent.timestamp())
                except ValueError:
                    return
                self.lat_sum += lat
                self.lat_n += 1
                for i, b in enumerate(BUCKETS):
                    if lat <= b:
                        self.lat_counts[i] += 1
                        break
                else:
                    self.lat_counts[-1] += 1

    def render(self) -> str:
        with self.lock:
            out = ["# TYPE marketsim_feed_messages_total counter"]
            for t, n in sorted(self.messages.items()):
                out.append(f'marketsim_feed_messages_total{{type="{re.sub(r"[^0-9A-Za-z_]", "_", t)}"}} {n}')
            out += [f"marketsim_feed_bytes_total {self.bytes}", f"marketsim_feed_decode_errors_total {self.decode_errors}",
                    "# TYPE marketsim_feed_latency_seconds histogram"]
            cum = 0
            for i, b in enumerate(BUCKETS):
                cum += self.lat_counts[i]
                out.append(f'marketsim_feed_latency_seconds_bucket{{le="{b}"}} {cum}')
            out += [f'marketsim_feed_latency_seconds_bucket{{le="+Inf"}} {self.lat_n}', f"marketsim_feed_latency_seconds_sum {self.lat_sum:.6f}",
                    f"marketsim_feed_latency_seconds_count {self.lat_n}", f"marketsim_feed_consumer_lag {self.lag}",
                    f"marketsim_feed_topics_assigned {self.topics_assigned}", f"marketsim_feed_last_poll_age_seconds {time.time() - self.last_poll_ts:.1f}",
                    "marketsim_feed_up 1"]
            return "\n".join(out) + "\n"


def _secret(name: str) -> str:
    f = os.getenv(name + "_FILE")
    if f and os.path.exists(f):
        return open(f).read().strip()
    return os.getenv(name, "")


def consumer_config() -> dict:
    cfg = {
        "bootstrap.servers": os.getenv("KAFKA_BOOTSTRAP_SERVERS", "redpanda:29092"),
        "group.id": os.getenv("KAFKA_FEED_GROUP", "ms-feed-stats"),
        "auto.offset.reset": os.getenv("KAFKA_FEED_FROM", "latest"),
        "enable.auto.commit": True, "auto.commit.interval.ms": 5000,
        "topic.metadata.refresh.interval.ms": 30000,            # new users' topics are picked up within 30 s
        "fetch.max.bytes": 8 * 1024 * 1024, "log_level": 4,
    }
    user, pw = _secret("KAFKA_SASL_USERNAME"), _secret("KAFKA_SASL_PASSWORD")
    if user and pw:
        cfg.update({"security.protocol": "SASL_PLAINTEXT", "sasl.mechanism": "SCRAM-SHA-256", "sasl.username": user, "sasl.password": pw})
    return cfg


def serve(stats: FeedStats, port: int) -> ThreadingHTTPServer:
    class H(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if self.path == "/healthz":
                ok = time.time() - stats.last_poll_ts < 60
                body, code = (b"ok", 200) if ok else (b"stalled", 503)
            elif self.path == "/metrics":
                body, code = stats.render().encode(), 200
            else:
                body, code = b"not found", 404
            self.send_response(code); self.send_header("Content-Type", "text/plain; version=0.0.4"); self.end_headers(); self.wfile.write(body)

        def log_message(self, *a):
            pass
    srv = ThreadingHTTPServer(("0.0.0.0", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def run(stats: FeedStats, consumer, stop: threading.Event, lag_every: float = 15.0) -> None:
    """Poll loop. `consumer` is a confluent_kafka.Consumer (or a test double with the same few methods)."""
    last_lag = 0.0
    while not stop.is_set():
        msgs = consumer.consume(num_messages=500, timeout=1.0)
        stats.last_poll_ts = time.time()
        for m in msgs or []:
            if m.error():
                logger.warning("kafka error: %s", m.error())
                continue
            stats.process(m.value() or b"")
        if time.time() - last_lag >= lag_every:
            last_lag = time.time()
            try:
                tps = consumer.assignment()
                lag = 0
                for tp in tps:
                    _lo, hi = consumer.get_watermark_offsets(tp, timeout=3, cached=False)
                    pos = consumer.position([tp])[0].offset
                    if pos is not None and pos >= 0:
                        lag += max(0, hi - pos)
                with stats.lock:
                    stats.lag, stats.topics_assigned = lag, len(tps)
            except Exception:                                      # noqa: BLE001 - lag is best effort
                logger.debug("lag probe failed", exc_info=True)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    from confluent_kafka import Consumer
    stats = FeedStats()
    serve(stats, int(os.getenv("FEED_METRICS_PORT", "9410")))
    consumer = Consumer(consumer_config())
    consumer.subscribe([TOPIC_RE])
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    logger.info("feed consumer up: group=%s topics=%s", consumer_config()["group.id"], TOPIC_RE)
    try:
        run(stats, consumer, stop)
    finally:
        consumer.close()


if __name__ == "__main__":
    main()
