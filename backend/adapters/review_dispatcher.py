"""Lifecycle-managed delivery of post-hoc review notifications."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from log import get_logger
from time_budget import (
    NOTIFY_RETRY_DELAY_ATTEMPT2_S,
    NOTIFY_RETRY_DELAY_ATTEMPT3_S,
    NOTIFY_RETRY_MAX_ATTEMPTS,
    REVIEW_DIGEST_INTERVAL_S,
    REVIEW_DIGEST_MAX_ITEMS,
)
from .notify import build_review_message, normalize_notify_config, send_review_notification

_log = get_logger(__name__)


class ReviewNotificationDispatcher:
    """Batch, retry and audit review notifications outside app startup wiring."""

    def __init__(self, config: Callable[[], dict], audit) -> None:
        self._config = config
        self._audit = audit
        self._digest: list[dict] = []
        self._digest_task: asyncio.Task | None = None
        self._tasks: set[asyncio.Task] = set()

    def _spawn(self, coroutine) -> asyncio.Task:
        task = asyncio.create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def notify(self, item: dict) -> None:
        try:
            config = normalize_notify_config(self._config())
            alerts = config.get("reviewAlerts") or {}
            if not config.get("enabled") or not alerts.get("enabled", False):
                return
            if str(item.get("priority") or "") in (
                alerts.get("immediatePriorities") or ["critical"]
            ):
                await self._deliver([item])
                return
            self._digest.append(item)
            max_items = int(alerts.get("maxDigestItems") or REVIEW_DIGEST_MAX_ITEMS)
            if len(self._digest) >= max_items:
                await self._send_digest()
            elif self._digest_task is None or self._digest_task.done():
                self._digest_task = self._spawn(self._flush_later())
        except Exception as exc:
            _log.warning("review notification dispatch failed: %r", exc)

    async def _deliver(self, items: list[dict], attempt: int = 1) -> None:
        config = normalize_notify_config(self._config())
        channels = [
            channel for channel in ("email", "feishu")
            if (config.get(channel) or {}).get("enabled")
        ]
        if not channels:
            return
        result = await send_review_notification(
            config, build_review_message(config, items),
        )
        failed = []
        for channel in channels:
            ok = result.get(channel) is True
            error = next(
                (value for value in result["errors"] if value.startswith(f"{channel}:")),
                "",
            )
            for item in items:
                try:
                    await self._audit.note_notification(
                        str(item.get("tool_call_id") or ""), channel,
                        "sent" if ok else "failed", error, attempt,
                    )
                except Exception as exc:
                    _log.warning(
                        "notification audit persist failed call=%s channel=%s: %r",
                        str(item.get("tool_call_id") or "")[:8], channel, exc,
                    )
            if not ok:
                failed.append(channel)
        if failed and attempt < NOTIFY_RETRY_MAX_ATTEMPTS:
            delay = (
                NOTIFY_RETRY_DELAY_ATTEMPT3_S
                if attempt == 2 else NOTIFY_RETRY_DELAY_ATTEMPT2_S
            )
            self._spawn(self._retry(items, attempt + 1, delay))

    async def _retry(self, items: list[dict], attempt: int, delay: float) -> None:
        await asyncio.sleep(delay)
        await self._deliver(items, attempt)

    async def _flush_later(self) -> None:
        alerts = normalize_notify_config(self._config()).get("reviewAlerts") or {}
        interval = int(alerts.get("digestIntervalSeconds") or REVIEW_DIGEST_INTERVAL_S)
        await asyncio.sleep(max(1, interval))
        self._digest_task = None
        await self._send_digest()

    async def _send_digest(self) -> None:
        if self._digest_task is not None and not self._digest_task.done():
            self._digest_task.cancel()
        self._digest_task = None
        items, self._digest = self._digest, []
        if items:
            await self._deliver(items)

    async def close(self) -> None:
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
        self._digest_task = None
