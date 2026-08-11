"""Progress heartbeat support for approval orchestration."""

import asyncio
import inspect
import time
from datetime import datetime, timezone

from log import get_logger

_log = get_logger(__name__)


class ApprovalProgressMixin:
    """Emit observable progress while a healthy Backend owns an approval."""

    async def _update_approval_progress(
        self, host_id: str, tool_call_id: str, update: dict | None = None,
    ) -> None:
        key = (host_id, tool_call_id)
        state = self._progress_state.get(key)
        if state is None:
            return
        state.update(update or {})
        state["sequence"] += 1
        state["elapsedMs"] = int((time.monotonic() - state["startedMono"]) * 1000)
        if state.get("modelStartedMono") is not None:
            state["modelElapsedMs"] = int(
                (time.monotonic() - float(state["modelStartedMono"])) * 1000
            )
        state["lastHeartbeatAt"] = datetime.now(timezone.utc).isoformat()
        payload = {
            "type": "approval_progress",
            "toolCallId": tool_call_id,
            "hostId": host_id,
            "leaseId": state["leaseId"],
            "sequence": state["sequence"],
            "phase": state.get("phase", "evaluating"),
            "model": state.get("model", ""),
            "iteration": int(state.get("iteration") or 0),
            "elapsedMs": state["elapsedMs"],
            "modelElapsedMs": int(state.get("modelElapsedMs") or 0),
            "fallbackReason": state.get("fallbackReason", ""),
            "lastHeartbeatAt": state["lastHeartbeatAt"],
            **self._version_field(host_id, tool_call_id),
        }
        send = getattr(self._cluster, "send_to_host", None)
        if send is not None:
            try:
                sent = send(host_id, payload)
                if inspect.isawaitable(sent):
                    await sent
            except Exception as exc:
                _log.info("approval progress transport unavailable: %r", exc)
        try:
            await self._broadcast(payload)
        except Exception as exc:
            _log.info("approval progress viewer broadcast failed: %r", exc)

    async def _progress_heartbeat(self, host_id: str, tool_call_id: str) -> None:
        while (host_id, tool_call_id) in self._progress_state:
            try:
                await self._update_approval_progress(host_id, tool_call_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                _log.info("approval progress heartbeat failed: %r", exc)
            await asyncio.sleep(5)

    async def _start_approval_progress(
        self, host_id: str, tool_call_id: str, lease_id: str,
    ) -> None:
        key = (host_id, tool_call_id)
        owner = asyncio.current_task()
        if owner is None:
            return
        self._active_approvals[key] = owner
        self._progress_state[key] = {
            "leaseId": lease_id,
            "sequence": 0,
            "phase": "deterministic_checks",
            "model": "",
            "iteration": 0,
            "modelElapsedMs": 0,
            "fallbackReason": "",
            "startedMono": time.monotonic(),
        }
        heartbeat = asyncio.create_task(self._progress_heartbeat(host_id, tool_call_id))
        self._progress_tasks[key] = heartbeat

        def cleanup(_task) -> None:
            if self._active_approvals.get(key) is owner:
                self._active_approvals.pop(key, None)
                self._progress_state.pop(key, None)
                progress_task = self._progress_tasks.pop(key, None)
                if progress_task is not None:
                    progress_task.cancel()

        owner.add_done_callback(cleanup)
        await asyncio.sleep(0)
