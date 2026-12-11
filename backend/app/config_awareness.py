"""Config-change awareness: which edits of a hub config a LIVE session already has, which need a reconnect.

A session captures a snapshot of its hub config when it connects. When the config is saved again:
  * LIVE fields (rate limits, rate mode, fault-injection opt-in, profile label) are applied to the running session at once;
  * RECONNECT fields (address, ports, logins, window) cannot change under an open socket: the session is marked
    stale (config_version differs) and the user is told to reconnect.
Passwords are compared by a fingerprint of the decrypted value and only ever reported by name ("sender_password" / "receiver_password").
"""
import hashlib
import json

RECONNECT_FIELDS = ("server_ip", "sender_port", "receiver_port", "sender_username", "receiver_username",
                    "sender_password", "receiver_password", "window_size")
LIVE_FIELDS = ("rate_limit", "rate_burst", "hub_rate_limit", "rate_mode", "allow_fault_injection", "profile")
_PASSWORDS = ("sender_password", "receiver_password")


def _password_fingerprint(config, field: str):
    """Fingerprint of the PLAINTEXT password. The stored value is Fernet-encrypted with a random IV, so the same password
    encrypts differently on every save: comparing ciphertexts would report a password change on every save."""
    enc = getattr(config, field + "_encrypted", None)
    if not enc:
        return ""
    try:
        from config import settings
        plain = settings.decrypt_password(enc)
    except Exception:
        plain = enc            # undecryptable (key changed): compare the raw value
    return hashlib.sha256(("pw:" + plain).encode()).hexdigest()[:16]


def snapshot(config) -> dict:
    snap = {f: getattr(config, f, None) for f in RECONNECT_FIELDS + LIVE_FIELDS if f not in _PASSWORDS}
    for f in _PASSWORDS:
        snap[f] = _password_fingerprint(config, f)
    return snap


def version(snap: dict) -> str:
    """Short hash of the fields a reconnect would change (what 'the config this session runs on' means)."""
    blob = json.dumps({f: snap.get(f) for f in RECONNECT_FIELDS}, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:12]


def diff(applied: dict, current: dict) -> dict:
    """{'reconnect': [...], 'live': [...]} - names of fields that differ."""
    return {
        "reconnect": [f for f in RECONNECT_FIELDS if applied.get(f) != current.get(f)],
        "live": [f for f in LIVE_FIELDS if applied.get(f) != current.get(f)],
    }
