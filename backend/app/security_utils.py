# backend/security_utils.py
"""
Security helpers used by the login/change-password flow:

  1. Password strength validation (shared by signup, admin-create,
     admin-reset, and self-service change -- one function, one set of
     rules, so the requirement can never drift between code paths).
  2. Redis-backed login rate limiting (fixed window, per username+IP).
  3. Captcha verification (hCaptcha). If no captcha secret is configured
     in AppConfig, captcha is skipped and a warning is logged once --
     this keeps local/dev setups working without forcing captcha keys,
     while production deployments that configure it get real protection.

None of this talks to Postgres directly except where noted -- rate
limiting and captcha config live in Redis/AppConfig, not the users table,
so a login attempt never needs more than one Redis round trip before the
password check.
"""
import re
import hashlib
import hmac
import secrets
import logging
import httpx
from typing import NamedTuple, Optional, Tuple

logger = logging.getLogger(__name__)

MIN_PASSWORD_LENGTH = 10
# BOUNDS (2026-09, input-hardening pass): every password field in the app
# (signup, admin-create, admin-reset, self-service change) funnels through
# this one function -- but until now it only ever enforced a MINIMUM
# length, never a maximum, on any of those paths, nor on username. A
# password/username with no upper bound is not just a UX gap: it's stored
# and hashed (bcrypt via passlib) with no size check anywhere before that
# point, and bcrypt itself only ever uses the first 72 BYTES of its input
# -- anything past that is silently pointless for the user and, depending
# on the passlib backend version, some raise outright rather than
# truncate. 24 keeps every password comfortably under that 72-byte cliff
# (even multi-byte UTF-8 characters) while still allowing genuinely strong
# passphrases, and matches the same ceiling applied to username and to
# every hub/DB config credential field for consistency across the app.
MAX_PASSWORD_LENGTH = 24
MIN_USERNAME_LENGTH = 3
MAX_USERNAME_LENGTH = 16
PASSWORD_HISTORY_DEPTH = 5

LOGIN_MAX_ATTEMPTS = 3
LOGIN_WINDOW_SECONDS = 15 * 60          # 15 minutes -- window for counting attempts toward the 3-strike limit
LOGIN_LOCKOUT_MAX_SECONDS = 15 * 60      # ceiling of the escalating lockout
LOGIN_LOCKOUT_SECONDS = int(__import__('os').getenv('LOGIN_LOCKOUT_SECONDS', '10'))   # set 300 in .env for a flat 5-minute first lock; default
#                                        lock for 10 seconds once tripped (was 15 minutes -- request: "900 seconds is a lot")
CAPTCHA_REQUIRED_AFTER_ATTEMPTS = 1     # show captcha starting right after the FIRST wrong password (was after the 2nd)

# PER-IP LIMITER (2026-10, captcha-bypass fix). The counters above are keyed
# "<username>|<ip>", so a failed attempt as "bob1" left "alice|<ip>" at zero:
# typing a wrong username and then the right one skipped the captcha entirely
# (and username-spraying from one IP was never throttled at all). A second
# counter keyed by the IP alone closes that: any failure from an address
# makes the NEXT attempt from it need a captcha, whatever username it uses.
LOGIN_IP_MAX_ATTEMPTS = 10              # failures from one IP (any usernames) inside the window before an IP lockout
LOGIN_IP_LOCKOUT_SECONDS = 60


class PasswordPolicyError(ValueError):
    pass


def validate_password_strength(password: str, username: Optional[str] = None) -> None:
    """
    Shared password policy. Raises PasswordPolicyError with a human-readable
    message on failure. Used by UserCreate validation, admin reset, and
    self-service change -- so the rule can never differ between code paths.
    """
    if len(password) < MIN_PASSWORD_LENGTH:
        raise PasswordPolicyError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise PasswordPolicyError(f"Password must be at most {MAX_PASSWORD_LENGTH} characters")
    if not re.search(r"[a-z]", password):
        raise PasswordPolicyError("Password must contain a lowercase letter")
    if not re.search(r"[A-Z]", password):
        raise PasswordPolicyError("Password must contain an uppercase letter")
    if not re.search(r"\d", password):
        raise PasswordPolicyError("Password must contain a digit")
    if not re.search(r"[^a-zA-Z0-9]", password):
        raise PasswordPolicyError("Password must contain a symbol")
    if username and username.lower() in password.lower():
        raise PasswordPolicyError("Password must not contain the username")
    from common_passwords import is_common_password
    if is_common_password(password, username):
        raise PasswordPolicyError("Password is too common or easy to guess; choose something less predictable")


def validate_username(username: str) -> None:
    """
    Shared username policy (2026-09). Previously only lived inline as a
    Pydantic @validator on UserCreate -- which meant it only ever ran on
    user CREATION. PUT /api/admin/users/{id} (user editing) takes a raw
    dict, not that model, so a username change via the Edit User modal
    went completely unvalidated: no minimum, no maximum, not even the
    alphanumeric check, relying entirely on the DB's VARCHAR(50) column to
    reject anything too long -- ungracefully, as a raw 500. Pulled out
    here so both the create path (UserCreate's validator, below) and the
    update path (main.py's update_user) call the exact same rule, the
    same way password policy already does.
    """
    if len(username) < MIN_USERNAME_LENGTH:
        raise PasswordPolicyError(f"Username must be at least {MIN_USERNAME_LENGTH} characters")
    if len(username) > MAX_USERNAME_LENGTH:
        raise PasswordPolicyError(f"Username must be at most {MAX_USERNAME_LENGTH} characters")
    if not (username.isascii() and username.isalnum() and username == username.lower()):
        raise PasswordPolicyError("Username may contain only lowercase English letters and digits")


# =============================================================================
# LOGIN RATE LIMITING (Redis fixed-window + explicit lockout flag)
# =============================================================================

def _rate_key(identifier: str) -> str:
    return f"login_attempts:{identifier}"


def _lock_key(identifier: str) -> str:
    return f"login_locked:{identifier}"


async def get_login_attempt_state(redis_client, identifier: str, max_attempts: int = LOGIN_MAX_ATTEMPTS) -> Tuple[int, bool, int]:
    """
    Returns (attempt_count, is_locked, lock_ttl_seconds).
    `identifier` should combine username + client IP (e.g. "alice|1.2.3.4")
    so a locked-out username from one IP doesn't block a different network,
    while still stopping a single attacker hammering one account.
    """
    if not redis_client:
        return 0, False, 0
    locked_ttl = await redis_client.ttl(_lock_key(identifier))
    if locked_ttl and locked_ttl > 0:
        return max_attempts, True, locked_ttl
    raw = await redis_client.get(_rate_key(identifier))
    count = int(raw) if raw else 0
    return count, False, 0


async def register_failed_login(
    redis_client, identifier: str,
    max_attempts: int = LOGIN_MAX_ATTEMPTS, lockout_seconds: int = LOGIN_LOCKOUT_SECONDS,
) -> Tuple[int, bool]:
    """Increment the failed-attempt counter; lock out once the max is hit."""
    if not redis_client:
        return 0, False
    key = _rate_key(identifier)
    pipe = redis_client.pipeline()
    pipe.incr(key)
    pipe.expire(key, LOGIN_WINDOW_SECONDS)
    results = await pipe.execute()
    count = results[0]
    locked = False
    if count >= max_attempts:
        # escalating lockout: every repeated lockout inside an hour triples the wait (10 s, 30 s, 90 s, 4.5 min ... capped at 15 min),
        # so a slow online guessing run stops being worth it while one honest typo costs ten seconds
        skey = f"login_strikes:{identifier}"
        pipe = redis_client.pipeline()
        pipe.incr(skey)
        pipe.expire(skey, 3600)
        strikes = int((await pipe.execute())[0])
        wait = min(lockout_seconds * (3 ** max(0, strikes - 1)), LOGIN_LOCKOUT_MAX_SECONDS)
        await redis_client.set(_lock_key(identifier), "1", ex=wait)
        await redis_client.delete(key)
        locked = True
    return count, locked


async def reset_login_attempts(redis_client, identifier: str) -> None:
    if not redis_client:
        return
    await redis_client.delete(_rate_key(identifier))
    await redis_client.delete(_lock_key(identifier))
    await redis_client.delete(f"login_strikes:{identifier}")


# ---- combined (username|ip) + (ip) gate used by POST /api/auth/login ------
# Usernames are validated alphanumeric, so a key starting with "@" can never
# collide with a "<username>|<addr>" identifier.

def _user_ident(username: str, ip: str) -> str:
    return f"{username}|{ip}"


def _ip_ident(ip: str) -> str:
    return f"@ip|{ip}"


class LoginGate(NamedTuple):
    captcha_required: bool
    locked: bool
    lock_ttl: int


async def check_login_gate(redis_client, username: str, ip: str) -> LoginGate:
    """What the login endpoint must enforce BEFORE looking at the password.

    captcha is required once EITHER this username+IP pair OR the IP as a whole
    has a recorded failure; a lockout on either counter blocks the attempt."""
    u_count, u_locked, u_ttl = await get_login_attempt_state(redis_client, _user_ident(username, ip))
    i_count, i_locked, i_ttl = await get_login_attempt_state(
        redis_client, _ip_ident(ip), max_attempts=LOGIN_IP_MAX_ATTEMPTS
    )
    return LoginGate(
        captcha_required=max(u_count, i_count) >= CAPTCHA_REQUIRED_AFTER_ATTEMPTS,
        locked=u_locked or i_locked,
        lock_ttl=max(u_ttl, i_ttl),
    )


async def note_login_failure(redis_client, username: str, ip: str) -> Tuple[int, bool]:
    """Record a failed attempt (wrong password, unknown user OR wrong captcha)
    on both counters. Returns (username+ip count, locked)."""
    count, locked = await register_failed_login(redis_client, _user_ident(username, ip))
    _, ip_locked = await register_failed_login(
        redis_client, _ip_ident(ip),
        max_attempts=LOGIN_IP_MAX_ATTEMPTS, lockout_seconds=LOGIN_IP_LOCKOUT_SECONDS,
    )
    return count, (locked or ip_locked)


async def note_login_success(redis_client, username: str, ip: str, captcha_passed: bool) -> None:
    """Clear the username+IP counter always. The IP-wide counter is cleared
    only when a captcha was actually solved on this request -- otherwise one
    valid account could be used to wipe the evidence of a guessing run."""
    await reset_login_attempts(redis_client, _user_ident(username, ip))
    if captcha_passed:
        await reset_login_attempts(redis_client, _ip_ident(ip))


# =============================================================================
# CAPTCHA (hCaptcha)
# =============================================================================

_captcha_warned = False


async def verify_captcha(token: Optional[str], secret_key: Optional[str], ip: Optional[str] = None) -> Optional[bool]:
    """
    Verifies an hCaptcha response token server-side. If `secret_key` is not
    configured (AppConfig key 'captcha_secret_key' unset), captcha is
    considered disabled and this returns True (logged once) so local/dev
    deployments aren't forced to set up a captcha provider.
    """
    global _captcha_warned
    if not secret_key:
        if not _captcha_warned:
            logger.warning(
                "⚠️  Captcha secret key not configured (Configuration tab → "
                "System Configuration → Captcha). Login captcha is DISABLED. "
                "Set a key there to enable it."
            )
            _captcha_warned = True
        return True

    if not token:
        return False

    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post(
                "https://hcaptcha.com/siteverify",
                data={"secret": secret_key, "response": token, **({"remoteip": ip} if ip else {})},
            )
            data = resp.json()
            return bool(data.get("success"))
    except Exception as e:
        logger.error(f"Captcha verification request failed: {e}")
        # Never let the login through unchecked: None tells the caller the provider is unreachable, and the login falls back to
        # the self-hosted picture challenge (an air-gapped network must not lock everybody out after one typo).
        return None


# =============================================================================
# SIMPLE CAPTCHA (self-hosted fallback, no external provider/keys needed)
# =============================================================================
# hCaptcha above requires an admin to configure CAPTCHA_SITE_KEY/SECRET_KEY
# from an external provider account. Until that's done, login had NO
# captcha protection at all after repeated failures. This gives every
# deployment a working captcha out of the box: a small arithmetic
# challenge, generated and checked entirely server-side via Redis -- no
# signup, no external network call, no config required. If an admin DOES
# configure a real hCaptcha key later, that takes over automatically (see
# main.py's /api/auth/captcha-config) since it's a stronger real-world
# defense against automated bots; this is a reasonable baseline until then.

SIMPLE_CAPTCHA_TTL_SECONDS = 5 * 60  # challenge expires if not answered in 5 minutes
CAPTCHA_ISSUE_PER_MINUTE = 30        # pictures one address may ask for per minute (each is a Redis key until it expires)


def _simple_captcha_key(challenge_id: str) -> str:
    return f"simple_captcha:{challenge_id}"


def _answer_digest(challenge_id: str, code: str) -> str:
    # only a digest is stored: whoever can read Redis cannot answer a pending challenge from it
    return hashlib.sha256(f"{challenge_id}:{code}".encode()).hexdigest()


class CaptchaRateLimited(Exception):
    pass


async def generate_simple_captcha(redis_client, ip: str = "") -> Tuple[str, str]:
    """A new picture challenge bound to the caller's address: (challenge_id, SVG data URI). The code itself is never sent."""
    import captcha_image
    if redis_client and ip:
        rk = f"captcha_issue:{ip}"
        pipe = redis_client.pipeline()
        pipe.incr(rk)
        pipe.expire(rk, 60)
        if int((await pipe.execute())[0]) > CAPTCHA_ISSUE_PER_MINUTE:
            raise CaptchaRateLimited()
    code = captcha_image.new_code()
    challenge_id = secrets.token_urlsafe(18)
    if redis_client:
        await redis_client.set(_simple_captcha_key(challenge_id), f"{ip}|{_answer_digest(challenge_id, code)}", ex=SIMPLE_CAPTCHA_TTL_SECONDS)
    return challenge_id, captcha_image.data_uri(captcha_image.render(code))


async def verify_simple_captcha(redis_client, challenge_id: Optional[str], answer: Optional[str], ip: str = "") -> bool:
    """One-shot: the challenge is taken and deleted in ONE atomic step (two parallel requests cannot both use it), must be answered
    from the address it was issued to, and is compared in constant time."""
    import captcha_image
    if not redis_client or not challenge_id or answer is None or len(challenge_id) > 64:
        return False
    key = _simple_captcha_key(challenge_id)
    pipe = redis_client.pipeline(transaction=True)
    pipe.get(key)
    pipe.delete(key)
    stored = (await pipe.execute())[0]
    if stored is None:
        return False
    stored = stored.decode() if isinstance(stored, (bytes, bytearray)) else str(stored)
    bound_ip, _, digest = stored.rpartition("|")
    if ip and bound_ip and bound_ip != ip:
        return False
    return hmac.compare_digest(digest, _answer_digest(challenge_id, captcha_image.normalize(answer)))
