"""Verify that a restore contains the supervision source of truth."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

# 可能从仓库根目录经 ops/restore-drill.sh 调用：确保 backend 包可导入。
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


REQUIRED_TABLES = (
    "schema_migrations",
    "config_global",
    "agents",
    "agent_groups",
    "approval_states",
    "approval_state_changes",
    "tool_calls",
    "model_runs",
    "review_items",
    "audit_tips",
)


async def main() -> None:
    from audit.store import AuditStore
    from store.pg import close_pool, get_pool, require_tables

    await require_tables(*REQUIRED_TABLES)
    pool = await get_pool()
    migration_count = await pool.fetchval("SELECT COUNT(*) FROM schema_migrations")
    if not migration_count:
        raise RuntimeError("restored database has no migration history")

    audit = AuditStore()
    await audit.init()
    integrity = await audit.verify_integrity()
    if not integrity.get("ok"):
        raise RuntimeError(f"restored audit integrity failed: {integrity.get('reason')}")
    print(
        "restore verified: "
        f"{migration_count} migrations, {integrity.get('verified', 0)} audit rows"
    )
    await audit.close()
    await close_pool()


if __name__ == "__main__":
    asyncio.run(main())
