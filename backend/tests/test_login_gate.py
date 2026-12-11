"""Regression: the login captcha / lockout gate must not be dodgeable by changing
the username between attempts (captcha-bypass bug, 2026-10).

Before the fix the counters were keyed "<username>|<ip>", so a failed attempt as a
wrong username left the REAL username at zero and it logged in without a captcha.
"""
import os, sys, asyncio
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import fakeredis.aioredis as fr
import security_utils as su


def run(coro):
    return asyncio.run(coro)


def make():
    return fr.FakeRedis(decode_responses=True)


def test_clean_ip_needs_no_captcha():
    async def go():
        r = make()
        g = await su.check_login_gate(r, "alice", "10.0.0.1")
        assert (g.captcha_required, g.locked) == (False, False)
    run(go())


def test_wrong_username_then_right_username_now_requires_captcha():
    """THE reported bug."""
    async def go():
        r = make()
        await su.note_login_failure(r, "alcie", "10.0.0.1")          # typo'd username
        g = await su.check_login_gate(r, "alice", "10.0.0.1")        # correct username, same browser
        assert g.captcha_required is True
    run(go())


def test_other_ip_is_unaffected():
    async def go():
        r = make()
        await su.note_login_failure(r, "alcie", "10.0.0.1")
        g = await su.check_login_gate(r, "alice", "10.0.0.2")
        assert g.captcha_required is False
    run(go())


def test_username_spraying_from_one_ip_gets_locked():
    async def go():
        r = make()
        locked = False
        for i in range(su.LOGIN_IP_MAX_ATTEMPTS):
            _, locked = await su.note_login_failure(r, f"user{i}", "10.0.0.9")  # a different name each time
        assert locked is True
        g = await su.check_login_gate(r, "victim", "10.0.0.9")
        assert g.locked is True and g.lock_ttl > 0
    run(go())


def test_per_user_lockout_still_works():
    async def go():
        r = make()
        locked = False
        for _ in range(su.LOGIN_MAX_ATTEMPTS):
            _, locked = await su.note_login_failure(r, "alice", "10.0.0.1")
        assert locked is True
        assert (await su.check_login_gate(r, "alice", "10.0.0.1")).locked is True
    run(go())


def test_success_without_captcha_keeps_ip_evidence():
    async def go():
        r = make()
        await su.note_login_failure(r, "alcie", "10.0.0.1")
        await su.note_login_success(r, "alice", "10.0.0.1", captcha_passed=False)
        assert (await su.check_login_gate(r, "bob", "10.0.0.1")).captcha_required is True
    run(go())


def test_success_with_captcha_clears_ip_counter():
    async def go():
        r = make()
        await su.note_login_failure(r, "alcie", "10.0.0.1")
        await su.note_login_success(r, "alice", "10.0.0.1", captcha_passed=True)
        g = await su.check_login_gate(r, "alice", "10.0.0.1")
        assert (g.captcha_required, g.locked) == (False, False)
    run(go())


def test_ip_identifier_cannot_collide_with_a_username():
    # usernames are validated alphanumeric, so "ip|..." can never be a real username key
    assert "|" not in "alice" and su._ip_ident("1.2.3.4") != su._user_ident("ip", "1.2.3.4")
