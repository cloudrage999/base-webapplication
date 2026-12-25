#!/usr/bin/env python3
"""slotsctl.py -- one number decides how many backend slots exist; everything else is generated from it.

  python3 slotsctl.py status              show current N and what the host could carry
  python3 slotsctl.py recommend           print the recommended N for THIS host (cores / RAM)
  python3 slotsctl.py sync [--dry|--apply]      size the count for THIS host by the policy SLOTS=auto|N|keep (docker/.env); install and update run it
  python3 slotsctl.py set 8|auto          rewrite compose / nginx / prometheus / override for N backends
  python3 slotsctl.py autoscale [--apply] [--once]
                                          watch the live placement heartbeats and (with --apply) grow or shrink N
                                          with draining; without --apply it only prints what it would do

Why slots at all: a user's long-lived sessions (WebSockets, remote terminals) live in one backend process, so nginx pins a user to a slot (see nginx.conf).
Capacity therefore grows by adding slots. Hand-editing five files per slot was the "why 4, why not 8?" problem: now
`set N` regenerates the marked regions (`>>> slots:*` ... `<<< slots:*`) of docker-compose.yml, nginx.conf,
prometheus.yml and docker-compose.override.yml, keeps PLACEMENT_SLOTS in sync and raises Postgres max_connections so
N backends can never exhaust it. The checked-in files are simply the output for the default N.

Sizing rule (recommend): one slot = one event loop = about one busy core and ~1.5 GB. The infrastructure (Postgres,
Redis x2, guacd, nginx, Grafana ...) is reserved 2 cores and ~6.8 GB (Redis alone is capped at 6.4 GB since hotfix 21). N = min(max(cores-2, 4), (RAM_MB-6800)//1536), clamped
to [2, 32]  (the 4 is the shipped count: a 4-core host keeps today's 4 slots; RAM still limits).
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
MIN_N, MAX_N = 2, 32
DEFAULT_N = 4                    # the shipped count: a small host is never sized BELOW it by cores alone (RAM still limits)
POOL_PER_BACKEND = 10            # DB_POOL_SIZE 5 + DB_MAX_OVERFLOW 5 (docker-compose.yml)
PG_HEADROOM = 40                 # exporters, migrations, psql, workers


# ---------------------------------------------------------------- sizing
INFRA_RESERVE_MB = 6800   # Redis cap 6400 MB (+ headroom for the AOF-rewrite fork) is part of it; was 5000 before the Redis limit grew


def host_cores() -> int:
    try:
        return len(os.sched_getaffinity(0))      # honours taskset / cgroup cpusets, unlike os.cpu_count()
    except (AttributeError, OSError):
        return os.cpu_count() or 2


def host_ram_mb() -> int:
    try:
        return int(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1048576)
    except (ValueError, OSError):
        return 8192


def recommend(cores: int | None = None, ram_mb: int | None = None) -> int:
    cores = cores if cores is not None else host_cores()
    if ram_mb is None:
        ram_mb = host_ram_mb()
    return max(MIN_N, min(MAX_N, max(cores - 2, DEFAULT_N), (ram_mb - INFRA_RESERVE_MB) // 1536))


# ---------------------------------------------------------------- pure renderers (tested)
def slot_class(n: int) -> str:
    """nginx regex alternation matching the slot numbers 1..n (no leading zeros)."""
    if n <= 9:
        return f"[1-{n}]"
    alts = ["[1-9]"]
    tens, ones = divmod(n, 10)
    if tens > 1:
        alts.append(f"[1-{tens - 1}][0-9]")
    alts.append(f"{tens}[0-{ones}]")
    return "(?:" + "|".join(alts) + ")"


def render_compose_backends(n: int) -> str:
    out = []
    for i in range(2, n + 1):
        out.append(f"  backend_{i}:\n    <<: *backend-common\n    container_name: appbase-backend-{i}\n"
                   f"    environment:\n      <<: *backend-env\n      BACKEND_SLOT: \"{i}\"\n")
    return "\n".join(out)


def render_nginx_depends(n: int) -> str:
    return "".join(f"      backend_{i}:\n        condition: service_started\n" for i in range(2, n + 1))


def render_nginx_upstreams(n: int) -> str:
    pool = "".join(f"    server backend_{i}:8000 max_fails=0;\n" for i in range(1, n + 1))
    anyp = "".join(f"    server backend_{i}:8000 max_fails=2 fail_timeout=5s;\n" for i in range(1, n + 1))
    slots = "".join(f"upstream slot_{i} {{ server backend_{i}:8000 max_fails=0; keepalive 16; }}\n" for i in range(1, n + 1))
    return ("upstream backend_pool {                      # legacy tokens: consistent hash on user\n"
            "    hash $route_key consistent;\n" + pool + "}\n"
            "upstream backend_any {                       # stateless traffic: spread by load\n"
            "    least_conn;\n" + anyp + "    keepalive 32;\n}\n" + slots)


def render_prometheus(n: int) -> str:
    return "".join(f"      - targets: [\"backend_{i}:8000\"]\n        labels: {{ slot: \"{i}\" }}\n" for i in range(1, n + 1))


def render_dev(n: int) -> str:
    return "".join(f"  backend_{i}: *dev-mounts\n" for i in range(2, n + 1))


def _swap(text: str, name: str, body: str) -> str:
    rx = re.compile(rf"(^[ \t]*(?:#|//) >>> slots:{re.escape(name)}[^\n]*\n)(.*?)(^[ \t]*(?:#|//) <<< slots:{re.escape(name)}[^\n]*$)",
                    re.S | re.M)
    if not rx.search(text):
        raise SystemExit(f"marker slots:{name} not found")
    return rx.sub(lambda m: m.group(1) + body.rstrip("\n") + "\n" + m.group(3), text, count=1)


def apply_compose(text: str, n: int) -> str:
    text = _swap(text, "backends", render_compose_backends(n))
    text = _swap(text, "nginx-depends", render_nginx_depends(n))
    ids = ",".join(str(i) for i in range(1, n + 1))
    text = re.sub(r'PLACEMENT_SLOTS: "[0-9,]+"', f'PLACEMENT_SLOTS: "{ids}"', text)
    maxc = max(100, n * POOL_PER_BACKEND + PG_HEADROOM)
    text = re.sub(r"- max_connections=\d+", f"- max_connections={maxc}", text)
    text = re.sub(r"# Postgres is not on the order hot path: .*",
                  f"# Postgres is not on the order hot path: {n} backends x (5+5) = {n * POOL_PER_BACKEND} <= max_connections ({maxc}).", text)
    return text


def apply_nginx(text: str, n: int) -> str:
    text = _swap(text, "upstreams", render_nginx_upstreams(n))
    cls = slot_class(n)
    text = re.sub(r'"~\^\(\?<s>[^\n]*?\)\\\.\\d\+\\\.\[A-Za-z0-9_-\]\+\$" slot_\$s;',
                  lambda m: f'"~^(?<s>{cls})\\.\\d+\\.[A-Za-z0-9_-]+$" slot_$s;', text)
    text = re.sub(r'"~\^\(\?<ws>[^\n]*?\)\\\.\\d\+\\\.\[A-Za-z0-9_-\]\+\$" slot_\$ws;',
                  lambda m: f'"~^(?<ws>{cls})\\.\\d+\\.[A-Za-z0-9_-]+$" slot_$ws;', text)
    text = re.sub(r'"~\^(?:\[1-9\]|\(\?:[^"]*?\))\\\.\(\?<suid>', lambda m: f'"~^{cls}\\.(?<suid>', text)
    text = re.sub(r'"~\^(?:\[1-9\]|\(\?:[^"]*?\))\\\.\(\?<wsuid>', lambda m: f'"~^{cls}\\.(?<wsuid>', text)
    text = re.sub(r"\(slot_1\.\.slot_\d+\)", f"(slot_1..slot_{n})", text)
    return text


def apply_prometheus(text: str, n: int) -> str:
    return _swap(text, "targets", render_prometheus(n))


def apply_dev(text: str, n: int) -> str:
    return _swap(text, "dev", render_dev(n))


FILES = {
    "docker-compose.yml": apply_compose,
    "nginx.conf": apply_nginx,
    "monitoring/prometheus/prometheus.yml": apply_prometheus,
    "docker-compose.override.yml": apply_dev,
}


def current_n(root: Path | None = None) -> int:
    root = root or HERE
    m = re.search(r'PLACEMENT_SLOTS: "([0-9,]+)"', (root / "docker-compose.yml").read_text())
    return len(m.group(1).split(",")) if m else 0


def set_slots(n: int, root: Path | None = None) -> None:
    root = root or HERE
    if not MIN_N <= n <= MAX_N:
        raise SystemExit(f"N must be {MIN_N}..{MAX_N}")
    for rel, fn in FILES.items():
        p = root / rel
        if not p.exists():                 # e.g. the dev-only override file is moved aside on servers
            continue
        p.write_text(fn(p.read_text(), n))


# ---------------------------------------------------------------- policy: size once per host (install / update)
def read_policy(root: Path | None = None) -> str:
    """SLOTS from the environment or docker/.env: 'auto' (default) = the recommendation for this host,
    a number = pin that many, 'keep' = do not touch the files that were shipped."""
    root = root or HERE
    v = os.environ.get("SLOTS", "").strip()
    if not v and (root / ".env").exists():
        for line in (root / ".env").read_text().splitlines():
            if line.startswith("SLOTS="):
                v = line.split("=", 1)[1].strip().strip('"').strip("'")
    return (v or "auto").lower()


def plan(policy: str, cur: int, rec: int) -> tuple[int, str]:
    """Pure decision for `sync`: (target, why)."""
    if policy == "keep":
        return cur, f"SLOTS=keep: leaving {cur} slots as shipped (recommended for this host: {rec})"
    if policy.isdigit():
        n = int(policy)
        if not MIN_N <= n <= MAX_N:
            raise SystemExit(f"SLOTS={policy} is outside {MIN_N}..{MAX_N}")
        return n, f"SLOTS={n} is pinned (recommended for this host: {rec})"
    if policy != "auto":
        raise SystemExit(f"SLOTS must be auto, keep or a number, not '{policy}'")
    return rec, f"auto: sized for this host"


# ---------------------------------------------------------------- autoscale decision (pure, tested)
def decide(n: int, loads: dict, *, up_sessions=6.0, up_lag_ms=60.0, down_sessions=1.5,
           min_n=MIN_N, max_n=MAX_N, cap=None) -> tuple[int, str]:
    """loads: slot -> {"sessions": int, "lag_ms": float}. Returns (target_n, reason).
    Up: the average slot is busy (sessions) or ANY slot's event loop lags. Down: everything is idle AND the highest
    slot is empty enough to drain. One step at a time; the caller adds cooldown/hysteresis."""
    cap = min(max_n, cap or max_n)
    live = {s: v for s, v in loads.items() if v}
    if not live:
        return n, "no heartbeats visible - not touching anything"
    avg = sum(v.get("sessions", 0) for v in live.values()) / max(len(live), 1)
    worst_lag = max(v.get("lag_ms", 0.0) for v in live.values())
    if (avg >= up_sessions or worst_lag >= up_lag_ms) and n < cap:
        return n + 1, f"busy: avg {avg:.1f} sessions/slot, worst loop lag {worst_lag:.0f} ms"
    if avg <= down_sessions and worst_lag < up_lag_ms / 3 and n > min_n:
        return n - 1, f"idle: avg {avg:.1f} sessions/slot"
    return n, f"steady: avg {avg:.1f} sessions/slot, worst loop lag {worst_lag:.0f} ms"


# ---------------------------------------------------------------- host side (needs docker)
def _redis(*args: str) -> str:
    cmd = ["docker", "exec", "appbase-redis-ctl", "sh", "-c",
           'REDISCLI_AUTH="$(cat /run/secrets/redis_password)" redis-cli --no-auth-warning "$@"', "sh", *args]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=15, check=True).stdout.strip()


def read_loads(n: int) -> dict:
    out = {}
    for s in range(1, n + 1):
        try:
            raw = _redis("get", f"placement:hb:{s}")
            out[s] = json.loads(raw) if raw else None
        except (subprocess.SubprocessError, ValueError):
            out[s] = None
    return out


def _dc(*args: str) -> None:
    subprocess.run(["docker", "compose", "-f", "docker-compose.yml", *args], cwd=HERE, check=True)


def apply_scale(old: int, new: int) -> None:
    if new < old:                                      # drain the slots that will disappear, wait for their users
        for s in range(new + 1, old + 1):
            _redis("sadd", "placement:drain", str(s))
        deadline = time.time() + 600
        while time.time() < deadline:
            busy = [s for s in range(new + 1, old + 1)
                    if (json.loads(_redis("get", f"placement:hb:{s}") or "{}") or {}).get("sessions", 0) > 0]
            if not busy:
                break
            time.sleep(10)
    set_slots(new)
    _dc("up", "-d", "--remove-orphans", "--no-build", "--pull", "never")
    _dc("exec", "-T", "nginx", "nginx", "-s", "reload")
    for s in range(1, new + 1):
        _redis("srem", "placement:drain", str(s))


def autoscale(apply: bool, once: bool, interval: int, cooldown: int) -> None:
    last_change = 0.0
    while True:
        n = current_n()
        target, why = decide(n, read_loads(n))
        stamp = time.strftime("%H:%M:%S")
        if target != n and time.time() - last_change >= cooldown:
            print(f"[{stamp}] {n} -> {target}: {why}" + ("" if apply else "  (dry run, use --apply)"), flush=True)
            if apply:
                apply_scale(n, target)
                last_change = time.time()
        else:
            print(f"[{stamp}] N={n}: {why}", flush=True)
        if once:
            return
        time.sleep(interval)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("recommend")
    y = sub.add_parser("sync", help="size the backend count for THIS host according to SLOTS (auto|N|keep); used by install and update")
    y.add_argument("--dry", action="store_true")
    y.add_argument("--apply", action="store_true", help="on a RUNNING server: also start/stop the containers (drains the slots that go away first)")
    s = sub.add_parser("set")
    s.add_argument("n")
    a = sub.add_parser("autoscale")
    a.add_argument("--apply", action="store_true")
    a.add_argument("--once", action="store_true")
    a.add_argument("--interval", type=int, default=30)
    a.add_argument("--cooldown", type=int, default=600)
    args = ap.parse_args(argv)
    if args.cmd == "status":
        print(f"configured slots: {current_n()}   recommended for this host: {recommend()}   "
              f"(host: {host_cores()} cores, {host_ram_mb() // 1024} GB RAM; policy SLOTS={read_policy()})")
    elif args.cmd == "sync":
        cur, rec = current_n(), recommend()
        target, why = plan(read_policy(), cur, rec)
        host = f"{host_cores()} cores, {host_ram_mb() // 1024} GB RAM"
        if target == cur:
            print(f"backend slots: {cur} ({why}; {host})")
        elif args.dry:
            print(f"backend slots: {cur} -> {target} would be set ({why}; {host})")
        elif args.apply:
            print(f"backend slots: {cur} -> {target} ({why}; {host}); applying ...", flush=True)
            apply_scale(cur, target)
        else:
            set_slots(target)
            print(f"backend slots: {cur} -> {target} ({why}; {host}). To pin another number put SLOTS=<n> in docker/.env, "
                  f"or SLOTS=keep to leave the shipped files alone.")
    elif args.cmd == "recommend":
        print(recommend())
    elif args.cmd == "set":
        n = recommend() if args.n == "auto" else int(args.n)
        set_slots(n)
        print(f"generated {n} backend slots. Apply with: docker compose up -d --remove-orphans && docker compose exec nginx nginx -s reload")
    else:
        autoscale(args.apply, args.once, args.interval, args.cooldown)
    return 0


if __name__ == "__main__":
    sys.exit(main())
