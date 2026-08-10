"""Periodic Pointer connectivity health alerts.

The self-check endpoint reports Pointer state on demand; this monitor turns
that same signal into a sustained notification stream over the configured
channels (feishu/email), so an all-offline supervision runtime does not
silently degrade.  Alerts are rate-limited: the first alert fires after
``AGENTJUDGE_HEALTH_ALERT_AFTER_S`` of continuous offline (default 120s, so
short connection flaps do not spam), then re-alerts every
``AGENTJUDGE_HEALTH_REALERT_EVERY_S`` (default 1h) while offline.  A recovery
notice is sent once when connectivity returns, and every alert is persisted
to the alerts table for the dashboard.
"""

from __future__ import annotations

import asyncio
import os
import time

from log import get_logger
from adapters.notify import normalize_notify_config, send_review_notification

_log = get_logger(__name__)

DEFAULT_CHECK_INTERVAL_S = 60
DEFAULT_ALERT_AFTER_S = 120
DEFAULT_REALERT_EVERY_S = 3600

_ALERT_SESSION = "health:pointer"


def _env_int(name: str, default: int) -> int:
    try:
        return max(5, int(os.environ.get(name, "") or 0) or default)
    except ValueError:
        return default


class PointerHealthMonitor:
    """Periodic Pointer-connectivity watchdog with rate-limited alerts."""

    def __init__(
        self,
        *,
        registry,
        cluster,
        notify_config,
        audit,
        send=None,
    ) -> None:
        self._registry = registry
        self._cluster = cluster
        self._notify_config = notify_config  # callable -> notify config dict
        self._audit = audit
        self._send = send or send_review_notification
        self._interval_s = _env_int(
            "AGENTJUDGE_HEALTH_CHECK_INTERVAL_S", DEFAULT_CHECK_INTERVAL_S,
        )
        self._alert_after_s = _env_int(
            "AGENTJUDGE_HEALTH_ALERT_AFTER_S", DEFAULT_ALERT_AFTER_S,
        )
        self._realert_every_s = _env_int(
            "AGENTJUDGE_HEALTH_REALERT_EVERY_S", DEFAULT_REALERT_EVERY_S,
        )
        self._offline_since: float | None = None
        self._last_alert_at: float | None = None
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(
                self._loop(), name="agentjudge-pointer-health",
            )

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def _loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(self._interval_s)
                await self._check_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                # The watchdog must survive incidental bugs and keep trying.
                _log.warning("pointer health monitor iteration failed: %r", exc)

    async def _check_once(self) -> None:
        hosts = [host for host in self._registry.all() if host.get("enabled", True)]
        if not hosts:
            # No registered hosts is a configuration state, not an outage.
            self._offline_since = None
            self._last_alert_at = None
            return
        connected = sum(
            1 for host in hosts
            if self._cluster.host_status.get(host["id"]) == "connected"
        )
        now = time.monotonic()
        if connected == 0:
            if self._offline_since is None:
                self._offline_since = now
            offline_s = now - self._offline_since
            if offline_s >= self._alert_after_s and (
                self._last_alert_at is None
                or now - self._last_alert_at >= self._realert_every_s
            ):
                self._last_alert_at = now
                await self._send_alert(len(hosts), offline_s)
            return
        recovered = self._offline_since is not None
        self._offline_since = None
        self._last_alert_at = None
        if recovered:
            await self._send_recovery(connected, len(hosts))

    # ── Delivery ───────────────────────────────────────────────────────────

    async def _send_alert(self, total: int, offline_s: int) -> None:
        minutes = max(1, int(offline_s // 60))
        message = {
            "subject": f"[AgentJudge] Pointer 全部离线 · {total} 台主机",
            "text": (
                f"Pointer 已连续 {minutes} 分钟无在线主机（共 {total} 台已启用），"
                "事件无法送达。请检查 openclaw 容器与插件连接。"
            ),
            "digest": False,
        }
        await self._deliver("pointer_offline", message, detail=f"offline {int(offline_s)}s")

    async def _send_recovery(self, connected: int, total: int) -> None:
        message = {
            "subject": f"[AgentJudge] Pointer 已恢复 · {connected}/{total} 台在线",
            "text": f"Pointer 连接已恢复：{connected}/{total} 台已启用主机在线。",
            "digest": False,
        }
        await self._deliver("pointer_recovered", message, detail=f"connected {connected}/{total}")

    async def _deliver(self, kind: str, message: dict, *, detail: str) -> None:
        try:
            config = normalize_notify_config(self._notify_config())
            if config.get("enabled"):
                await self._send(config, message)
        except Exception as exc:
            _log.warning("pointer health alert delivery failed: %r", exc)
        try:
            if self._audit is not None:
                await self._audit.note_alert(
                    session_id=_ALERT_SESSION, source="health_monitor",
                    kind=kind, detail=detail,
                )
        except Exception as exc:
            _log.warning("pointer health alert audit persist failed: %r", exc)
