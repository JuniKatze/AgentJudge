"""
Per-host Gateway connection management (transport layer).

Replaces the module-globals `host_connections` / `host_status` /
`reconnect_tasks` / `_handler_tasks` and the functions `connect_to_host`,
`_handle_pointer_message` (the receive side only), `_send_decision_to_pointer`,
`broadcast_host_status`, `_start_host_connection`, `_stop_host_connection`.

This component only knows how to talk to host Gateways. What to *do* with an
incoming message is delegated to an injected message handler (the
ApprovalPipeline), so transport and decision logic are decoupled.
"""

import asyncio
import json
import os
import ssl
import uuid
from urllib.parse import urlsplit, urlunsplit
from log import get_logger

_log = get_logger(__name__)

from aiohttp import ClientSession, ClientTimeout, ClientWebSocketResponse, WSMsgType

from .hub import ViewerHub


def normalize_pointer_url(address: str) -> str:
    """Accept legacy host:port or an explicit ws(s) Pointer URI."""
    value = str(address or "").strip()
    explicit = "://" in value
    parsed = urlsplit(value if explicit else f"ws://{value}")
    if parsed.scheme not in ("ws", "wss"):
        raise ValueError("Pointer address scheme must be ws or wss")
    if not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Pointer address must contain a host and no embedded credentials")
    try:
        if parsed.port is None:
            raise ValueError("Pointer address must include a port")
    except ValueError as exc:
        raise ValueError("Pointer address has an invalid port") from exc
    if parsed.query or parsed.fragment:
        raise ValueError("Pointer address must not contain a query or fragment")
    path = parsed.path.rstrip("/") if parsed.path not in ("", "/") else "/pointer"
    return urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))


def pointer_ssl_context(url: str) -> ssl.SSLContext | None:
    if not url.startswith("wss://"):
        return None
    ca_file = os.environ.get("AGENTJUDGE_POINTER_CA_FILE", "").strip() or None
    context = ssl.create_default_context(cafile=ca_file)
    cert_file = os.environ.get("AGENTJUDGE_POINTER_CLIENT_CERT_FILE", "").strip()
    key_file = os.environ.get("AGENTJUDGE_POINTER_CLIENT_KEY_FILE", "").strip()
    if bool(cert_file) != bool(key_file):
        raise RuntimeError("Pointer mTLS requires both client certificate and key files")
    if cert_file:
        context.load_cert_chain(certfile=cert_file, keyfile=key_file)
    return context


class ClusterManager:
    def __init__(
        self, hub: ViewerHub,
        reconnect_base_delay: float = 2.0,
        reconnect_max_delay: float = 30.0,
    ):
        self._hub = hub
        self.host_connections: dict[str, ClientWebSocketResponse | None] = {}
        self.host_status: dict[str, str] = {}
        self.reconnect_tasks: dict[str, asyncio.Task] = {}
        self._handler_tasks: set[asyncio.Task] = set()   # track in-flight message handlers
        self._message_handler = None                     # async (host_id, host_name, raw) -> None
        self._decision_waiters: dict[tuple[str, str], asyncio.Future] = {}
        self._approval_window_waiters: dict[tuple[str, str], asyncio.Future] = {}
        self._reconnect_base_delay = max(0.01, float(reconnect_base_delay))
        self._reconnect_max_delay = max(
            self._reconnect_base_delay, float(reconnect_max_delay)
        )

    def set_message_handler(self, handler) -> None:
        self._message_handler = handler

    async def _handle_message_safely(self, host_id: str, host_name: str, raw: str) -> None:
        """Run one Pointer event without letting a detached task fail silently.

        Approval handlers run concurrently.  An exception used to disappear
        after the task's discard callback, leaving Pointer waiting until its
        timeout.  Unexpected approval-path failures are now visible and
        fail-closed immediately.
        """
        try:
            transport_data = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            transport_data = None
        if isinstance(transport_data, dict) and transport_data.get("type") == "approval_decision_ack":
            decision_id = str(transport_data.get("decisionId") or "")
            waiter = self._decision_waiters.get((host_id, decision_id))
            if waiter is not None and not waiter.done():
                waiter.set_result(transport_data)
            return
        if isinstance(transport_data, dict) and transport_data.get("type") == "approval_window_ack":
            extension_id = str(transport_data.get("extensionId") or "")
            waiter = self._approval_window_waiters.get((host_id, extension_id))
            if waiter is not None and not waiter.done():
                waiter.set_result(transport_data)
            return
        try:
            await self._message_handler(host_id, host_name, raw)
        except asyncio.CancelledError:
            raise
        except Exception:
            _log.exception(f"message handler failed for host {host_name} ({host_id[:8]})")
            try:
                data = json.loads(raw)
            except (TypeError, json.JSONDecodeError):
                return
            tool_call_id = str(data.get("toolCallId") or "")
            if data.get("type") != "approval_request" or not tool_call_id:
                return
            reason = "监管流水线异常 — fail-closed 自动拒绝"
            await self.send_decision_to_pointer(host_id, tool_call_id, "deny", reason)
            await self._hub.broadcast({
                "type": "approval_resolved",
                "toolCallId": tool_call_id,
                "hostId": host_id,
                "decision": "deny",
                "reason": reason,
                "auto": True,
                "decidedBy": "pipeline_error",
            })

    # ── Viewer-facing status broadcast ──
    async def broadcast_host_status(self, host_id: str) -> None:
        await self._hub.broadcast({
            "type": "host_status",
            "hostId": host_id,
            "status": self.host_status.get(host_id, "disconnected"),
        })

    # ── Send back to a host's pointer plugin ──
    async def send_to_host(self, host_id: str, payload: dict) -> bool:
        conn = self.host_connections.get(host_id)
        if conn and not conn.closed:
            await conn.send_str(json.dumps(
                {"protocolVersion": 1, **payload}, ensure_ascii=False
            ))
            return True
        return False

    async def send_decision_to_pointer(
        self, host_id: str, tool_call_id: str, decision: str, reason: str = "",
        decision_id: str = "", ack_timeout: float = 0.75, attempts: int = 2,
    ) -> dict:
        decision_id = decision_id or str(uuid.uuid4())
        payload = {
            "type": "approval_decision",
            "decisionId": decision_id,
            "toolCallId": tool_call_id,
            "decision": "allow" if decision == "allow" else "deny",
        }
        if reason:
            payload["reason"] = reason
        loop = asyncio.get_running_loop()
        waiter = loop.create_future()
        key = (host_id, decision_id)
        self._decision_waiters[key] = waiter
        try:
            for attempt in range(max(1, attempts)):
                if not await self.send_to_host(host_id, payload):
                    return {
                        "acknowledged": False, "applied": False,
                        "decisionId": decision_id, "reason": "host_disconnected",
                    }
                try:
                    ack = await asyncio.wait_for(asyncio.shield(waiter), timeout=max(0.1, ack_timeout))
                    return {
                        "acknowledged": True,
                        "applied": bool(ack.get("applied")),
                        "decisionId": decision_id,
                        "reason": str(ack.get("reason") or ""),
                        "replay": bool(ack.get("replay")),
                        "conflict": bool(ack.get("conflict")),
                        "terminalDecision": ack.get("terminalDecision"),
                    }
                except asyncio.TimeoutError:
                    if attempt + 1 >= max(1, attempts):
                        break
            return {
                "acknowledged": False, "applied": False,
                "decisionId": decision_id, "reason": "ack_timeout",
            }
        finally:
            self._decision_waiters.pop(key, None)
            if not waiter.done():
                waiter.cancel()

    async def open_operator_window(
        self, host_id: str, tool_call_id: str, timeout_seconds: float = 60.0,
        ack_timeout: float = 0.75, attempts: int = 2,
    ) -> dict:
        """Replace Pointer's short analysis timer with a human review window.

        The extension ID makes retries idempotent: an ACK retry cannot keep
        pushing the terminal deadline farther into the future.
        """
        extension_id = str(uuid.uuid4())
        timeout_ms = max(1_000, min(300_000, int(timeout_seconds * 1000)))
        payload = {
            "type": "approval_window",
            "extensionId": extension_id,
            "toolCallId": tool_call_id,
            "timeoutMs": timeout_ms,
        }
        loop = asyncio.get_running_loop()
        waiter = loop.create_future()
        key = (host_id, extension_id)
        self._approval_window_waiters[key] = waiter
        try:
            for attempt in range(max(1, attempts)):
                if not await self.send_to_host(host_id, payload):
                    return {"acknowledged": False, "applied": False, "reason": "host_disconnected"}
                try:
                    ack = await asyncio.wait_for(
                        asyncio.shield(waiter), timeout=max(0.1, ack_timeout)
                    )
                    return {
                        "acknowledged": True,
                        "applied": bool(ack.get("applied")),
                        "extensionId": extension_id,
                        "timeoutMs": int(ack.get("timeoutMs") or timeout_ms),
                        "deadlineAt": str(ack.get("deadlineAt") or ""),
                        "reason": str(ack.get("reason") or ""),
                    }
                except asyncio.TimeoutError:
                    if attempt + 1 >= max(1, attempts):
                        break
            return {"acknowledged": False, "applied": False, "reason": "ack_timeout"}
        finally:
            self._approval_window_waiters.pop(key, None)
            if not waiter.done():
                waiter.cancel()

    # ── Connection (single attempt) ──
    async def connect_to_host(self, host: dict) -> None:
        host_id = host["id"]
        address = host["address"]
        token = host.get("token", "")
        url = normalize_pointer_url(address)
        tls = pointer_ssl_context(url)
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        _handler_tasks_local: set[asyncio.Task] = set()

        self.host_status[host_id] = "connecting"
        asyncio.ensure_future(self.broadcast_host_status(host_id))
        _log.info(f" connecting to {host['name']} ({url})")

        try:
            async with ClientSession(timeout=ClientTimeout(total=10)) as session:
                async with session.ws_connect(
                    url, heartbeat=30, headers=headers,
                    ssl=tls if tls is not None else True,
                ) as ws:
                    self.host_connections[host_id] = ws
                    self.host_status[host_id] = "connected"
                    asyncio.ensure_future(self.broadcast_host_status(host_id))
                    _log.info(f" connected to {host['name']}")

                    async for msg in ws:
                        if msg.type == WSMsgType.TEXT:
                            # Fire-and-forget: process messages concurrently
                            task = asyncio.create_task(
                                self._handle_message_safely(host_id, host["name"], msg.data)
                            )
                            self._handler_tasks.add(task)
                            _handler_tasks_local.add(task)
                            task.add_done_callback(self._handler_tasks.discard)
                            task.add_done_callback(_handler_tasks_local.discard)
                        elif msg.type in (WSMsgType.CLOSED, WSMsgType.ERROR):
                            break

            # ws block exited normally: was connected, now dropped → back to 未连接
            self.host_status[host_id] = "disconnected"
            asyncio.ensure_future(self.broadcast_host_status(host_id))

        except asyncio.CancelledError:
            self.host_connections.pop(host_id, None)
            self.host_status[host_id] = "disconnected"
            asyncio.ensure_future(self.broadcast_host_status(host_id))
            # Cancel in-flight handlers for this host
            for t in list(_handler_tasks_local):
                t.cancel()
            _log.info(f" connection task cancelled for {host['name']}")
            raise

        except Exception as exc:
            msg_text = str(exc)[:120]
            self.host_status[host_id] = "failed"
            asyncio.ensure_future(self.broadcast_host_status(host_id))
            _log.warning(
                f"failed to connect to {host['name']}: {msg_text} "
                f"(no retry; click to retry)"
            )

        finally:
            self.host_connections[host_id] = None

    # ── Task lifecycle ──
    async def _maintain_connection(self, host: dict) -> None:
        """Keep an enabled host connected without trapping connect_to_host in a loop.

        The single-attempt primitive remains independently testable.  This owner
        task retries with bounded backoff so AgentJudge/Agent-Gateway startup
        order or a brief Gateway restart cannot leave the host permanently
        disconnected.
        """
        delay = self._reconnect_base_delay
        while True:
            await self.connect_to_host(host)
            was_connected = self.host_status.get(host["id"]) == "disconnected"
            if was_connected:
                delay = self._reconnect_base_delay
            await asyncio.sleep(delay)
            if not was_connected:
                delay = min(self._reconnect_max_delay, delay * 2)

    def start(self, host: dict) -> None:
        host_id = host["id"]
        existing = self.reconnect_tasks.get(host_id)
        if existing and not existing.done():
            existing.cancel()
        task = asyncio.ensure_future(self._maintain_connection(host))
        self.reconnect_tasks[host_id] = task

    def stop(self, host_id: str) -> None:
        task = self.reconnect_tasks.pop(host_id, None)
        if task and not task.done():
            task.cancel()
        self.host_connections.pop(host_id, None)
        self.host_status.pop(host_id, None)
        for (waiter_host, _), waiter in list(self._decision_waiters.items()):
            if waiter_host == host_id and not waiter.done():
                waiter.set_result({"applied": False, "reason": "host_disconnected"})

    async def shutdown(self) -> None:
        for host_id in list(self.reconnect_tasks):
            self.stop(host_id)
        for t in list(self._handler_tasks):
            t.cancel()
