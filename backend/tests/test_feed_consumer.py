import json, os, sys, threading, time, urllib.request
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import feed_consumer as fc


def rec(t="0001", age=0.05, now=None):
    now = now or time.time()
    from datetime import datetime, timezone
    ts = datetime.fromtimestamp(now - age, timezone.utc).replace(tzinfo=None).isoformat()      # producer writes naive UTC
    return json.dumps({"user_id": 7, "hub_name": "H", "type": t, "data": {"x": 1}, "timestamp": ts}).encode()


def test_counts_types_latency_and_decode_errors():
    s = fc.FeedStats(); now = time.time()
    for _ in range(3):
        s.process(rec("0001", 0.03, now), now)
    s.process(rec("0105", 3.0, now), now)
    s.process(b"not json", now)
    out = s.render()
    assert 'marketsim_feed_messages_total{type="0001"} 3' in out and 'marketsim_feed_messages_total{type="0105"} 1' in out
    assert "marketsim_feed_decode_errors_total 1" in out
    assert 'marketsim_feed_latency_seconds_bucket{le="0.05"} 3' in out          # three 30 ms records
    assert 'marketsim_feed_latency_seconds_bucket{le="5"} 4' in out             # the 3 s one lands by 5 s
    assert "marketsim_feed_latency_seconds_count 4" in out


class FakeMsg:
    def __init__(self, v, err=None): self._v, self._e = v, err
    def value(self): return self._v
    def error(self): return self._e


class FakeTP:  # topic partition double
    offset = 90


class FakeConsumer:
    def __init__(self, stop): self.batches = [[FakeMsg(rec()), FakeMsg(rec("0002"))], [FakeMsg(None, "boom")]]; self.stop = stop
    def consume(self, num_messages, timeout):
        if self.batches: return self.batches.pop(0)
        self.stop.set(); return []
    def assignment(self): return ["tp1", "tp2"]
    def get_watermark_offsets(self, tp, timeout, cached): return (0, 100)
    def position(self, tps): return [FakeTP()]


def test_poll_loop_updates_stats_and_lag_and_survives_errors():
    s = fc.FeedStats(); stop = threading.Event()
    fc.run(s, FakeConsumer(stop), stop, lag_every=0)
    assert sum(s.messages.values()) == 2
    assert s.lag == 20 and s.topics_assigned == 2          # (100-90) x 2 partitions


def test_http_endpoints():
    s = fc.FeedStats(); srv = fc.serve(s, 0)
    port = srv.server_address[1]
    assert urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz").read() == b"ok"
    assert b"marketsim_feed_up 1" in urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics").read()
    s.last_poll_ts = time.time() - 120
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz"); assert False
    except urllib.error.HTTPError as e:
        assert e.code == 503                                # a consumer that stopped polling is reported unhealthy
    srv.shutdown()


def test_topic_regex_matches_both_layouts_only_for_users():
    import re
    rx = re.compile(fc.TOPIC_RE)
    assert rx.match("user_7_hub_HUB1") and rx.match("user_7_hub_HUB1_0001") and not rx.match("__consumer_offsets") and not rx.match("other")
