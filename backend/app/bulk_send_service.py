# backend/bulk_send_service.py
"""
Continuous, window-paced bulk order sender -- runs as a background asyncio
task, completely decoupled from the HTTP request that started it.

WHY THIS EXISTS (2026-08 throughput investigation):
The existing /api/orders/send_batch endpoint is correct but architecturally
bound to one HTTP request per chunk: the browser must wait for a full
request/response round-trip (auth check, session lookup, Redis round-trips,
dispatch) before the next chunk can even begin. That per-request overhead,
paid serially once per chunk, was identified as the dominant cost -- not
CPU work (frame-building/JSON/history-tracking were separately benchmarked
and found to be single-digit milliseconds even at large batch sizes).

The fix: accept the ENTIRE order list in ONE HTTP request, then drive the
actual sending from a background task that loops continuously -- write
while the MMTP window has room, wait briefly when it doesn't -- exactly
the shape of a raw C++ MMTP sender's own loop, just running inside this
process. Progress is pushed to the browser over the WebSocket connection
that already exists for order responses, instead of the browser polling
via repeated HTTP requests.

WHAT THIS DOES NOT TOUCH, ON PURPOSE:
  - mmtp_session.py (wire protocol, window bookkeeping, ACK handling)
  - dynamic_sender.py / dynamic_receiver.py (the actual socket loops)
  - The existing /api/orders/send_batch endpoint and its frontend caller
    (orders-core.js's original chunked loop) -- both are left completely
    untouched and still available as a fallback code path.
This module only calls mmtp_manager.send_orders_batch() -- the exact same
function send_batch already calls -- just from a loop instead of once per
HTTP request. If this new path has a bug, the old path is unaffected.

ONE JOB PER SESSION: a second send_bulk call for a session that already
has a running job is rejected (409), matching the existing "one hub per
user" simplicity elsewhere in this app -- there is never more than one
task writing to a given session's socket at a time, which is also what
makes strict MMTP ordering trivially guaranteed here (no possibility of
two concurrent callers racing for send_lock in the wrong order at all,
since there's only ever one caller).
"""
import asyncio
import logging
import os
import time
import uuid

import job_store
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

# Injected at startup from main.py (breaks circular import), same pattern
# already used by bulk_order_service.set_session_manager.
session_manager = None
mmtp_manager = None
bulk_order_service_module = None
websocket_manager = None
kafka_manager = None


def set_dependencies(session_mgr, mmtp_mgr, bulk_order_svc, ws_manager, kafka_mgr=None):
    global session_manager, mmtp_manager, bulk_order_service_module, websocket_manager, kafka_manager
    session_manager = session_mgr
    mmtp_manager = mmtp_mgr
    bulk_order_service_module = bulk_order_svc
    websocket_manager = ws_manager
    kafka_manager = kafka_mgr
    logger.info("✅ bulk_send_service dependencies wired")


# job_id -> job state dict. In-memory only, matching bulk_order_service's
# own active_batches -- a job that outlives a backend restart is not a
# requirement here (same as the rest of this app's in-flight state).
_jobs: Dict[str, dict] = {}

# One running job per (user_id, hub_name) at a time.
_active_key_to_job: Dict[str, str] = {}

# Internal safety cap on a single send_orders_batch() call, independent of
# how large the MMTP window is configured -- keeps any one internal chunk
# (and therefore any one write+drain) bounded even if the window is
# raised very high, so a single iteration of this loop can never become
# the kind of oversized, event-loop-hogging operation the investigation
# specifically warned against extrapolating batch size into.
#
# This is also, directly, how often "sent" gets reported to the frontend
# (see the push site below: every chunk pushes, unconditionally, no
# separate timer) -- so it's the one knob that controls both "how big can
# one internal write get" and "how far can real sending get ahead of what
# the Real-time Flow chart shows it's done". 300 keeps that gap small
# (a few hundred orders' worth of time, not an entire 1000+-order batch)
# without adding a chunk-count so high it meaningfully adds up in
# per-call overhead on a very large send.
#
# BUG FIX (2026-09): this was 4000 -- with MMTP_WINDOW_SIZE also
# defaulting to 4000, a 1000-order "Send N" could be, and regularly was,
# transmitted as ONE single internal chunk, so "sent" wasn't reported
# until that whole chunk's call returned -- while responses for orders
# already written near the start of it could arrive and broadcast to the
# frontend well before that. A follow-up pass briefly added a SEPARATE
# 150ms wall-clock throttle on top of this, decoupling "how often we
# push" from "how big a chunk is" -- removed again on request: it didn't
# change what the numbers add up to (every push still reports real,
# already-happened sends, nothing is smoothed or estimated), it just made
# a live push wait for up to 150ms after a chunk it could have reported
# immediately, for a WebSocket send that costs a fraction of a
# millisecond next to the chunk's own send time. Simpler and just as
# correct to let chunk completion alone decide when to push, as below.
_MAX_INTERNAL_CHUNK = 300

# Poll interval while waiting for MMTP window room to free up.
# PERF (2026-10): 20 ms -> 4 ms. Each time the hub's window fills, the sender
# idles until the SYNC-ACK frees room; a 20 ms poll added up to 20 ms of dead
# time per window (every ~4000 orders). 4 ms keeps that under ~1% of a window
# at 10k/s and costs only an idle wake-up per 4 ms while blocked.
_WINDOW_POLL_S = 0.004

# Prep work (counter allocation, Redis storage, history tracking) is done
# in chunks of this size with a yield between chunks, so preparing a very
# large order list can never block the event loop for one long, unbroken
# stretch -- this is exactly the failure mode the investigation flagged
# when reasoning about why batch size can't just be raised without limit.
# PERF (2026-10): 4000 -> 500. With 4000, one prep step (build 4000 history
# entries + 4000 order records + pack the Redis pipeline) held the single
# event loop for ~100-180 ms, freezing every OTHER user's sends, receives
# and WebSocket pushes for that long, repeatedly. 500 keeps each step to
# roughly 10-20 ms so sessions interleave smoothly; the cost is a few more
# Redis round trips per large send (one per 500 orders).
_PREP_CHUNK = 500


def _new_job(user_id: int, hub_name: str, total: int) -> str:
    job_id = uuid.uuid4().hex
    _jobs[job_id] = {
        "job_id": job_id,
        "user_id": user_id,
        "hub_name": hub_name,
        "total": total,
        "sent": 0,
        "failed": 0,
        "status": "running",   # running | done | cancelled | error
        # UI progress (additive; older clients ignore these): the job is
        # prepared (counters + Redis stores) BEFORE any order is sent, which for
        # a 100k file is seconds of silence -- so report that phase too.
        "phase": "preparing",  # preparing | sending | done
        "prepared": 0,
        "error": None,
        "cancel_requested": False,
        "started_at": time.time(),
        "finished_at": None,
        "_last_progress_at_sent": 0,
        "_last_prep_push": 0.0,
        "_patch_tasks": [],   # raw_order_data patch Tasks -- see _prepare_all
    }
    return job_id


def get_job(job_id: str) -> Optional[dict]:
    job = _jobs.get(job_id)
    if not job:
        return None
    # Don't leak internal bookkeeping fields to the API layer.
    return {k: v for k, v in job.items() if not k.startswith("_")}


def get_active_job_id(user_id: int, hub_name: str) -> Optional[str]:
    return _active_key_to_job.get(f"{user_id}_{hub_name}")


def request_cancel(job_id: str) -> bool:
    job = _jobs.get(job_id)
    if not job or job["status"] != "running":
        return False
    job["cancel_requested"] = True
    return True


async def _sync_cancel(job: dict) -> None:
    """Pick up a cancel requested on ANOTHER backend (job_store), at most once a second."""
    if job["cancel_requested"]:
        return
    now = time.time()
    if now - job.get("_last_cancel_poll", 0.0) < 1.0:
        return
    job["_last_cancel_poll"] = now
    if await job_store.cancel_flag(job["job_id"]):
        job["cancel_requested"] = True


async def _push_progress(job: dict, final: bool = False):
    await job_store.publish(job)
    msg_type = "bulk_send_complete" if final else "bulk_send_progress"
    payload = {
        "type": msg_type,
        "job_id": job["job_id"],
        "hub_name": job["hub_name"],
        "sent": job["sent"],
        "failed": job["failed"],
        "total": job["total"],
        "prepared": job.get("prepared", 0),
        "phase": "done" if final else job.get("phase", "sending"),
        "elapsed_ms": int(((job["finished_at"] if final and job.get("finished_at") else time.time()) - job["started_at"]) * 1000),
    }
    if final:
        payload["status"] = job["status"]
        payload["duration_ms"] = int((job["finished_at"] - job["started_at"]) * 1000)
    try:
        await websocket_manager.send_to_user(job["user_id"], payload)
    except Exception as e:
        # Progress delivery failing must never abort the send itself --
        # the job's own status (polled via GET .../status) is the source
        # of truth; the websocket push is a convenience, not a dependency.
        logger.warning(f"bulk_send_service: progress push failed for job {job['job_id']}: {e}")


async def _prepare_all(job: dict, user_id: int, hub_name: str, messages: List[str], on_prepared=None,
                       order_ids: Optional[List[str]] = None, ready_ev: Optional[asyncio.Event] = None) -> Optional[List[str]]:
    """Allocates all counters and stores all orders to Redis/history BEFORE
    any sending begins (matches the existing send_batch endpoint's own
    "store before send" invariant -- see its FIX-F comment -- an incoming
    hub response must always be able to find its order already stored).
    Done once, up front, in chunks with a yield between them so a very
    large order list can't hold the event loop for one long stretch.

    Also checks job["cancel_requested"] between chunks -- for a large
    enough order list, prep itself can take real time, and a cancel
    requested during prep must take effect immediately rather than
    silently running to completion first (allocating/storing everything)
    before the send loop even gets a chance to see the cancellation).
    Returns None if cancelled partway through prep.
    """
    n = len(messages)
    if order_ids is None:
        order_ids = []
    for start in range(0, n, _PREP_CHUNK):
        await _sync_cancel(job)
        if job["cancel_requested"] or job.get("_prep_stop"):
            return None

        chunk = messages[start:start + _PREP_CHUNK]
        chunk_ids = await session_manager.get_next_counters_batch(user_id, hub_name, len(chunk))
        if on_prepared is not None:
            # Design Scenarios: the run's recorder learns which ids this chunk got (consecutive ids -> a block)
            # BEFORE any of them is sent, so no response can arrive for an id it does not know yet.
            on_prepared(start, chunk_ids)
        order_ids.extend(chunk_ids)
        job["prepared"] = len(order_ids)

        order_meta = []
        for i, message in enumerate(chunk):
            mt = message[16:20].strip() if len(message) >= 20 else "0000"
            order_meta.append({"id": chunk_ids[i], "msg": message, "mt": mt})
            bulk_order_service_module.save_order_to_history(
                user_id=user_id, hub_name=hub_name,
                order_id=chunk_ids[i], raw_message=message,
                message_type=mt, direction="sent",
            )

        patch_task = await session_manager.store_orders_batch(
            user_id=user_id, hub_name=hub_name,
            orders=[{"order_id": m["id"], "order_data": m["msg"], "message_type": m["mt"]} for m in order_meta],
        )
        # BUG FIX (2026-08, item 5): store_orders_batch() writes raw_order_data
        # via its own background Task (see session_manager.py) so it doesn't
        # slow down the awaited pre-send pipeline. But this job's "done"
        # signal is what triggers the frontend to refresh Order History
        # (see performBulkSendFast()) -- if we don't wait for that Task too,
        # a large enough send can finish and tell the frontend to refresh
        # BEFORE the patch task has caught up, showing blank raw-message
        # boxes and no Modify/Cancel buttons until a later manual refresh.
        # Collected here and awaited in _run_bulk_send's finally block, once,
        # after the whole send is done -- not per-chunk, so it doesn't slow
        # down sending itself.
        if patch_task is not None:
            job.setdefault("_patch_tasks", []).append(patch_task)
        # PERF (2026-11): this chunk is stored, so the send loop may send it now (store-before-send holds per chunk)
        # while the next chunk is being stored -- sending used to wait until ALL orders were stored.
        job["ready"] = len(order_ids)
        if ready_ev is not None:
            ready_ev.set()
        await asyncio.sleep(0)  # yield -- see _PREP_CHUNK comment above
        _now = time.time()
        if _now - job["_last_prep_push"] >= 0.15:     # throttled prep-phase progress for the UI
            job["_last_prep_push"] = _now
            await _push_progress(job, final=False)

    return order_ids


BYTES_PER_ORDER = int(os.getenv("REDIS_BYTES_PER_ORDER", "1500"))   # measured (v2 slim records): 484 B at send, ~1343 B after accept+fill; reserve for the whole lifecycle


async def _redis_shortfall(n: int) -> Optional[str]:
    """None if the data Redis can take `n` more order records, else a human-readable reason."""
    try:
        r = session_manager.redis
        info = await r.info("memory")
        mx = int(info.get("maxmemory") or 0)
        if mx <= 0:
            return None
        free = mx - int(info.get("used_memory") or 0)
        need = n * BYTES_PER_ORDER
        if need > free * 0.9:
            return (f"Redis has about {free // 1048576} MB free but {n:,} orders need about {need // 1048576} MB "
                    f"(raise REDIS_MAXMEMORY in docker/.env, or send fewer orders at a time).")
    except Exception as e:  # never block a send on a monitoring hiccup
        logger.debug(f"redis headroom check skipped: {e}")
    return None


async def start_bulk_send(user_id: int, hub_name: str, messages: List[str], on_prepared=None) -> dict:
    """Validates, allocates a job, and launches the background send task.
    Returns immediately (does NOT wait for sending to finish) -- this is
    the one and only HTTP round-trip involved in a bulk send."""
    key = f"{user_id}_{hub_name}"

    if key in _active_key_to_job:
        existing_id = _active_key_to_job[key]
        existing = _jobs.get(existing_id)
        if existing and existing["status"] == "running":
            return {"error": "already_running", "job_id": existing_id}

    elsewhere = await job_store.active_id(user_id, hub_name)
    if elsewhere and elsewhere not in _jobs:
        snap = await job_store.fetch(elsewhere)
        if snap and snap.get("status") == "running":
            return {"error": "already_running", "job_id": elsewhere}

    sess_obj = mmtp_manager.sessions.get(key)
    if not sess_obj or not sess_obj["sender"].ready_to_send:
        return {"error": "no_active_session"}

    n = len(messages)
    if n == 0:
        return {"error": "empty"}

    # Redis headroom (tools-usage review #1/#2): every order costs ~0.95 KB of Redis (measured). Refuse up front rather
    # than fail half-way with rejected writes.
    short = await _redis_shortfall(n)
    if short:
        return {"error": "redis_full", "detail": short}

    job_id = _new_job(user_id, hub_name, n)
    _active_key_to_job[key] = job_id
    await job_store.publish(_jobs[job_id])

    asyncio.create_task(_run_bulk_send(job_id, user_id, hub_name, messages, on_prepared))

    return {"job_id": job_id, "total": n}


async def _await_patch_tasks(job: dict):
    """Wait for every raw_order_data patch Task queued by _prepare_all (see
    session_manager.store_orders_batch) -- see the finally-block comment in
    _run_bulk_send for why this must happen before any 'job done' signal."""
    patch_tasks = job.get("_patch_tasks") or []
    if patch_tasks:
        await asyncio.gather(*patch_tasks, return_exceptions=True)


async def _run_bulk_send(job_id: str, user_id: int, hub_name: str, messages: List[str], on_prepared=None):
    job = _jobs[job_id]
    key = f"{user_id}_{hub_name}"

    # PERF (2026-11): storing and sending overlap. Orders are stored chunk by chunk in a background task; the send loop
    # sends every chunk as soon as it is stored (job["ready"]) instead of waiting until all of them are. For 100k orders
    # the first order now leaves after one chunk (~20 ms) instead of after ~2 s of storing, and the two phases no longer
    # add up. Store-before-send still holds for every order: an order is only "ready" after its Redis write finished.
    order_ids: List[str] = []
    job["ready"] = 0
    ready_ev = asyncio.Event()
    prep_task = asyncio.create_task(_prepare_all(job, user_id, hub_name, messages, on_prepared, order_ids, ready_ev))
    prep_task.add_done_callback(lambda _t: ready_ev.set())

    n = len(messages)
    idx = 0
    started = False

    try:
        while idx < n:
            await _sync_cancel(job)
            if job["cancel_requested"]:
                job["status"] = "cancelled"
                break

            sess_obj = mmtp_manager.sessions.get(key)
            if not sess_obj or not sess_obj["sender"].ready_to_send:
                job["status"] = "error"
                job["error"] = "Session disconnected during send"
                break

            sender = sess_obj["sender"]
            window_avail = getattr(sender.session, "allowed_next_batch_size", 0)
            if window_avail < 1:
                await asyncio.sleep(_WINDOW_POLL_S)
                continue

            ready = job["ready"]
            if idx >= ready:
                if prep_task.done():
                    exc = prep_task.exception()
                    if exc is not None:
                        logger.error(f"bulk_send_service: prep failed for job {job_id}: {exc}", exc_info=exc)
                        job["status"] = "error"
                        job["error"] = f"Preparation failed: {exc}"
                    elif job["cancel_requested"]:
                        job["status"] = "cancelled"
                    elif job["ready"] <= idx:
                        job["status"] = "error"
                        job["error"] = "Preparation stopped early"
                    if job["status"] != "running":
                        break
                    continue
                ready_ev.clear()
                if job["ready"] <= idx and not prep_task.done():
                    await ready_ev.wait()
                continue
            if not started:
                started = True
                job["phase"] = "sending"

            chunk_size = min(window_avail, ready - idx, _MAX_INTERNAL_CHUNK)
            chunk_ids = order_ids[idx:idx + chunk_size]
            chunk_msgs = messages[idx:idx + chunk_size]

            raw_results = await mmtp_manager.send_orders_batch(user_id, hub_name, chunk_ids, chunk_msgs)

            sent_ok = sum(1 for r in raw_results if r and r[0])
            failed_ids = [chunk_ids[i] for i, r in enumerate(raw_results) if not (r and r[0])]
            job["sent"] += sent_ok
            job["failed"] += len(failed_ids)
            idx += chunk_size

            # item 6/13 (2026-08): publish successfully-sent orders to
            # Kafka, same fix applied to the other two send paths (single
            # send, /api/orders/send_batch) -- this new bulk path would
            # otherwise be a THIRD place silently skipping this, and it's
            # the path real send volume goes through most.
            #
            # PERF FIX (2026-09, throughput investigation): this used to
            # `await kafka_manager.publish(...)` per order, SEQUENTIALLY,
            # inside this loop -- up to _MAX_INTERNAL_CHUNK (300) awaited
            # round trips into kafka_manager's executor thread pool before
            # this chunk's iteration of the outer send loop could even
            # finish, let alone move on to writing the next chunk to the
            # wire. Individually cheap (~sub-ms to low-ms of thread-pool
            # scheduling overhead each), but done one-at-a-time it easily
            # adds hundreds of ms of pure bookkeeping delay per chunk --
            # which matches, almost exactly, the observed ~1,000/s send
            # ceiling reported against a C++ reference sender doing
            # 10-20k/s with none of this bookkeeping at all.
            #
            # The response-handling path (main.py's _handle_response_locked)
            # already gets this right -- it fires kafka_manager.publish via
            # asyncio.create_task() and does NOT await it, so a slow/queued
            # publish never blocks that path from moving on to the next
            # response. This send-side loop is the one place that never
            # got the same treatment. Matching it here: schedule all of
            # this chunk's publishes as background tasks and let the send
            # loop move straight on to writing/awaiting the NEXT chunk --
            # Kafka publishing (which only feeds the Kafka dashboard / My
            # Kafka Activity tile, not order delivery itself) now happens
            # concurrently with, not serialized in front of, the actual
            # MMTP sends.
            if kafka_manager:
                # publish_nowait: same in-memory enqueue publish() does, minus
                # one asyncio Task per order (up to 300 per chunk).
                for i, r in enumerate(raw_results):
                    if r and r[0]:
                        mt = chunk_msgs[i][16:20].strip() if len(chunk_msgs[i]) >= 20 else "0000"
                        kafka_manager.publish_nowait(user_id, hub_name, mt, {
                            "internal_order_id": chunk_ids[i],
                            "message": chunk_msgs[i],
                            "message_type": mt,
                        })

            if failed_ids:
                asyncio.create_task(session_manager.cancel_failed_orders(user_id, hub_name, failed_ids))

            # Pushes after every chunk, unconditionally -- see
            # _MAX_INTERNAL_CHUNK's own comment for why this alone
            # (chunk size + reporting on every chunk) is enough: each
            # push reports orders that have already actually been sent, a
            # few hundred at a time, with no separate delay layered on
            # top and nothing estimated or smoothed.
            job["_last_progress_at_sent"] = job["sent"]
            await _push_progress(job, final=False)

        if job["status"] == "running":
            job["status"] = "done"

    except Exception as e:
        logger.error(f"bulk_send_service: send loop failed for job {job_id}: {e}", exc_info=True)
        job["status"] = "error"
        job["error"] = str(e)

    finally:
        # stop storing more orders (between chunks, never in the middle of a Redis write) and let the task finish
        job["_prep_stop"] = True
        try:
            await prep_task
        except Exception:
            logger.debug("bulk prep task ended with an error (already reported)", exc_info=True)
        # BUG FIX (2026-08, item 5): wait for every raw_order_data patch
        # task to actually finish BEFORE telling the frontend the job is
        # done -- that "done" signal is what triggers performBulkSendFast()
        # to refresh Order History. Awaiting here (once, after the whole
        # send) doesn't slow down the send loop itself, it only makes the
        # final "you can refresh now" signal wait until the data it's about
        # to ask for genuinely exists.
        await _await_patch_tasks(job)
        job["finished_at"] = time.time()
        _active_key_to_job.pop(key, None)
        await _push_progress(job, final=True)
        logger.info(
            f"bulk_send_service: job {job_id} finished status={job['status']} "
            f"sent={job['sent']}/{job['total']} failed={job['failed']} "
            f"in {job['finished_at'] - job['started_at']:.2f}s"
        )
