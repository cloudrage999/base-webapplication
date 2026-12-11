import os
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")
import os
sys_path_fix = None
import sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import types
import importlib


class _L:
    def __getattr__(self, n):
        return getattr(importlib.import_module('kafka_manager'), n)


km = _L()


def test_capped_topic_is_never_published(monkeypatch):
    km._CAPPED_TOPICS.clear()
    m = km.KafkaManager.__new__(km.KafkaManager)
    import collections
    m.producer = object(); m._queue = collections.deque(maxlen=10); m._dropped = 0; m.dropped_total = 0
    for a in ("_wake", "_cv"):
        pass
    t = km.topic_for(1, "hub", "0001")
    km._CAPPED_TOPICS[t] = __import__('time').monotonic()
    try:
        m.publish_nowait(1, "hub", "0001", {"x": 1})
    except Exception:
        pass
    assert len(m._queue) == 0
    km._CAPPED_TOPICS.clear()


def test_cap_records_refused_topics(monkeypatch):
    km._CAPPED_TOPICS.clear()
    created = []
    class NT:
        def __init__(self, name, **k): self.name = name
    class Admin:
        def __init__(self, **k): pass
        def list_topics(self): return ["a", "b", "c"]
        def create_topics(self, t, **k): created.extend(t)
        def close(self): pass
    mod = types.ModuleType("kafka.admin"); mod.KafkaAdminClient = Admin; mod.NewTopic = NT
    monkeypatch.setitem(sys.modules, "kafka.admin", mod)
    monkeypatch.setenv("KAFKA_MAX_TOPICS", "4")
    km._warm_kafka_topics_sync("x:1", ["new1", "new2"], {})
    assert created == [] and set(km._CAPPED_TOPICS) == {"new1", "new2"}
    km._CAPPED_TOPICS.clear()


def test_drops_are_counted_logged_once_and_expire(monkeypatch, caplog):
    import time as _t
    km._CAPPED_TOPICS.clear(); km._CAPPED_LOGGED.clear()
    base = km.capped_dropped_total
    km._CAPPED_TOPICS["t1"] = _t.monotonic()
    import logging
    with caplog.at_level(logging.WARNING):
        assert km._is_capped("t1") and km._is_capped("t1") and not km._is_capped("other")
    assert km.capped_dropped_total == base + 2 and sum("t1" in r.message for r in caplog.records) == 1
    # refusal older than the retry window: STILL refused (no bypass) while the broker re-check says it is over the cap ...
    km._CAPPED_TOPICS["t1"] = _t.monotonic() - 10_000
    km._RECHECK_CTX["ctx"] = ("x:1", {}, "1")
    calls = []
    def over_cap(bootstrap, names, sasl, ret):
        calls.append(names); km._CAPPED_TOPICS[names[0]] = _t.monotonic() + 1     # the warm-up re-marks the refusal
    monkeypatch.setattr(importlib.import_module("kafka_manager"), "_warm_kafka_topics_sync", over_cap)
    assert km._is_capped("t1")
    for _ in range(100):
        if calls and not km._RECHECKING:
            break
        _t.sleep(0.02)
    assert calls == [["t1"]] and km._is_capped("t1")
    # ... and released only once the re-check finds room (warm-up does not re-mark it)
    km._CAPPED_TOPICS["t1"] = _t.monotonic() - 10_000
    monkeypatch.setattr(importlib.import_module("kafka_manager"), "_warm_kafka_topics_sync", lambda *a: None)
    assert km._is_capped("t1")
    for _ in range(100):
        if "t1" not in km._CAPPED_TOPICS:
            break
        _t.sleep(0.02)
    assert not km._is_capped("t1")
