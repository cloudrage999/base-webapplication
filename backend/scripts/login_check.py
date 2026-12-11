#!/usr/bin/env python3
"""login_check.py -- explains WHY a login fails, without changing anything.

    ./manage.sh login-check <username>

Prints: whether the user exists (exact spelling and near matches that differ only by case/whitespace), active flag,
must_change_password, hash format, and whether a login lockout is active. With --password (read from the terminal, never
echoed or logged) it also says whether that password matches the stored hash.
"""
import argparse, asyncio, getpass, os, sys

for _p in (os.getcwd(), "/app", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")):
    if os.path.isfile(os.path.join(_p, "database.py")) and _p not in sys.path:
        sys.path.insert(0, _p)

from sqlalchemy import select, func
from database import AsyncSessionLocal
from models import User


async def main(name, ask_pw):
    async with AsyncSessionLocal() as db:
        total = (await db.execute(select(func.count()).select_from(User))).scalar()
        print(f"users in this database: {total}")
        exact = (await db.execute(select(User).where(User.username == name))).scalar_one_or_none()
        near = (await db.execute(select(User).where(func.lower(func.trim(User.username)) == name.strip().lower()))).scalars().all()
        if not exact:
            print(f"NO user named exactly {name!r}  (login compares the exact spelling, case-sensitive)")
            for u in near:
                print(f"   similar: {u.username!r}  <- log in with exactly this spelling")
            if not near:
                print("   no similar name either: the account was created in a DIFFERENT database, or not at all")
            return 1
        h = u_h = exact.password_hash or ""
        print(f"user {exact.username!r}: id={exact.id} role={exact.role} active={exact.is_active} must_change_password={exact.must_change_password}")
        print(f"hash: {'bcrypt' if h.startswith(('$2a$', '$2b$', '$2y$')) else 'NOT bcrypt'} length={len(h)}")
        if not exact.is_active:
            print("-> account is DISABLED (login would say 'Account is disabled')")
        if ask_pw:
            from auth import _verify_password_sync
            pw = getpass.getpass("password to test (not shown): ")
            print("password MATCHES the stored hash" if _verify_password_sync(pw, h) else "password does NOT match the stored hash")
    try:
        from auth import ctl
        r = ctl()
        if r is not None:
            keys = [k async for k in r.scan_iter(match=f"*{name}*", count=200) if "login" in k or "captcha" in k][:10]
            print("login gate keys:", keys or "none (no lockout / failure counter for this name)")
    except Exception as e:
        print(f"(could not read the login gate: {e})")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("username"); ap.add_argument("--password", action="store_true")
    a = ap.parse_args()
    sys.exit(asyncio.run(main(a.username, a.password)))
