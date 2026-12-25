"""Pins that only work together. redis-py 6+ uses hiredis (the C reply parser) only from hiredis 3.2; with an older pin
it silently falls back to the pure-Python parser (that was the case with hiredis 3.0.0: a large share of the CPU under heavy Redis traffic)."""
import os
import re

HERE = os.path.join(os.path.dirname(__file__), "..")


def _pins(path):
    out = {}
    for line in open(os.path.join(HERE, path), encoding="utf-8"):
        m = re.match(r"^([A-Za-z0-9_.-]+)==([0-9][^\s;\\#]*)", line.strip())
        if m:
            out[m.group(1).lower().replace("_", "-")] = tuple(int(x) for x in re.findall(r"\d+", m.group(2))[:3])
    return out


def test_hiredis_is_new_enough_for_redis_py():
    for f in ("requirements.txt", "requirements.lock"):
        p = _pins(f)
        if "redis" in p and p["redis"] >= (6,):
            assert "hiredis" in p, f"{f}: hiredis missing"
            assert p["hiredis"] >= (3, 2), f"{f}: hiredis {p['hiredis']} is ignored by redis {p['redis']} (needs >= 3.2)"


def test_requirements_and_lock_agree_on_redis_and_hiredis():
    t, lk = _pins("requirements.txt"), _pins("requirements.lock")
    for name in ("redis", "hiredis"):
        assert t.get(name) == lk.get(name), f"{name}: requirements.txt {t.get(name)} vs requirements.lock {lk.get(name)}"
