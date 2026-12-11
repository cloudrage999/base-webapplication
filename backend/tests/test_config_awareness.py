import os
import sys
from types import SimpleNamespace as NS

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import config_awareness as ca  # noqa: E402


def cfg(**kw):
    base = dict(server_ip="10.0.0.1", sender_port=1, receiver_port=2, sender_username="S", receiver_username="R",
                sender_password_encrypted="enc1", receiver_password_encrypted="enc2", window_size=None,
                rate_limit=0, rate_burst=0, hub_rate_limit=0, rate_mode="shape", allow_fault_injection=False, profile="custom")
    base.update(kw)
    return NS(**base)


def test_live_edits_do_not_change_the_version_and_need_no_reconnect():
    a = ca.snapshot(cfg())
    b = ca.snapshot(cfg(rate_limit=15, rate_mode="refuse", profile="cap", allow_fault_injection=True))
    assert ca.version(a) == ca.version(b)
    d = ca.diff(a, b)
    assert d["reconnect"] == [] and set(d["live"]) == {"rate_limit", "rate_mode", "profile", "allow_fault_injection"}


def test_connection_edits_need_a_reconnect_and_change_the_version():
    a = ca.snapshot(cfg())
    for kw in (dict(server_ip="10.0.0.2"), dict(sender_port=9), dict(receiver_username="X"), dict(window_size=50)):
        b = ca.snapshot(cfg(**kw))
        assert ca.version(a) != ca.version(b), kw
        assert ca.diff(a, b)["reconnect"] == [next(iter(kw))]


def test_password_change_is_reported_without_revealing_it():
    d = ca.diff(ca.snapshot(cfg()), ca.snapshot(cfg(sender_password_encrypted="enc-new")))
    assert d["reconnect"] == ["sender_password"] and "enc-new" not in str(d)


def test_no_change_no_diff():
    a = ca.snapshot(cfg())
    assert ca.diff(a, ca.snapshot(cfg())) == {"reconnect": [], "live": []}


def test_reencrypting_the_same_password_is_not_a_change(monkeypatch):
    """Fernet output differs on every save; the comparison must look at the plaintext."""
    import config
    monkeypatch.setattr(config.settings, "decrypt_password", lambda enc: enc.split(":")[0])
    a = ca.snapshot(cfg(sender_password_encrypted="secret:iv1"))
    b = ca.snapshot(cfg(sender_password_encrypted="secret:iv2"))
    c = ca.snapshot(cfg(sender_password_encrypted="other:iv3"))
    assert ca.diff(a, b)["reconnect"] == [] and ca.version(a) == ca.version(b)
    assert ca.diff(a, c)["reconnect"] == ["sender_password"]
