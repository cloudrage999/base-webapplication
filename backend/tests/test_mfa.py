"""Multi-factor sign-in (TOTP): the maths (RFC 6238), the QR code, and the whole flow over HTTP against real Postgres + Redis:
enrol, sign in with a code, replay refused, recovery codes single-use, five wrong codes end the attempt, the admin policy forces
enrolment, an admin reset, and that an enrolment-only session cannot reach anything else."""
import asyncio, os, sys, time, types, json, re
import pytest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("JWT_SECRET", "x")
os.environ.setdefault("ENVIRONMENT", "development")
import mfa  # noqa: E402
import qr   # noqa: E402


# ---------------------------------------------------------------------------------------------------------------------- unit
def test_rfc6238_vectors():
    import base64
    secret = base64.b32encode(b"12345678901234567890").decode()
    for t, want in ((59, "287082"), (1111111109, "081804"), (1111111111, "050471"), (1234567890, "005924"), (2000000000, "279037")):
        assert mfa.code_at(secret, t // 30) == want


def test_window_and_format():
    s = mfa.new_secret()
    now = int(time.time()) // 30
    assert mfa.matching_step(s, mfa.code_at(s, now)) == now
    assert mfa.matching_step(s, mfa.code_at(s, now - 1)) == now - 1          # a phone a little slow
    assert mfa.matching_step(s, mfa.code_at(s, now - 3)) is None             # too old
    assert mfa.matching_step(s, " " + mfa.code_at(s, now)[:3] + " " + mfa.code_at(s, now)[3:]) == now   # typed with spaces
    assert mfa.matching_step(s, "abcdef") is None
    uri = mfa.otpauth_uri(s, "alice")
    assert uri.startswith("otpauth://totp/") and "secret=" + s in uri and "alice" in uri


def test_recovery_codes_single_use():
    codes, hashes = mfa.new_recovery_codes()
    assert len(codes) == 10 and len(set(codes)) == 10
    ok, rest, left = mfa.use_recovery_code(hashes, codes[3])
    assert ok and left == 9
    ok2, _, _ = mfa.use_recovery_code(rest, codes[3])
    assert not ok2                                                            # spent
    ok3, _, _ = mfa.use_recovery_code(rest, codes[4].lower().replace("-", ""))  # case and dash do not matter
    assert ok3
    assert all(mfa.looks_like_recovery(c) for c in codes) and not mfa.looks_like_recovery("123456")


def test_policy():
    assert not mfa.policy_covers("off", "admin")
    assert mfa.policy_covers("admins", "admin") and not mfa.policy_covers("admins", "user")
    assert mfa.policy_covers("all", "user")


def test_qr_svg_decodes():
    svg = qr.svg("otpauth://totp/MarketSim:alice?secret=JBSWY3DPEHPK3PXP&issuer=MarketSim")
    assert svg.startswith("<svg") and "</svg>" in svg
    try:
        import cv2  # noqa: F401  (system OpenCV only; the check is skipped where it is missing)
        import numpy as np
    except Exception:
        pytest.skip("OpenCV not available")
    m = qr.encode("otpauth://totp/MarketSim:alice?secret=JBSWY3DPEHPK3PXP&issuer=MarketSim")
    n = len(m)
    img = np.full(((n + 8) * 8, (n + 8) * 8), 255, np.uint8)
    for y in range(n):
        for x in range(n):
            if m[y][x]:
                img[(y + 4) * 8:(y + 5) * 8, (x + 4) * 8:(x + 5) * 8] = 0
    det = cv2.QRCodeDetectorAruco() if hasattr(cv2, "QRCodeDetectorAruco") else cv2.QRCodeDetector()
    text, _, _ = det.detectAndDecode(img)
    assert text.startswith("otpauth://totp/MarketSim:alice")


# ---------------------------------------------------------------------------------------------------------------------- flow
from pg_helper import TempPg  # noqa: E402
_pg = TempPg()


def teardown_module(_):
    _pg.stop()


@pytest.mark.skipif(not _pg.url, reason="no PostgreSQL available")
def test_mfa_flow(monkeypatch):
    import httpx
    import redis.asyncio as aioredis
    from fastapi import FastAPI
    from prometheus_client import Counter, REGISTRY
    import auth
    from deps import require_admin
    stub = types.ModuleType("main")
    try:
        stub.LOGIN_RESULTS = Counter("t_mfa_login_total", "x", ["outcome"])
    except ValueError:
        stub.LOGIN_RESULTS = REGISTRY._names_to_collectors["t_mfa_login_total"]
    stub._DUMMY_PASSWORD_HASH = "$2b$12$1Cc3Red6h4pyjtBK4wXaEuFC9baXSlWWosDh3zUylt9vhXogSxrN6"
    monkeypatch.setitem(sys.modules, "main", stub)
    from routers import admin, auth as auth_router
    import app_config
    import database
    from models import Base
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    from sqlalchemy.pool import NullPool
    # the shared engine may point at another module's (stopped) temp cluster: give every importer of the session factory our own
    engine = create_async_engine(_pg.url, poolclass=NullPool)
    sl = async_sessionmaker(engine, expire_on_commit=False)
    old_sl = database.AsyncSessionLocal
    for mod in list(sys.modules.values()):
        if getattr(mod, "AsyncSessionLocal", None) is old_sl:
            monkeypatch.setattr(mod, "AsyncSessionLocal", sl)

    async def go():
        async with engine.begin() as c:
            await c.run_sync(Base.metadata.create_all)
        r = aioredis.from_url(os.environ.get("TEST_REDIS_URL", "redis://127.0.0.1:6390/2"), decode_responses=True)
        await r.flushdb()
        monkeypatch.setattr(auth, "control_redis", r)
        app_config._cache.clear()
        app = FastAPI()
        app.include_router(admin.router); app.include_router(auth_router.router)
        app.dependency_overrides[require_admin] = lambda: {"user_id": 1, "username": "admin", "role": "admin"}
        pw = "Tulip&Granite47"
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            cr = await c.post("/api/admin/users", json={"username": "mfauser", "password": pw, "role": "user"})
            assert cr.status_code == 201, cr.text
            uid = cr.json().get("id") or cr.json().get("user_id")
            # first sign-in: must change the password (existing behaviour), then sign in normally
            lr = (await c.post("/api/auth/login", json={"username": "mfauser", "password": pw})).json()
            H = {"Authorization": "Bearer " + lr["access_token"]}
            pw2 = "Granite&Tulip58x"
            assert (await c.post("/api/auth/change-password", headers=H, json={"current_password": pw, "new_password": pw2})).status_code == 200
            lr = (await c.post("/api/auth/login", json={"username": "mfauser", "password": pw2})).json()
            assert lr["mfa_enroll_required"] is False
            H = {"Authorization": "Bearer " + lr["access_token"]}
            st = (await c.get("/api/auth/mfa/status", headers=H)).json()
            assert st["enabled"] is False and st["policy"] == "off"

            # enrol
            su = (await c.post("/api/auth/mfa/setup", headers=H)).json()
            assert su["qr_svg"].startswith("<svg") and su["otpauth"].startswith("otpauth://")
            secret = su["secret"].replace(" ", "")
            assert (await c.post("/api/auth/mfa/enable", headers=H, json={"code": "000000"})).status_code == 400
            step = int(time.time()) // 30
            er = await c.post("/api/auth/mfa/enable", headers=H, json={"code": mfa.code_at(secret, step)})
            assert er.status_code == 200, er.text
            recovery = er.json()["recovery_codes"]
            assert len(recovery) == 10

            # sign in: password alone is not enough any more
            lr = await c.post("/api/auth/login", json={"username": "mfauser", "password": pw2})
            assert lr.status_code == 200 and lr.json()["mfa_required"] is True and "access_token" not in lr.json()
            tok = lr.json()["mfa_token"]
            # the code already used for enabling is refused (replay), the next one works
            vr = await c.post("/api/auth/mfa/verify", json={"mfa_token": tok, "code": mfa.code_at(secret, step)})
            assert vr.status_code == 401
            # wait-free: use the next step's code (inside the ±1 window)
            vr = await c.post("/api/auth/mfa/verify", json={"mfa_token": tok, "code": mfa.code_at(secret, step + 1)})
            assert vr.status_code == 200, vr.text
            assert vr.json()["access_token"]
            # the pending token is single-use
            assert (await c.post("/api/auth/mfa/verify", json={"mfa_token": tok, "code": mfa.code_at(secret, step - 1)})).status_code == 401

            # recovery code: works once
            await r.delete(*[k async for k in r.scan_iter("login_*")] or ["x"])
            tok = (await c.post("/api/auth/login", json={"username": "mfauser", "password": pw2})).json()["mfa_token"]
            vr = await c.post("/api/auth/mfa/verify", json={"mfa_token": tok, "code": recovery[0]})
            assert vr.status_code == 200, vr.text
            H = {"Authorization": "Bearer " + vr.json()["access_token"]}
            assert (await c.get("/api/auth/mfa/status", headers=H)).json()["recovery_left"] == 9
            tok = (await c.post("/api/auth/login", json={"username": "mfauser", "password": pw2})).json()["mfa_token"]
            assert (await c.post("/api/auth/mfa/verify", json={"mfa_token": tok, "code": recovery[0]})).status_code == 401

            # five wrong codes end the attempt
            await r.delete(*[k async for k in r.scan_iter("login_*")] or ["x"])
            tok = (await c.post("/api/auth/login", json={"username": "mfauser", "password": pw2})).json()["mfa_token"]
            codes = []
            for _ in range(5):
                codes.append((await c.post("/api/auth/mfa/verify", json={"mfa_token": tok, "code": "111111"})).status_code)
            assert all(s in (401, 429) for s in codes)
            assert (await r.get(f"mfa:pending:{tok}")) is None
            assert (await c.post("/api/auth/mfa/verify", json={"mfa_token": tok, "code": mfa.code_at(secret, int(time.time()) // 30)})).status_code == 401

            # admin list shows it; admin reset clears it and ends the sessions
            users = (await c.get("/api/admin/users")).json()
            assert [u for u in users if u["username"] == "mfauser"][0]["mfa_enabled"] is True
            assert (await c.post(f"/api/admin/users/{uid}/mfa/reset")).status_code == 200
            assert (await c.get("/api/auth/mfa/status", headers=H)).status_code == 401      # session ended

            # policy "all": the next sign-in may only enrol
            await r.delete(*[k async for k in r.scan_iter("login_*")] or ["x"])
            pr = await c.put("/api/admin/mfa-policy", json={"policy": "all"})
            assert pr.status_code == 200 and pr.json()["policy"] == "all"
            assert (await c.put("/api/admin/mfa-policy", json={"policy": "bogus"})).status_code == 422
            # a brand-new account: the forced password change hands out a new session that must STILL enrol
            assert (await c.post("/api/admin/users", json={"username": "mfanew", "password": pw, "role": "user"})).status_code == 201
            nl = (await c.post("/api/auth/login", json={"username": "mfanew", "password": pw})).json()
            assert nl["must_change_password"] is True and nl["mfa_enroll_required"] is True
            ch = await c.post("/api/auth/change-password", headers={"Authorization": "Bearer " + nl["access_token"]},
                              json={"current_password": pw, "new_password": pw2})
            assert ch.status_code == 200 and ch.json()["mfa_enroll_required"] is True
            nh = {"Authorization": "Bearer " + ch.json()["access_token"]}
            assert (await c.post("/api/auth/ws-ticket", headers=nh)).status_code == 403
            assert (await c.get("/api/auth/mfa/status", headers=nh)).json()["required"] is True
            lr = (await c.post("/api/auth/login", json={"username": "mfauser", "password": pw2})).json()
            assert lr["mfa_enroll_required"] is True
            H = {"Authorization": "Bearer " + lr["access_token"]}
            blocked = await c.get("/api/admin/mfa-policy", headers=H)                        # any other endpoint
            me = await c.get("/api/auth/me", headers=H)
            assert me.status_code == 200 and me.json()["mfa_enroll_required"] is True
            other = await c.post("/api/auth/ws-ticket", headers=H)
            assert other.status_code == 403 and other.json()["detail"] == "mfa_enrollment_required"
            del blocked
            secret = (await c.post("/api/auth/mfa/setup", headers=H)).json()["secret"].replace(" ", "")
            used = {int(time.time()) // 30}                                                  # counters already spent (replay protection)
            assert (await c.post("/api/auth/mfa/enable", headers=H, json={"code": mfa.code_at(secret, min(used))})).status_code == 200
            assert (await c.post("/api/auth/ws-ticket", headers=H)).status_code != 403       # the same session is free now
            # covered by the policy: cannot switch it off
            used.add(int(time.time()) // 30 + 1)
            dr = await c.post("/api/auth/mfa/disable", headers=H, json={"password": pw2, "code": mfa.code_at(secret, max(used))})
            assert dr.status_code == 409
            await c.put("/api/admin/mfa-policy", json={"policy": "off"})
            dr = await c.post("/api/auth/mfa/disable", headers=H, json={"password": "wrong", "code": mfa.code_at(secret, int(time.time()) // 30 + 1)})
            assert dr.status_code == 400
            # a code of the accepted window (now -1 .. +1) not spent above: a 30-second boundary passed during the test no longer matters
            now_c = int(time.time()) // 30
            fresh = next(k for k in (now_c - 1, now_c, now_c + 1) if k not in used)
            dr = await c.post("/api/auth/mfa/disable", headers=H, json={"password": pw2, "code": mfa.code_at(secret, fresh)})
            assert dr.status_code == 200, dr.text
            lr = (await c.post("/api/auth/login", json={"username": "mfauser", "password": pw2})).json()
            assert "access_token" in lr and not lr.get("mfa_required")
        await r.aclose()
        await engine.dispose()
    asyncio.run(go())
