"""Per-host Gateway connection management (transport layer).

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
from ..log import get_logger

_log = get_logger(__name__)

from aiohttp import ClientSession, ClientTimeout, ClientWebSocketResponse, WSMsgType

from .hub import ViewerHub


class ClusterManager:
    def __init__(self, hub: ViewerHub):
        self._hub = hub
        self.host_connections: dict[str, ClientWebSocketResponse | None] = {}
        self.host_status: dict[str, str] = {}
        self.reconnect_tasks: dict[str, asyncio.Task] = {}
        self._handler_tasks: set[asyncio.Task] = set()   # track in-flight message handlers
        self._message_handler = None                     # async (host_id, host_name, raw) -> None

    def set_message_handler(self, handler) -> None:
        self._message_handler = handler

    # ── Viewer-facing status broadcast ──
    async def broadcast_host_status(self, host_id: str) -> None:
        await self._hub.broadcast({
            "type": "host_status",
            "hostId": host_id,
            "status": self.host_status.get(host_id, "disconnected"),
        })

    # ── Send back to a host's pointer plugin ──
    async def send_to_host(self, host_id: str, payload: dict) -> None:
        conn = self.host_connections.get(host_id)
        if conn and not conn.closed:
            await conn.send_str(json.dumps(payload, ensure_ascii=False))

    async def send_decision_to_pointer(self, host_id: str, tool_call_id: str, decision: str, reason: str = "") -> None:
        payload = {
            "type": "approval_decision",
            "toolCallId": tool_call_id,
            "decision": "allow" if decision == "allow" else "deny",
        }
        if reason:
            payload["reason"] = reason
        await self.send_to_host(host_id, payload)

    # ── Connection (single attempt) ──
    async def connect_to_host(self, host: dict) -> None:
        host_id = host["id"]
        address = host["address"]
        token = host.get("token", "")
        url = f"ws://{address}/pointer"
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        _handler_tasks_local: set[asyncio.Task] = set()

        self.host_status[host_id] = "connecting"
        await self.broadcast_host_status(host_id)
        _log.info(f" connecting to {host['name']} ({url})")

        try:
            async with ClientSession(timeout=ClientTimeout(total=10)) as session:
                async with session.ws_connect(url, heartbeat=30, headers=headers) as ws:
                    self.host_connections[host_id] = ws
                    self.host_status[host_id] = "connected"
                    await self.broadcast_host_status(host_id)
                    _log.info(f" connected to {host['name']}")

                    async for msg in ws:
                        if msg.type == WSMsgType.TEXT:
                            # Fire-and-forget: process messages concurrently
                            task = asyncio.create_task(
                                self._message_handler(host_id, host["name"], msg.data)
                            )
                            self._handler_tasks.add(task)
                            _handler_tasks_local.add(task)
                            task.add_done_callback(self._handler_tasks.discard)
                            task.add_done_callback(_handler_tasks_local.discard)
                        elif msg.type in (WSMsgType.CLOSED, WSMsgType.ERROR):
                            break

            # ws block exited normally: was connected, now dropped → back to 未连接
            self.host_status[host_id] = "disconnected"
            await self.broadcast_host_status(host_id)

        except asyncio.CancelledError:
            self.host_connections.pop(host_id, None)
            self.host_status[host_id] = "disconnected"
            await self.broadcast_host_status(host_id)
            # Cancel in-flight handlers for this host
            for t in list(_handler_tasks_local):
                t.cancel()
            _log.info(f" connection task cancelled for {host['name']}")
            return

        except Exception as exc:
            msg_text = str(exc)[:120]
            self.host_status[host_id] = "failed"
            await self.broadcast_host_status(host_id)
            _log.warning(
                f"failed to connect to {host['name']}: {msg_text} "
                f"(no retry; click to retry)"
            )

        finally:
            self.host_connections[host_id] = None

    # ── Task lifecycle ──
    def start(self, host: dict) -> None:
        host_id = host["id"]
        existing = self.reconnect_tasks.get(host_id)
        if existing and not existing.done():
            existing.cancel()
        task = asyncio.ensure_future(self.connect_to_host(host))
        self.reconnect_tasks[host_id] = task

    def stop(self, host_id: str) -> None:
        task = self.reconnect_tasks.pop(host_id, None)
        if task and not task.done():
            task.cancel()
        self.host_connections.pop(host_id, None)
        self.host_status.pop(host_id, None)

    async def shutdown(self) -> None:
        for host_id in list(self.reconnect_tasks):
            self.stop(host_id)
        for t in list(self._handler_tasks):
            t.cancel()
