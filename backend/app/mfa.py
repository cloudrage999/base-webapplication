"""Multi-factor sign-in: time-based one-time codes (TOTP, RFC 6238: HMAC-SHA1, 6 digits, 30 s), recovery codes, and the policy.

* The secret (20 random bytes, base32) is stored encrypted with ENCRYPTION_KEY; it is shown once, during enrolment.
* A code is accepted for the current 30-second step and one step either side (clock drift), and each step only once per
  user (a code seen on the wire cannot be replayed).
* 10 recovery codes (xxxx-xxxx) are shown once at enrolment; only their SHA-256 hashes are stored; each works once.
* Policy (app setting MFA_REQUIRED): "off" | "admins" | "all". A person the policy covers who has not enrolled signs in to a
  restricted session that can only reach the enrolment endpoints, like the forced password change.
"""
import base64
import hashlib
import hmac
import json
import re
import secrets
import struct
import time
from typing import List, Optional, Tuple
from urllib.parse import quote

STEP, DIGITS, WINDOW = 30, 6, 1
ISSUER = "Market Simulator"


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _key(secret: str) -> bytes:
    s = secret.strip().replace(" ", "").upper()
    return base64.b32decode(s + "=" * (-len(s) % 8))


def code_at(secret: str, step: int) -> str:
    mac = hmac.new(_key(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    o = mac[-1] & 0x0F
    n = (struct.unpack(">I", mac[o:o + 4])[0] & 0x7FFFFFFF) % 10 ** DIGITS
    return str(n).zfill(DIGITS)


def matching_step(secret: str, code: str, now: Optional[float] = None) -> Optional[int]:
    """The time step the code belongs to (current +/- WINDOW), or None."""
    code = (code or "").strip().replace(" ", "")
    if len(code) != DIGITS or not code.isdigit():
        return None
    t = int((now if now is not None else time.time()) // STEP)
    for s in range(t - WINDOW, t + WINDOW + 1):
        if hmac.compare_digest(code_at(secret, s), code):
            return s
    return None


def otpauth_uri(secret: str, username: str) -> str:
    label = quote(f"{ISSUER}:{username}")
    return f"otpauth://totp/{label}?secret={secret}&issuer={quote(ISSUER)}&algorithm=SHA1&digits={DIGITS}&period={STEP}"


def new_recovery_codes(n: int = 10) -> Tuple[List[str], str]:
    """(codes to show once, JSON of their hashes to store)."""
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"                 # no 0/o, 1/l/i
    codes = ["".join(secrets.choice(alphabet) for _ in range(4)) + "-" + "".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(n)]
    return codes, json.dumps([_h(c) for c in codes])


def _h(code: str) -> str:
    return hashlib.sha256(re.sub(r"[\s-]", "", code or "").lower().encode()).hexdigest()


def use_recovery_code(stored: Optional[str], code: str) -> Tuple[bool, Optional[str], int]:
    """(accepted, the remaining hashes as JSON, how many remain)."""
    try:
        hashes = json.loads(stored or "[]")
    except ValueError:
        hashes = []
    h = _h(code)
    for i, x in enumerate(hashes):
        if hmac.compare_digest(x, h):
            rest = hashes[:i] + hashes[i + 1:]
            return True, json.dumps(rest), len(rest)
    return False, stored, len(hashes)


def looks_like_recovery(code: str) -> bool:
    c = re.sub(r"[\s-]", "", code or "")
    return len(c) == 8 and not c.isdigit()


async def not_replayed(redis_client, user_id: int, step: int, secret: str = "") -> bool:
    """True the first time this user's code for this step (of this secret) is used (SET NX while the code is valid).
    The secret takes part so a NEW secret (after a reset) is not refused for codes of the old one."""
    if redis_client is None:
        return True
    tag = hashlib.sha256(secret.encode()).hexdigest()[:12] if secret else "-"
    return bool(await redis_client.set(f"mfa:used:{user_id}:{tag}:{step}", "1", nx=True, ex=STEP * (2 * WINDOW + 2)))


def policy_covers(policy: str, role: str) -> bool:
    return policy == "all" or (policy == "admins" and role == "admin")
