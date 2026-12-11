"""Capture ("record") a session on a connected hub and save it as a scenario + a fully replayable run.

While a capture is active it taps the user's hub metrics (lab accumulator): every order sent and every response
received for those orders is recorded with its time, together with a per-second metrics timeline (latency,
throughput, server load).  Stop turns that into a scenario (the orders, frozen) and a run (raw responses as
evidence, send times, the timeline).  Losing the hub connection ends the capture and saves what was recorded.
"""
from __future__ import annotations

import asyncio
import collections
import logging
import os
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from . import metrics
from .evidence import RunRecorder, decode_chunk, encode_chunk, session_key, ACTIVE
from .timeline import Timeline
from .store import DuplicateScenarioName

logger = logging.getLogger(__name__)

MAX_RESPONSES = int(os.getenv("CAPTURE_MAX_RESPONSES", "1500000"))      # fallbacks; the live limits come from System Configuration
MAX_SECONDS = int(os.getenv("CAPTURE_MAX_SECONDS", str(30 * 60)))
MAX_SEGMENTS = 200
CHUNK = 20000


async def _cfg_int(key: str, default: int) -> int:
    """Value of a System Configuration key (SCN_CAPTURE_MAX_MINUTES, ...), or `default` if it cannot be read."""
    try:
        import app_config
        return int(float(await app_config.get_config(key)))
    except Exception:
        return default


def capture_stamp(epoch: float, tz_offset_min: Optional[int]) -> str:
    """One clock for captured scenarios (demand 5): the user's own system time, the same clock the browser uses for the default
    "Capture <time>" name and for every created/updated time in the Scenarios tab. The browser sends its UTC offset when recording
    starts; without one the server's clock is used and the offset is written next to it so it is never mistaken for local time."""
    if tz_offset_min is not None:
        return datetime.fromtimestamp(epoch, timezone(timedelta(minutes=int(tz_offset_min)))).strftime("%Y-%m-%d %H:%M")
    return datetime.fromtimestamp(epoch, timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M (UTC%z)")


def split_segments(wire: List[tuple], gap_ns: int, breaks: List[int], files: List[tuple], names: List[tuple], t0_ns: int) -> List[dict]:
    """wire = [(order id, wire ns)] in send order -> [{name, ids, start_ms, end_ms, gap_ms}].
    A new segment starts after a pause >= gap_ns, or when an explicit break (the user pressed Send) falls between two sends.
    The name is the label of the Send / the file loaded last before the segment started, else 'Segment n'."""
    import bisect
    segs: List[dict] = []
    prev_w = None
    for oid, w in wire:
        new = prev_w is None or w - prev_w >= gap_ns
        if not new and breaks:
            k = bisect.bisect_right(breaks, prev_w)            # first break strictly after the previous send
            new = k < len(breaks) and breaks[k] <= w
        if new and len(segs) >= MAX_SEGMENTS:
            new = False                                        # absurdly fragmented: the tail stays in the last segment
        if new:
            segs.append({"ids": [], "first_ns": w, "last_ns": w})
        segs[-1]["ids"].append(oid); segs[-1]["last_ns"] = w
        prev_w = w
    prev_first = None
    seen: Dict[str, int] = {}
    for n, sg in enumerate(segs, 1):
        first = sg["first_ns"]
        label = ""
        for tn, lab in names:                                   # Send pressed inside (prev segment start, this start]
            if tn <= first and (prev_first is None or tn > prev_first):
                label = lab
        if not label:
            for tn, lab in files:                               # else the file loaded last before this segment
                if tn <= first:
                    label = lab
        label = label or f"Segment {n}"
        seen[label] = seen.get(label, 0) + 1
        sg["name"] = (label if seen[label] == 1 else f"{label} #{seen[label]}")[:80]
        sg["start_ms"] = (first - t0_ns) // 1_000_000
        sg["end_ms"] = (sg["last_ns"] - t0_ns) // 1_000_000
        prev_first = first
    for i, sg in enumerate(segs):
        sg["gap_ms"] = 0 if i == 0 else max(0, sg["start_ms"] - segs[i - 1]["end_ms"])
    return segs


def _remap_chunk(blob: bytes, remap: Dict[int, int]) -> bytes:
    return encode_chunk([(remap[p], ms, mt, d) for p, ms, mt, d in decode_chunk(blob) if p in remap])


def _iter_rows(chunks, remap):
    for b in chunks:
        for p, ms, mt, d in decode_chunk(b):
            if p in remap:
                yield p


class Capture:
    """Tap on the hub metrics.  The hot path (called per socket frame) only appends to a deque -- well under a
    microsecond; a background task drains it in slices and does the bookkeeping (latency, per-second buckets, evidence
    rows compressed in chunks as they fill), so recording does not slow down sending or receiving."""

    def __init__(self, user: dict, hub: str, name: str, description: str, server_sample, max_seconds: int = MAX_SECONDS,
                 max_responses: int = MAX_RESPONSES, gap_s: float = 2.0):
        self.user, self.hub, self.name, self.description = user, hub, name, description
        self.max_seconds, self.max_responses, self.gap_s = max_seconds, max_responses, gap_s
        self.breaks: List[int] = []                        # perf_counter ns of explicit "send" markers
        self.file_marks: List[tuple] = []                  # (ns, file name)
        self.send_marks: List[tuple] = []                  # (ns, label)
        self.full = False
        self.tl = Timeline(server_sample)
        self.started = time.time()
        self.sendq: collections.deque = collections.deque()
        self.respq: collections.deque = collections.deque()
        self.index: Dict[str, int] = {}                    # order id -> send index (tracked orders only)
        self.rows: List[tuple] = []                        # (send index, ms, mtype, data) not yet compressed
        self.chunks: List[bytes] = []                      # compressed chunks, send-index based
        self.nrows = 0
        self._enc: List[asyncio.Task] = []
        self.dropped = 0
        self.task: Optional[asyncio.Task] = None
        self.drain_task: Optional[asyncio.Task] = None

    def add_marker(self, kind: str, label: str = "", count: Optional[int] = None) -> dict:
        """Operator events sent by the browser: kind 'file' (a file was loaded) or 'send' (a send was started)."""
        extra = {"count": int(count)} if count is not None else {}
        m = self.tl.mark(kind, label, **extra)
        ns = self.tl.t0_ns + m["t_ms"] * 1_000_000
        if kind == "file":
            self.file_marks.append((ns, str(label)))
        elif kind == "send":
            self.breaks.append(ns)
            if label:
                self.send_marks.append((ns, str(label)))
        return m

    # ---- hot path: no work, just queue -------------------------------------------------------------
    def on_sent(self, ids, wire_ns):
        self.sendq.append((list(ids), wire_ns))

    def on_response(self, oid, mtype, data, recv_ns):
        self.respq.append((oid, mtype, data, recv_ns))

    # ---- background ---------------------------------------------------------------------------------
    def _drain_some(self, limit: int = 20000) -> int:
        tl, n = self.tl, 0
        while self.sendq:
            ids, w = self.sendq.popleft()
            before = len(tl.wire)
            tl.on_sent(ids, w)
            if len(tl.wire) > before:
                for oid in ids:
                    if oid in tl.wire and oid not in self.index:
                        self.index[oid] = len(self.index)
        while self.respq and n < limit:
            oid, mt, data, rns = self.respq.popleft()
            n += 1
            ix = self.index.get(oid)
            if ix is None:
                continue
            if self.nrows >= self.max_responses:
                self.dropped += 1
                self.full = True                           # the watcher stops the capture and saves what fits
                continue
            tl.on_response(oid, mt, data, rns)
            self.rows.append((ix, (rns - tl.t0_ns) // 1_000_000, mt, data))
            self.nrows += 1
            if len(self.rows) >= CHUNK:
                self._spill()
        return n

    def _spill(self) -> None:
        rows, self.rows = self.rows, []
        if rows:
            self._enc.append(asyncio.get_running_loop().run_in_executor(None, encode_chunk, rows))

    async def drain_loop(self) -> None:
        try:
            while True:
                while self._drain_some():
                    await asyncio.sleep(0)               # let the event loop breathe between slices
                await asyncio.sleep(0.1)
        except asyncio.CancelledError:
            pass

    async def finish(self) -> None:
        """Called at stop: drain everything that is still queued and wait for the compression jobs."""
        while self._drain_some(10**9):
            pass
        self._spill()
        self.chunks = list(await asyncio.gather(*self._enc)) if self._enc else []

    def status(self) -> dict:
        return {"active": True, "name": self.name, "description": self.description, "hub": self.hub, "started_at": self.started,
                "elapsed_s": round(time.time() - self.started, 1), "sent": self.tl.sent, "received": self.tl.received,
                "latency_ms": self.tl.quick_latency(), "dropped": self.dropped, "max_seconds": self.max_seconds,
                "remaining_s": max(0, round(self.max_seconds - (time.time() - self.started))), "max_responses": self.max_responses,
                "segments_hint": len(self.breaks), "markers": len(self.tl.markers), "backlog": len(self.respq) + len(self.sendq)}


class CaptureService:
    def __init__(self, svc):
        self.svc = svc
        self.active: Dict[int, Capture] = {}
        self._last: Dict[int, dict] = {}
        self._saving: Dict[int, str] = {}                  # user -> capture name while Stop is still writing it (demand 5)

    # ------------------------------------------------------------------------------------------
    def get(self, user_id: int) -> Optional[Capture]:
        return self.active.get(user_id)

    def status(self, user_id: int) -> dict:
        c = self.active.get(user_id)
        if c:
            return c.status()
        if user_id in self._saving:
            # Stop has taken the capture off the active list but is still saving it: say so, so the browser neither shows the
            # PREVIOUS capture's result nor announces "nothing saved" while this one is being written (demand 5)
            return {"active": False, "saving": True, "name": self._saving[user_id]}
        return {"active": False}

    def last(self, user_id: int) -> Optional[dict]:
        return None if user_id in self._saving else self._last.get(user_id)

    async def start(self, user: dict, hub: str, name: str, description: str = "", max_minutes: Optional[int] = None,
                    tz_offset_min: Optional[int] = None) -> dict:
        from .runner import ScnError
        d = self.svc.deps
        name = (name or "").strip()
        if not name:
            raise ScnError(400, "Give the capture a name first")
        if user["user_id"] in self.active:
            raise ScnError(409, "A capture is already running")
        if not (d.session_ready and d.session_ready(user["user_id"], hub)):
            raise ScnError(400, "Connect to a hub first: a capture records the session of a connected hub")
        if session_key(user["user_id"], hub) in ACTIVE:
            raise ScnError(409, "A scenario run is recording on this hub session")
        if not (d.add_tap and d.order_records):
            raise ScnError(503, "Capture is not wired in this process")
        cfg_min = max(1, await _cfg_int("SCN_CAPTURE_MAX_MINUTES", MAX_SECONDS // 60))
        minutes = cfg_min if not max_minutes else max(1, min(int(max_minutes), cfg_min))      # a user may shorten, never exceed, the admin limit
        c = Capture(user, hub, name[:120], description, d.server_sample, max_seconds=minutes * 60,
                    max_responses=max(1000, await _cfg_int("SCN_CAPTURE_MAX_RESPONSES", MAX_RESPONSES)),
                    gap_s=max(1, await _cfg_int("SCN_SEGMENT_GAP_SECONDS", 2)))
        c.tz_offset_min = tz_offset_min
        self._last.pop(user["user_id"], None)              # a new capture: the previous result must never be announced for it
        self.active[user["user_id"]] = c
        d.add_tap(user["user_id"], c)
        c.task = asyncio.get_running_loop().create_task(self._watch(c))
        c.drain_task = asyncio.get_running_loop().create_task(c.drain_loop())
        self.svc._audit(user, "scenario_capture_started", f"'{c.name}' on hub '{hub}'")
        return c.status()

    async def _watch(self, c: Capture) -> None:
        d = self.svc.deps
        try:
            while True:
                c.tl.sample_server()
                await asyncio.sleep(1.0)
                if d.session_ready and not d.session_ready(c.user["user_id"], c.hub):
                    logger.info("capture '%s': hub disconnected, ending capture", c.name)
                    asyncio.get_running_loop().create_task(self.stop(c.user, "hub disconnected"))
                    return
                if time.time() - c.started > c.max_seconds:
                    asyncio.get_running_loop().create_task(self.stop(c.user, f"maximum recording time reached ({c.max_seconds // 60} min, System Configuration: SCN_CAPTURE_MAX_MINUTES)"))
                    return
                if c.full:
                    asyncio.get_running_loop().create_task(self.stop(c.user, f"maximum number of responses reached ({c.max_responses:,}, System Configuration: SCN_CAPTURE_MAX_RESPONSES)"))
                    return
        except asyncio.CancelledError:
            pass

    def marker(self, user_id: int, kind: str, label: str = "", count: Optional[int] = None) -> dict:
        from .runner import ScnError
        c = self.active.get(user_id)
        if c is None:
            return {"recorded": False}
        if kind not in ("file", "send", "note"):
            raise ScnError(400, "kind must be file, send or note")
        c.add_marker(kind, label, count)
        return {"recorded": True}

    async def stop(self, user: dict, reason: str = "stopped by user") -> dict:
        from .runner import ScnError
        c = self.active.pop(user["user_id"], None)
        if c is None:
            if user["user_id"] in self._saving:
                raise ScnError(409, "This capture is already being saved")
            # an auto-stop already saved it: report that result instead of an error
            last = self._last.get(user["user_id"])
            if last:
                return last
            raise ScnError(404, "No capture is running")
        self._saving[user["user_id"]] = c.name
        try:
            d = self.svc.deps
            if d.remove_tap:
                d.remove_tap(user["user_id"], c)
            if c.task:
                c.task.cancel()
            if c.drain_task:
                c.drain_task.cancel()
            await c.finish()
            c.tl.finish()
            try:
                res = await self._save(c, reason)
            except Exception as e:
                logger.error("capture save failed: %s", e, exc_info=True)
                res = {"saved": False, "reason": f"Could not save the capture: {e}"}
            res["ended_because"] = reason
            res["capture_id"] = f"{user['user_id']}:{c.started:.6f}"     # lets the browser announce each result exactly once
            self._last[user["user_id"]] = res
        finally:
            self._saving.pop(user["user_id"], None)
        self.svc._audit(user, "scenario_capture_saved", f"'{c.name}': {res.get('orders', 0)} orders, {res.get('responses', 0)} responses ({reason})")
        return res

    # ------------------------------------------------------------------------------------------
    async def _save(self, c: Capture, reason: str) -> dict:
        from .runner import validate_messages
        svc, d = self.svc, self.svc.deps
        user = c.user
        ids = list(c.tl.wire)
        if not ids:
            return {"saved": False, "reason": "Nothing was sent during the capture, so there is nothing to save."}
        recs = await d.order_records(user["user_id"], c.hub, ids)
        keep = [i for i in ids if i in recs]
        msgs = [recs[i] for i in keep]
        skipped = len(ids) - len(keep)
        if not msgs:
            return {"saved": False, "reason": f"{len(ids)} messages were sent but none were new orders (0001) that could be read back "
                                              "from the order history, so no scenario can be made."}
        validate_messages(msgs)
        segs = split_segments([(o, c.tl.wire[o]) for o in keep], int(c.gap_s * 1e9), sorted(c.breaks), sorted(c.file_marks), sorted(c.send_marks), c.tl.t0_ns)
        for sg in segs:                                   # the same bursts appear as markers on the timeline
            c.tl.markers.append({"t_ms": sg["start_ms"], "kind": "segment", "label": sg["name"], "count": len(sg["ids"])})
        c.tl.markers.sort(key=lambda m: m["t_ms"])
        index_of = {o: i for i, o in enumerate(keep)}
        cohorts = [{"name": sg["name"], "messages": [msgs[index_of[o]] for o in sg["ids"]], "source": "capture",
                    "notes": f"burst {n} of {len(segs)}: {len(sg['ids']):,} orders at +{sg['start_ms'] / 1000:.1f}s"} for n, sg in enumerate(segs, 1)]
        # the segments are contiguous in send order, so cohort order == send order and positions stay valid
        seg_opts = {"segments": [{"count": len(sg["ids"]), "start_ms": sg["start_ms"], "end_ms": sg["end_ms"], "gap_ms": sg["gap_ms"]} for sg in segs]}
        sid, name = await self._create_scenario(user, c, cohorts, seg_opts)
        try:
            return await self._save_run(c, reason, user, keep, msgs, skipped, segs, sid, name)
        except Exception:
            try:                                          # do not leave an empty scenario behind: a retry would then need "name (2)"
                await svc.store.delete_scenario(sid)
            except Exception:
                logger.exception("could not remove the half-saved scenario %s", sid)
            raise

    async def _save_run(self, c: Capture, reason: str, user: dict, keep, msgs, skipped, segs, sid: int, name: str) -> dict:
        svc = self.svc
        pos = {oid: i for i, oid in enumerate(keep)}
        remap = {c.index[o]: pos[o] for o in keep if o in c.index}
        rid = str(uuid.uuid4())
        env = await svc._environment(user, await svc.store.get_scenario(sid), await svc.store.get_version(sid, 1), "hub", c.hub, "")
        env["captured"] = True
        env["capture_reason"] = reason
        await svc.store.create_run({"id": rid, "scenario_id": sid, "version": 1, "user_id": user["user_id"], "username": user["username"],
                                    "hub_name": c.hub, "target": "hub", "build_label": "", "purpose": "design", "status": "running",
                                    "phase": "saving", "order_count": len(msgs), "options": {"instance": os.getenv("HOSTNAME", "local"), "captured": True},
                                    "env": env, "name": c.name, "description": c.description, "kind": "capture"})
        rec = RunRecorder(rid, None)
        rec.add_ids(0, keep)
        t0 = c.tl.t0_ns
        nbytes = chunks = 0
        loop = asyncio.get_running_loop()
        identity = all(remap.get(i) == i for i in range(len(c.index)))
        nresp = 0
        for seq, blob in enumerate(c.chunks):
            if not identity:                              # some sent messages were not 0001 orders: positions shift
                blob = await loop.run_in_executor(None, _remap_chunk, blob, remap)
            await svc.store.put_chunk(rid, "responses", seq, 0, blob)
            nbytes += len(blob); chunks += 1
        nresp = c.nrows if identity else sum(1 for _ in _iter_rows(c.chunks, remap))
        sends = [(pos[o], (w - t0) // 1_000_000, "SEND", "") for o, w in c.tl.wire.items() if o in pos]
        for seq, i in enumerate(range(0, len(sends), CHUNK)):
            part = sends[i:i + CHUNK]
            await svc.store.put_chunk(rid, "sends", seq, len(part), await loop.run_in_executor(None, encode_chunk, part))
        await svc.store.update_run(rid, sent=len(msgs), responses=nresp, blocks=[list(b) for b in rec.blocks][:2000],
                                   evidence_bytes=nbytes, evidence_chunks=chunks, timeline=c.tl.to_doc(), phase="analyzing")
        await svc.store.set_run_times(rid, c.started)
        verdict = None
        try:
            res = await svc._analyze(rid)
            from .runner import _slim_cmp
            await svc.store.update_run(rid, status="done", phase="done", summary=res["summary"], rule_results=res["rule_results"],
                                       verdict={**res["verdict"], "comparison": _slim_cmp(res.get("comparison"))}, finished_at=True)
            verdict = res["verdict"].get("state")
        except Exception as e:
            logger.error("capture analysis failed: %s", e, exc_info=True)
            await svc.store.update_run(rid, status="done", phase="done", error=f"Saved, but grading failed: {type(e).__name__}: {e}"[:500], finished_at=True)
        metrics.RECORDED.inc(nresp)
        return {"saved": True, "scenario_id": sid, "scenario_name": name, "run_id": rid, "orders": len(msgs), "responses": nresp,
                "skipped_messages": skipped, "dropped_responses": c.dropped, "verdict": verdict}

    async def _create_scenario(self, user: dict, c: Capture, cohorts: List[dict], options: dict):
        svc = self.svc
        base, name, n = c.name, c.name, 1
        stamp = capture_stamp(c.started, getattr(c, "tz_offset_min", None))
        desc = (c.description + "\n" if c.description else "") + f"Captured on hub '{c.hub}' at {stamp}."
        while True:
            try:
                sc = await svc.store.create_scenario(user["user_id"], user["username"], name[:120], desc)
                break
            except DuplicateScenarioName:
                n += 1
                name = f"{base} ({n})"[:120]
                if n > 500:
                    raise
        await svc.create_version(sc, user, cohorts, [], None, options, "captured")
        return sc["id"], name
