"""Profile save (the avatar 500 report) on a real Postgres."""
import os, sys
sys.path.insert(0, os.path.dirname(__file__))
import test_workspace as W
from fastapi import FastAPI
import httpx
from auth import get_current_user
from workspace import profile as prof

pytestmark = W.pytestmark


async def prep():
    e = await W.env()
    # the real users table has these two columns; the shared test stub does not
    await e.sql("ALTER TABLE users ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ DEFAULT NOW()")
    await e.sql("ALTER TABLE users ADD COLUMN IF NOT EXISTS last_login TIMESTAMPTZ")
    return e


def client(uid, name, role="user"):
    app = FastAPI(); app.include_router(prof.router)
    app.dependency_overrides[get_current_user] = lambda: {"user_id": uid, "username": name, "role": role}
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def test_profile_save_roundtrip():
    async def go():
        await prep()
        c = client(2, "ann")
        for emo in ["", "😀", "🧑‍💻", "🛡️", "❄️"]:
            r = await c.put("/api/workspace/profile", json={"display_name": "Ann", "job_title": "QA", "bio": "hi", "avatar_emoji": emo, "avatar_color": "#7c3aed"})
            assert r.status_code == 200, (emo, r.status_code, r.text)
            assert r.json()["avatar_emoji"] == emo
        g = await c.get("/api/workspace/profile")
        assert g.status_code == 200, g.text
    W.run(go())


PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360000002000001e221bc330000000049454e44ae426082")


def test_avatar_picture_roundtrip_and_limits():
    async def go():
        await prep()
        c = client(2, "ann"); other = client(3, "bob")
        assert (await c.get("/api/workspace/profile")).json()["avatar_ver"] == 0
        assert (await other.get("/api/workspace/profiles/2/avatar")).status_code == 404
        r = await c.put("/api/workspace/profile/avatar", content=PNG, headers={"content-type": "image/png"})
        assert r.status_code == 200 and r.json()["avatar_ver"] > 0, r.text
        g = await other.get("/api/workspace/profiles/2/avatar")                      # anyone signed in may see it
        assert g.status_code == 200 and g.content == PNG and g.headers["content-type"] == "image/png"
        assert g.headers["x-content-type-options"] == "nosniff"
        # the Content-Type header is never trusted; non-pictures and SVG are refused
        assert (await c.put("/api/workspace/profile/avatar", content=b"<svg onload=alert(1)/>", headers={"content-type": "image/png"})).status_code == 415
        assert (await c.put("/api/workspace/profile/avatar", content=b"hello world not a picture")).status_code == 415
        assert (await c.put("/api/workspace/profile/avatar", content=b"")).status_code == 400
        # 2 MB stored limit (exactly 2 MB is fine, one byte more is not)
        big = PNG + b"\0" * (2 * 1024 * 1024 - len(PNG))
        assert (await c.put("/api/workspace/profile/avatar", content=big)).status_code == 200
        assert (await c.put("/api/workspace/profile/avatar", content=big + b"\0")).status_code == 413
        r = await c.delete("/api/workspace/profile/avatar")
        assert r.status_code == 200 and r.json()["avatar_ver"] == 0
        assert (await other.get("/api/workspace/profiles/2/avatar")).status_code == 404
    W.run(go())
