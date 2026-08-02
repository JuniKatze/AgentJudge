"""待审批注册表：PostgreSQL 持久化 + 进程内降级。

多实例部署下，pending 注册表必须共享：任何一个 Backend 实例都能看到并裁决
同一批待审批，`claim` 用数据库原子 UPDATE 保证 first-writer-wins，避免双实例
同时处理同一事件。单实例/测试环境（无 DB 时）退化为进程内 dict，行为一致。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pending_asks (
    tool_call_id TEXT PRIMARY KEY,
    host_id      TEXT NOT NULL DEFAULT '',
    item         JSONB NOT NULL DEFAULT '{}'::jsonb,
    claimed_by   TEXT NOT NULL DEFAULT '',
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_pending_asks_claimed
    ON pending_asks(claimed_by, created_at);
"""


def _dumps(item: dict) -> str:
    return json.dumps(item or {}, ensure_ascii=False, default=str)


def _loads(raw: Any) -> dict:
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {}
    return dict(raw or {})


class PendingRegistry:
    """async 统一接口；`use_db=True` 时落 PG，否则进程内 dict。"""

    def __init__(self, use_db: bool = False):
        self._use_db = bool(use_db)
        self._mem: dict[str, dict] = {}
        self._mem_claimed: dict[str, str] = {}
        if use_db:
            self._init_db()

    def _init_db(self) -> None:
        from store.pg import get_pool
        import asyncio

        async def _ensure():
            pool = await get_pool()
            async with pool.acquire() as conn:
                await conn.execute(_SCHEMA)

        try:
            asyncio.get_event_loop().create_task(_ensure())
        except RuntimeError:
            pass

    async def _db(self):
        from store.pg import get_pool
        return await get_pool()

    async def add(self, tool_call_id: str, item: dict) -> None:
        if not self._use_db:
            self._mem[tool_call_id] = item
            self._mem_claimed.pop(tool_call_id, None)
            return
        pool = await self._db()
        async with pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO pending_asks (tool_call_id, host_id, item, claimed_by) "
                "VALUES ($1,$2,$3::jsonb,'') "
                "ON CONFLICT (tool_call_id) DO UPDATE SET "
                "item=EXCLUDED.item, claimed_by='', updated_at=NOW()",
                tool_call_id, str(item.get("host_id") or ""), _dumps(item),
            )

    async def get(self, tool_call_id: str) -> dict | None:
        if not self._use_db:
            return self._mem.get(tool_call_id)
        pool = await self._db()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT item FROM pending_asks WHERE tool_call_id=$1",
                tool_call_id,
            )
        return _loads(row["item"]) if row else None

    async def pop(self, tool_call_id: str) -> dict | None:
        if not self._use_db:
            return self._mem.pop(tool_call_id, None)
        pool = await self._db()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "DELETE FROM pending_asks WHERE tool_call_id=$1 "
                "RETURNING item", tool_call_id,
            )
        return _loads(row["item"]) if row else None

    async def claim(self, tool_call_id: str, operator: str
                    ) -> tuple[dict | None, str]:
        """原子认领；已认领时返回 (None, 认领者)。"""
        if not self._use_db:
            item = self._mem.pop(tool_call_id, None)
            if item is None:
                return None, self._mem_claimed.get(tool_call_id, "")
            self._mem_claimed[tool_call_id] = operator
            if len(self._mem_claimed) > 4000:
                self._mem_claimed.pop(next(iter(self._mem_claimed)), None)
            return item, operator
        pool = await self._db()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "UPDATE pending_asks SET claimed_by=$2, updated_at=NOW() "
                "WHERE tool_call_id=$1 AND claimed_by='' RETURNING item",
                tool_call_id, operator,
            )
            if row is not None:
                return _loads(row["item"]), operator
            winner = await conn.fetchval(
                "SELECT claimed_by FROM pending_asks WHERE tool_call_id=$1",
                tool_call_id,
            )
            return None, str(winner or "")

    async def items(self) -> list[tuple[str, dict]]:
        if not self._use_db:
            return list(self._mem.items())
        pool = await self._db()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT tool_call_id, item FROM pending_asks "
                "WHERE claimed_by='' ORDER BY created_at"
            )
        return [(str(r["tool_call_id"]), _loads(r["item"])) for r in rows]

    async def clear(self) -> None:
        if not self._use_db:
            self._mem.clear()
            return
        pool = await self._db()
        async with pool.acquire() as conn:
            await conn.execute("DELETE FROM pending_asks")

    async def has(self) -> bool:
        if not self._use_db:
            return bool(self._mem)
        pool = await self._db()
        async with pool.acquire() as conn:
            return bool(await conn.fetchval(
                "SELECT EXISTS(SELECT 1 FROM pending_asks WHERE claimed_by='')"
            ))
