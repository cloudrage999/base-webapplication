"""Per-hub profiles: named presets for the window and the rate limits, plus the validation rules for them.

A profile is a convenience for the hub config form (and for API clients that send only `profile`): it fills in
window_size / rate_limit / rate_burst / rate_mode when they are not given. What is stored is the resulting
numbers, so a later change of a preset never silently changes a saved hub.
"""
from typing import Optional

# window_size None = use the global MMTP_WINDOW_SIZE.
PROFILES = {
    "custom": {"label": "Custom", "window_size": None, "rate_limit": 0, "rate_burst": 0, "rate_mode": "shape",
               "description": "Nothing preset: the global window, no rate limit."},
    "app": {"label": "APP-like (bulk)", "window_size": 10000, "rate_limit": 0, "rate_burst": 0, "rate_mode": "shape",
            "description": "A large window and no rate limit, like an application-to-application feed."},
    "cap": {"label": "CAP-like (paced)", "window_size": 50, "rate_limit": 15, "rate_burst": 15, "rate_mode": "shape",
            "description": "A small window and about 15 orders/second, like a trading-terminal session."},
}

WINDOW_MIN, WINDOW_MAX = 1, 100000
RATE_MAX = 1_000_000
RATE_MODES = ("shape", "refuse")


def preset(name: str) -> dict:
    p = PROFILES.get(name)
    if p is None:
        raise ValueError(f"unknown profile '{name}' (one of: {', '.join(PROFILES)})")
    return {k: v for k, v in p.items() if k not in ("label", "description")}


def resolve(profile: str, window_size: Optional[int], rate_limit: Optional[int], rate_burst: Optional[int],
            rate_mode: Optional[str]) -> dict:
    """Explicit values win; anything left out (None) comes from the profile."""
    base = preset(profile or "custom")
    out = {
        "window_size": base["window_size"] if window_size is None else window_size,
        "rate_limit": base["rate_limit"] if rate_limit is None else rate_limit,
        "rate_burst": base["rate_burst"] if rate_burst is None else rate_burst,
        "rate_mode": base["rate_mode"] if rate_mode is None else rate_mode,
    }
    validate(**out)
    return out


def validate(window_size, rate_limit, rate_burst, rate_mode, hub_rate_limit=0) -> None:
    if window_size is not None and not (WINDOW_MIN <= window_size <= WINDOW_MAX):
        raise ValueError(f"window_size must be {WINDOW_MIN}..{WINDOW_MAX} (or empty for the global default)")
    for name, v in (("rate_limit", rate_limit), ("rate_burst", rate_burst), ("hub_rate_limit", hub_rate_limit)):
        if not (0 <= int(v) <= RATE_MAX):
            raise ValueError(f"{name} must be 0..{RATE_MAX} (0 = unlimited)")
    if rate_mode not in RATE_MODES:
        raise ValueError(f"rate_mode must be one of {RATE_MODES}")


# The bundled loopback hub (tools/hubd/internal/loopback): a hub that answers its own orders. Reachable only on the
# compose network, so the host name is the compose service name. Any username/password is accepted.
LOOPBACK_PRESET = {
    "hub_name": "loopback", "server_ip": "loopback", "sender_port": 20010, "receiver_port": 20020,
    "sender_username": "LOOP", "receiver_username": "LOOP", "sender_password": "loopback", "receiver_password": "loopback",
    "profile": "app",
    "note": "Start it with: docker compose --profile loopback up -d loopback. Set LOOPBACK_MODE=ack|fill|reject|echo|drop "
            "and LOOPBACK_DELAY (e.g. 5ms) in docker/.env. It measures this application, not a real hub.",
}
