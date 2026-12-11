import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import importlib, sys


def _load(monkeypatch, layout):
    monkeypatch.setenv("KAFKA_TOPIC_LAYOUT", layout)
    sys.modules.pop("kafka_manager", None)
    return importlib.import_module("kafka_manager")


def test_session_layout_is_one_topic_per_user_and_hub(monkeypatch):
    km = _load(monkeypatch, "session")
    names = {km.topic_for(7, "HUB1", t) for t in km.NSC_MESSAGE_TYPES}
    assert names == {"user_7_hub_HUB1"}


def test_per_type_layout_still_available(monkeypatch):
    km = _load(monkeypatch, "per_type")
    assert len({km.topic_for(7, "HUB1", t) for t in km.NSC_MESSAGE_TYPES}) == len(km.NSC_MESSAGE_TYPES)


def test_akhq_claims_match_both_layouts(monkeypatch):
    import re, kafka_access
    rx = re.compile(kafka_access.topic_pattern(7))
    for layout in ("session", "per_type"):
        km = _load(monkeypatch, layout)
        assert all(rx.match(km.topic_for(7, "H", t)) for t in km.NSC_MESSAGE_TYPES)
        assert not any(rx.match(km.topic_for(70, "H", t)) for t in km.NSC_MESSAGE_TYPES)
    _load(monkeypatch, "session")
