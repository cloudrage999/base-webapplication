"""Test users of the simulated stack: the administrator (KIT_USER / KIT_PW) and a plain user "dana" (KIT_DANA_PW).
Idempotent: resets their passwords and roles every time."""
import asyncio, os
from sqlalchemy import text
from database import engine
from auth import _hash_password_sync as hash_pw

USERS = [(os.environ.get('KIT_USER', 'admin'), 'admin', os.environ.get('KIT_PW', 'Test#Admin2026x')),
         ('dana', 'user', os.environ.get('KIT_DANA_PW', 'Dana#Pass2026'))]


async def main():
    async with engine.begin() as c:
        for u, role, pw in USERS:
            await c.execute(text("""INSERT INTO users (username, password_hash, role, is_active, must_change_password)
                VALUES (:u, :h, :r, true, false) ON CONFLICT (username) DO UPDATE SET password_hash = :h, role = :r, is_active = true,
                must_change_password = false"""), {"u": u, "h": hash_pw(pw), "r": role})
    print('users ready:', ', '.join(u for u, *_ in USERS))

asyncio.run(main())
