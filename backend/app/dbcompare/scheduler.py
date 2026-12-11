"""Orchestrator: starts queued runs in worker processes and watches them.

Runs every couple of seconds in each backend. Claiming a run is one UPDATE ... FOR UPDATE SKIP LOCKED, so with several
backends every run starts exactly once. A worker is a separate process (python -m dbcompare.worker RUN_ID): comparing
millions of rows never slows the API. Its heartbeat is in dbc_runs; a run whose heartbeat stops (worker crashed,
backend restarted, container gone) is put back in the queue and resumes from its checkpoints, up to max_attempts.
"""
from __future__ import annotations

import asyncio
import logging
import os
import socket
import sys
from typing import Dict, Optional

from .store import Store

logger = logging.getLogger(__name__)
STALE_S = int(os.getenv("DBC_HEARTBEAT_STALE_S", "60"))
_APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Scheduler:
    def __init__(self, store: Store):
        self.s = store
        self.me = f"{socket.gethostname()}:{os.getpid()}"
        self.procs: Dict[int, asyncio.subprocess.Process] = {}
        self._ticks = 0

    async def loop(self, every: float = 2.0) -> None:
        while True:
            try:
                await self.tick()
            except Exception:
                logger.exception("dbcompare scheduler tick failed")
            await asyncio.sleep(every)

    async def tick(self) -> None:
        self._ticks += 1
        pol = await self.s.policies()
        await self._watchdog(int(pol["max_attempts"]))
        if self._ticks % 1800 == 1:                 # about hourly
            await self._retention(int(pol["retention_days"]))
        if pol.get("kill_switch"):
            await self.s.exec("UPDATE dbc_runs SET status = 'cancel_requested' WHERE status IN ('running', 'pause_requested')")
            return
        while True:
            busy = await self.s.val("SELECT COUNT(*) FROM dbc_runs WHERE status IN ('running', 'pause_requested', 'cancel_requested')")
            if busy >= int(pol["max_concurrent_runs"]):
                return
            r = await self.s.returning(
                "UPDATE dbc_runs SET status = 'running', owner = :o, heartbeat_at = now() WHERE id = ("
                "SELECT id FROM dbc_runs WHERE status IN ('queued', 'resume_requested') ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING id",
                o=self.me)
            if not r:
                return
            await self._spawn(r["id"])

    async def _spawn(self, run_id: int) -> None:
        await self.s.event(run_id, f"Starting a worker on {socket.gethostname()}")
        try:
            p = await asyncio.create_subprocess_exec(sys.executable, "-m", "dbcompare.worker", str(run_id), cwd=_APP_DIR, env=dict(os.environ))
        except Exception as e:
            await self.s.exec("UPDATE dbc_runs SET status = 'queued', owner = '' WHERE id = :r", r=run_id)
            await self.s.event(run_id, f"Could not start a worker: {e}", "error")
            return
        self.procs[run_id] = p
        asyncio.create_task(self._reap(run_id, p))

    async def _reap(self, run_id: int, p: asyncio.subprocess.Process) -> None:
        rc = await p.wait()
        self.procs.pop(run_id, None)
        if rc != 0:
            st = await self.s.val("SELECT status FROM dbc_runs WHERE id = :r", r=run_id)
            if st in ("running", "pause_requested", "cancel_requested"):
                await self._recover(run_id, st, f"the worker exited with code {rc}", int((await self.s.policies())["max_attempts"]))

    async def _watchdog(self, max_attempts: int) -> None:
        for r in await self.s.all("SELECT id, status FROM dbc_runs WHERE status IN ('running', 'pause_requested', 'cancel_requested') "
                                  "AND (heartbeat_at IS NULL OR heartbeat_at < now() - make_interval(secs => :s))", s=STALE_S):
            if r["id"] in self.procs and self.procs[r["id"]].returncode is None:
                continue                            # our worker is alive (a long step): give it time
            await self._recover(r["id"], r["status"], f"no heartbeat for {STALE_S} s", max_attempts)

    async def _recover(self, run_id: int, status: str, why: str, max_attempts: int) -> None:
        if status == "cancel_requested":
            await self.s.exec("UPDATE dbc_runs SET status = 'cancelled', finished_at = now(), owner = '' WHERE id = :r", r=run_id)
            await self.s.event(run_id, f"Cancelled ({why})", "warning")
        elif status == "pause_requested":
            await self.s.exec("UPDATE dbc_runs SET status = 'paused', owner = '' WHERE id = :r", r=run_id)
            await self.s.event(run_id, f"Paused ({why})", "warning")
        else:
            r = await self.s.returning("UPDATE dbc_runs SET status = CASE WHEN attempts >= :m THEN 'failed' ELSE 'queued' END, owner = '', "
                                       "error_code = CASE WHEN attempts >= :m THEN 'worker_lost' ELSE error_code END, "
                                       "finished_at = CASE WHEN attempts >= :m THEN now() ELSE finished_at END WHERE id = :r RETURNING status", m=max_attempts, r=run_id)
            if r and r["status"] == "failed":
                await self.s.event(run_id, f"Failed: the worker was lost {max_attempts} times ({why})", "error")
            else:
                await self.s.event(run_id, f"Worker lost ({why}): queued to resume from its checkpoints", "warning")

    async def _retention(self, days: int) -> None:
        if days <= 0:
            return
        n = await self.s.exec("DELETE FROM dbc_runs WHERE finished_at < now() - make_interval(days => :d) "
                              "AND status IN ('completed','completed_with_warnings','partially_completed','failed','cancelled','invalidated')", d=days)
        if n:
            logger.info("dbcompare retention: deleted %d run(s) older than %d days", n, days)


scheduler: Optional[Scheduler] = None
