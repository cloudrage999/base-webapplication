"""Backend slot sizing, as shown in the Monitoring tab. The same rule as docker/slotsctl.py `recommend`
(one slot = one event loop = about one busy core and 1.5 GB; two cores and 6.8 GB stay for the infrastructure; never below the
shipped 4 on CPU grounds alone). Kept in step with slotsctl by backend/tests/test_slotsctl.py."""
import os

INFRA_RESERVE_MB, PER_SLOT_MB, DEFAULT_N, MIN_N, MAX_N = 6800, 1536, 4, 2, 32


def recommend(cores: int, ram_mb: int) -> int:
    return max(MIN_N, min(MAX_N, max(cores - 2, DEFAULT_N), (ram_mb - INFRA_RESERVE_MB) // PER_SLOT_MB))


def info() -> dict:
    try:
        cores = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        cores = os.cpu_count() or 2
    try:
        ram_mb = int(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1048576)
    except (ValueError, OSError):
        ram_mb = 0
    slots = len([x for x in os.getenv("PLACEMENT_SLOTS", "").split(",") if x.strip()])
    return {"slots": slots, "recommended": recommend(cores, ram_mb) if ram_mb else None, "cores": cores, "ram_gb": round(ram_mb / 1024) if ram_mb else None}
