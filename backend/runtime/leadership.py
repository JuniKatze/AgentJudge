"""Active/standby ownership for the Pointer supervision runtime.

The PostgreSQL advisory lock is the single-writer fence.  A process that does
not own it may serve liveness and read-only diagnostics, but it must not own a
Pointer connection or accept state-changing API requests.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Protocol

from log import get_logger
from store.pg import RuntimeLease


_log = get_logger(__name__)


class Lease(Protocol):
    async def acquire(self) -> bool: ...
    async def healthy(self) -> bool: ...
    async def release(self) -> None: ...


class RuntimeLeadership:
    """Continuously elect exactly one process to own Pointer supervision."""

    def __init__(
        self,
        cluster,
        activate: Callable[[], Awaitable[list[dict]]],
        *,
        lease_factory: Callable[[], Lease] = RuntimeLease,
        poll_interval: float = 1.0,
        takeover_grace: float = 2.5,
    ) -> None:
        self._cluster = cluster
        self._activate = activate
        self._lease_factory = lease_factory
        self._poll_interval = max(0.05, float(poll_interval))
        self._takeover_grace = max(0.0, float(takeover_grace))
        self._lease: Lease | None = None
        self._task: asyncio.Task | None = None
        self._lock = asyncio.Lock()
        self._candidate_since: float | None = None
        self._observed_owner = False
        self._fenced = False
        self.role = "standby"
        self.last_error = ""
        self.last_transition = time.time()

    @property
    def active(self) -> bool:
        return self.role == "active" and not self._fenced

    async def start(self) -> None:
        """Elect immediately when uncontended, then monitor ownership."""
        await self.reconcile_once()
        self._task = asyncio.create_task(
            self._monitor(), name="agentjudge-runtime-leadership",
        )

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        async with self._lock:
            await self._demote()

    async def reconcile_once(self) -> None:
        """Run one deterministic election/health step (also used by tests)."""
        async with self._lock:
            if self.active:
                try:
                    healthy = bool(self._lease and await self._lease.healthy())
                except Exception as exc:
                    healthy = False
                    self.last_error = f"lease health check failed: {exc}"
                if healthy:
                    return
                await self._demote()
                self._observed_owner = True
                # Never reacquire in the same health-check turn that detected
                # ownership loss. This leaves a visible fenced/standby edge and
                # gives another replica a fair chance to take over.
                return

            if self._lease is None:
                candidate = self._lease_factory()
                try:
                    acquired = await candidate.acquire()
                except Exception as exc:
                    self.last_error = f"lease acquisition failed: {exc}"
                    return
                if not acquired:
                    self._observed_owner = True
                    self._candidate_since = None
                    self.last_error = "another instance owns Pointer supervision"
                    return
                self._lease = candidate
                self._candidate_since = time.monotonic()
                self.role = "candidate" if self._observed_owner else "standby"

            grace = self._takeover_grace if self._observed_owner else 0.0
            if time.monotonic() - (self._candidate_since or 0.0) < grace:
                self.role = "candidate"
                return

            try:
                hosts = await self._activate()
                for host in hosts:
                    self._cluster.start(host)
            except Exception as exc:
                self.last_error = f"runtime activation failed: {exc}"
                _log.exception("failed to activate Pointer supervision runtime")
                await self._demote()
                return
            self.role = "active"
            self._fenced = False
            self.last_error = ""
            self.last_transition = time.time()
            _log.info("Pointer supervision runtime is active")

    async def _demote(self) -> None:
        """Make transport inert before releasing (or replacing) ownership."""
        was_active = self.role == "active"
        # Fence HTTP supervision writes immediately, then close every Pointer
        # transport before publishing the stable standby role or releasing the
        # database lock to a successor.
        self._fenced = True
        await self._cluster.stop_all()
        self.role = "standby"
        self.last_transition = time.time()
        self._candidate_since = None
        lease, self._lease = self._lease, None
        if lease is not None:
            try:
                await lease.release()
            except Exception as exc:
                self.last_error = f"lease release failed: {exc}"
                _log.warning("runtime lease release failed: %r", exc)
        self._fenced = False
        if was_active:
            _log.error("Pointer supervision ownership lost; process is standby")

    async def _monitor(self) -> None:
        while True:
            try:
                await asyncio.sleep(self._poll_interval)
                await self.reconcile_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                # The monitor must survive incidental bugs and keep trying to
                # re-establish the safety boundary.
                _log.exception("runtime leadership monitor iteration failed")

    def status(self) -> dict:
        return {
            "role": self.role,
            "supervisionActive": self.active,
            "lastTransition": self.last_transition,
            "error": self.last_error or None,
        }
