"""Monitoring tab backend: whitelisted PromQL -> compact JSON.

The browser never sends PromQL; it asks for a named snapshot, so a user cannot use this
endpoint to explore the Prometheus data (other users' labels, infra internals).
Admin: infrastructure + every user.  Normal user: only their own send/receive rate and ack latency.
"""
from __future__ import annotations

import asyncio
import os
import time

import httpx
from fastapi import APIRouter, Depends, HTTPException

from auth import get_current_user

import capacity as _capacity

router = APIRouter()
PROM = os.getenv("PROMETHEUS_URL", "http://prometheus:9090")
GRAFANA_PATH = "/grafana/"

# name -> PromQL.  {uid} is substituted (digits only) for the per-user snapshot.
ADMIN_QUERIES = {
    "containers_up":      'marketsim_container_up',
    "containers_health":  'marketsim_container_health',
    "containers_restarts": 'marketsim_container_restarts',
    "containers_completed": 'marketsim_container_completed',
    "containers_uptime":  'marketsim_container_uptime_seconds',
    "container_cpu":      'sum by (name) (rate(container_cpu_usage_seconds_total{name=~"marketsim-.*|redpanda"}[1m])) * 100',
    "container_mem":      'sum by (name) (container_memory_working_set_bytes{name=~"marketsim-.*|redpanda"})',
    "container_mem_limit": 'sum by (name) (container_spec_memory_limit_bytes{name=~"marketsim-.*|redpanda"})',
    "container_cpu_limit": 'sum by (name) (container_spec_cpu_quota{name=~"marketsim-.*|redpanda"} / container_spec_cpu_period{name=~"marketsim-.*|redpanda"})',
    "container_throttle": 'sum by (name) (rate(container_cpu_cfs_throttled_periods_total{name=~"marketsim-.*|redpanda"}[1m]))',
    "host_cpu":           '100 - avg(rate(node_cpu_seconds_total{mode="idle"}[1m])) * 100',
    "host_mem":           '100 * (1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)',
    "host_disk":          '100 * (1 - node_filesystem_avail_bytes{mountpoint="/",fstype!="tmpfs"} / node_filesystem_size_bytes{mountpoint="/",fstype!="tmpfs"})',
    "host_load1":         'node_load1',
    "host_cores":         'count(node_cpu_seconds_total{mode="idle"})',
    "host_mem_total":     'node_memory_MemTotal_bytes',
    "send_rate":          'sum by (user) (rate(marketsim_mmtp_messages_total{direction="sent"}[30s]))',
    "recv_rate":          'sum by (user) (rate(marketsim_mmtp_messages_total{direction="received"}[30s]))',
    "ack_rtt":            'max by (user, stat) (marketsim_mmtp_sync_rtt_ms)',
    "window_in_flight":   'max(marketsim_mmtp_window_in_flight_max)',
    "window_free":        'min(marketsim_mmtp_window_free_min)',
    "resp_queue":         'max(marketsim_resp_queue_depth{stat="max"})',
    "resp_batch_p99_ms":  '1000 * histogram_quantile(0.99, sum by (le) (rate(marketsim_resp_batch_seconds_bucket[1m])))',
    "resp_rate":          'sum(rate(marketsim_resp_items_total[30s]))',
    "loop_lag_p99_ms":    'max by (slot) (marketsim_event_loop_lag_ms{stat="p99"})',
    "ws_connections":     'sum(marketsim_ws_connections)',
    "ws_dropped_rate":    'sum(rate(marketsim_ws_dropped_messages_total[1m]))',
    "hub_sessions":       'sum by (slot) (marketsim_hub_sessions)',
    "backend_up":         'up{job="backend"}',
    "redis_mem":          'redis_memory_used_bytes',
    "redis_mem_max":      'redis_memory_max_bytes',
    "redis_ops":          'redis_instantaneous_ops_per_sec',
    "redis_clients":      'redis_connected_clients',
    "redis_hit_ratio":    'rate(redis_keyspace_hits_total[1m]) / clamp_min(rate(redis_keyspace_hits_total[1m]) + rate(redis_keyspace_misses_total[1m]), 1)',
    "pg_connections":     'sum(pg_stat_activity_count)',
    "pg_tps":             'sum(rate(pg_stat_database_xact_commit{datname="trading_db"}[1m]))',
    "redpanda_up":        'up{job="redpanda"}',
    "alerts":             'ALERTS{alertstate="firing"}',
}
USER_QUERIES = {
    "send_rate": 'sum(rate(marketsim_mmtp_messages_total{direction="sent",user="{uid}"}[30s]))',
    "recv_rate": 'sum(rate(marketsim_mmtp_messages_total{direction="received",user="{uid}"}[30s]))',
    "ack_rtt":   'max by (stat) (marketsim_mmtp_sync_rtt_ms{user="{uid}"})',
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


# PERF (2026-11): one snapshot is 41 Prometheus queries, and the Monitoring tab polls every 4 s per admin. Every admin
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
    snap["capacity"] = _capacity.info()
    return snap
