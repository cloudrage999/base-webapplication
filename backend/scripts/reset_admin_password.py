#!/usr/bin/env python3
"""
reset_admin_password.py -- break-glass recovery for the 'admin' account ONLY.

Run it through the host wrapper (it needs a real terminal, because you TYPE the new password):

    ./manage.sh reset-admin

Security design
  * No default or well-known password exists any more. The operator types the new password at a hidden prompt
    (twice). It is never a command-line argument, environment variable, file or log line, so it cannot show up in
    `ps`, shell history, docker inspect or the audit trail. Piped / non-interactive stdin is refused.
  * The same password policy as the web app (security_utils.validate_password_strength: length, lower, upper, digit,
    symbol, must not contain the username). A weak or mismatching entry is re-asked (3 tries, then abort).
  * ONLY the user named 'admin' can be changed; the script takes no username argument. Other accounts are never read
    or written. If 'admin' exists with another role the role is restored to 'admin' (and the line says so); if it
    does not exist at all it is created (fresh/broken deployment).
  * The row is updated in place (id / history / audit trail preserved); the account is re-activated and
    must_change_password is cleared because the operator just chose the password themselves.
  * Everything that could still let an old holder in is cut: Redis login-lockout counters (so the reset is usable),
    every session token and every remembered device of 'admin'.
  * An audit-log entry (event 'admin_password_reset_cli', no secret in it) records the reset, so an unexpected one
    is visible in the Admin panel's audit log.
  * Requires a confirmation (done by manage.sh: type RESET); physical/host access with docker rights is the trust
    boundary of this tool, exactly like having root on the server.
"""
import getpass
import asyncio
import os
import sys
from datetime import datetime

# The script lives in /opt/scripts but the application modules (database, auth, models)
# are flattened into the image's WORKDIR (/app). Python only puts the SCRIPT's folder on
# sys.path, so without this the imports below fail with ModuleNotFoundError.
for _p in (os.getcwd(), "/app", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")):
    if os.path.isfile(os.path.join(_p, "database.py")) and _p not in sys.path:
        sys.path.insert(0, _p)

from sqlalchemy import select
from database import AsyncSessionLocal
import auth
from auth import hash_password
from models import User
import audit_log
from security_utils import validate_password_strength, PasswordPolicyError

ADMIN = "admin"


def ask_password() -> str:
    """Hidden prompt, twice, policy-checked. Aborts after 3 failed attempts."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        sys.exit("This needs an interactive terminal (you type the new password). Run:  ./manage.sh reset-admin")
    print("Choose the new password for 'admin' (typing is hidden).")
    print("Rules: 10-24 characters, with a lowercase letter, an uppercase letter, a digit and a symbol.")
    for attempt in range(1, 4):
        p1 = getpass.getpass("  New password:     ")
        try:
            validate_password_strength(p1, ADMIN)
        except PasswordPolicyError as e:
            print(f"  x {e}  (try {attempt}/3)")
            continue
        if getpass.getpass("  Repeat password:  ") != p1:
            print(f"  x the two entries differ  (try {attempt}/3)")
            continue
        return p1
    sys.exit("Aborted: no valid password entered. Nothing was changed.")


async def reset_admin_password(password: str):
    new_hash = await hash_password(password)
    async with AsyncSessionLocal() as db:
        admin = (await db.execute(select(User).where(User.username == ADMIN))).scalar_one_or_none()
        if admin:
            note = ""
            if admin.role != "admin":
                note = " (role was '%s': restored to admin)" % admin.role; admin.role = "admin"
            admin.password_hash = new_hash
            admin.must_change_password = False      # the operator just chose it; no shared default exists
            admin.is_active = True
            admin.updated_at = datetime.utcnow()
            await db.commit()
            uid = admin.id
            print(f"OK  password of the existing 'admin' account changed (id={uid}){note}.")
        else:
            u = User(username=ADMIN, password_hash=new_hash, role="admin", is_active=True, must_change_password=False)
            db.add(u); await db.commit(); await db.refresh(u); uid = u.id
            print("OK  'admin' did not exist: created it.")

    # Locked out is the whole point of break-glass: clear the Redis login lockouts, end every old session and device.
    try:
        await auth.init_redis()
        c = auth.ctl()
        if c is not None:
            cleared = 0
            for pat in ("login_*:admin|*", "login_*:@ip|*", "login_*:device-login|*"):
                async for k in c.scan_iter(match=pat, count=500):
                    await c.unlink(k); cleared += 1
            r = await auth.revoke_all_user_access(uid)
            print(f"    cleared {cleared} login-lockout counter(s); ended {r['sessions']} session(s) and {r['devices']} remembered device(s).")
        else:
            print("    (Redis not reachable: lockouts and old sessions were NOT cleared -- run this again once Redis is up.)")
    except Exception as e:
        print(f"    (could not clear lockouts/sessions in Redis: {e}. Run again once Redis is reachable.)")

    try:
        await audit_log.write_audit(uid, ADMIN, "admin_password_reset_cli", detail="break-glass reset from the server terminal", severity="warning")
    except Exception as e:
        print(f"    (audit entry could not be written: {e})")

    print("\n    Log in as 'admin' with the password you just typed.")
    print("    No other account was touched.")


def main():
    pw = ask_password()
    try:
        asyncio.run(reset_admin_password(pw))
    finally:
        pw = None


if __name__ == "__main__":
    main()
