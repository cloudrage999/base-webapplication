"""Monitoring tab backend: whitelisted PromQL -> compact JSON.

The browser never sends PromQL; it asks for a named snapshot, so a user cannot use this
endpoint to explore the Prometheus data (other users' labels, infra internals).
Administrators only: it shows infrastructure internals.
"""
from __future__ import annotations

import asyncio
import os
import time

import httpx
from fastapi import APIRouter, Depends, HTTPException

from auth import get_current_user


router = APIRouter()
PROM = os.getenv("PROMETHEUS_URL", "http://prometheus:9090")
GRAFANA_PATH = "/grafana/"

# name -> PromQL. Only the product's own containers (named appbase-*) are listed.
_C = 'name=~"appbase-.*"'
ADMIN_QUERIES = {
    "containers_up":      'appbase_container_up',
    "containers_health":  'appbase_container_health',
    "containers_restarts": 'appbase_container_restarts',
    "containers_completed": 'appbase_container_completed',
    "containers_uptime":  'appbase_container_uptime_seconds',
    "container_cpu":      f'sum by (name) (rate(container_cpu_usage_seconds_total{{{_C}}}[1m])) * 100',
    "container_mem":      f'sum by (name) (container_memory_working_set_bytes{{{_C}}})',
    "container_mem_limit": f'sum by (name) (container_spec_memory_limit_bytes{{{_C}}})',
    "container_cpu_limit": f'sum by (name) (container_spec_cpu_quota{{{_C}}} / container_spec_cpu_period{{{_C}}})',
    "container_throttle": f'sum by (name) (rate(container_cpu_cfs_throttled_periods_total{{{_C}}}[1m]))',
    "host_cpu":           '100 - avg(rate(node_cpu_seconds_total{mode="idle"}[1m])) * 100',
    "host_mem":           '100 * (1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)',
    "host_disk":          '100 * (1 - node_filesystem_avail_bytes{mountpoint="/",fstype!="tmpfs"} / node_filesystem_size_bytes{mountpoint="/",fstype!="tmpfs"})',
    "host_load1":         'node_load1',
    "host_cores":         'count(node_cpu_seconds_total{mode="idle"})',
    "host_mem_total":     'node_memory_MemTotal_bytes',
    "loop_lag":           'max by (stat) (appbase_event_loop_lag_ms)',
    "ws_connections":     'sum(appbase_ws_connections)',
    "ws_users":           'sum(appbase_ws_users)',
    "ws_dropped_rate":    'sum(rate(appbase_ws_dropped_messages_total[1m]))',
    "backend_up":         'up{job="backend"}',
    "redis_mem":          'redis_memory_used_bytes',
    "redis_mem_max":      'redis_memory_max_bytes',
    "redis_ops":          'redis_instantaneous_ops_per_sec',
    "redis_clients":      'redis_connected_clients',
    "redis_hit_ratio":    'rate(redis_keyspace_hits_total[1m]) / clamp_min(rate(redis_keyspace_hits_total[1m]) + rate(redis_keyspace_misses_total[1m]), 1)',
    "pg_connections":     'sum(pg_stat_activity_count)',
    "pg_tps":             'sum(rate(pg_stat_database_xact_commit{datname="app_db"}[1m]))',
    "alerts":             'ALERTS{alertstate="firing"}',
}


async def _q(client: httpx.AsyncClient, expr: str):
    try:
        r = await client.get(f"{PROM}/api/v1/query", params={"query": expr})
        r.raise_for_status()
        data = r.json()["data"]["result"]
    except Exception:
        return None
    return [{"labels": {k: v for k, v in d["metric"].items() if k != "__name__"}, "value": float(d["value"][1])}
            for d in data if d["value"][1] not in ("NaN", "+Inf", "-Inf")]


async def _run(queries: dict) -> dict:
    async with httpx.AsyncClient(timeout=4.0) as client:
        res = await asyncio.gather(*[_q(client, e) for e in queries.values()])
    out = dict(zip(queries.keys(), res))
    return {"ts": time.time(), "available": any(v is not None for v in res), "data": out}


# PERF: one snapshot is ~30 Prometheus queries, and the Monitoring tab polls every 4 s per admin. Every admin
# gets the same answer, so it is computed once and shared for FRESH_S (concurrent requests wait for the one in flight).
# With Prometheus unreachable each attempt waited out the 4 s timeout; "unavailable" is kept for DOWN_S instead.
FRESH_S = 2.0
DOWN_S = 10.0
_cache: dict = {}          # key -> (monotonic time, snapshot)
_inflight: dict = {}       # key -> asyncio.Task


async def _cached(key: str, queries: dict) -> dict:
    hit = _cache.get(key)
    if hit is not None and time.monotonic() - hit[0] < (FRESH_S if hit[1]["available"] else DOWN_S):
        return hit[1]
    task = _inflight.get(key)
    if task is None or task.done():
        task = asyncio.ensure_future(_run(queries))
        _inflight[key] = task
    try:
        snap = await asyncio.shield(task)   # one caller leaving does not cancel the query for the others
    finally:
        if task.done() and _inflight.get(key) is task:
            _inflight.pop(key, None)
    _cache[key] = (time.monotonic(), snap)
    return snap


@router.get("/api/monitoring/snapshot")
async def snapshot(current_user: dict = Depends(get_current_user)):
    # Monitoring exposes infrastructure internals: administrators only.
    if current_user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Admin only")
    snap = dict(await _cached("admin", ADMIN_QUERIES))     # copy: the shared snapshot itself is never modified
    snap["scope"] = "admin"
    snap["grafana"] = GRAFANA_PATH
    return snap
