"""Verify that a restore contains the supervision source of truth."""

from __future__ import annotations

import asyncio
import json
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
    if len(sys.argv) not in {2, 3}:
        raise RuntimeError(
            "usage: verify_restore.py MANIFEST.json [--require-drill-fixture]"
        )
    require_fixture = len(sys.argv) == 3 and sys.argv[2] == "--require-drill-fixture"
    if len(sys.argv) == 3 and not require_fixture:
        raise RuntimeError("unknown verify_restore option")
    manifest = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    if manifest.get("schema") != 1 or not isinstance(manifest.get("state"), dict):
        raise RuntimeError("backup manifest is invalid")

    from audit.store import AuditStore
    from scripts.backup_state import (
        capture_drill_fixture,
        capture_state,
        require_named_drill_fixture,
        require_nonempty_restore_fixture,
    )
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
    async with pool.acquire() as connection:
        restored_state = await capture_state(connection)
        drill_fixture = await capture_drill_fixture(connection)
    require_nonempty_restore_fixture(restored_state)
    if restored_state != manifest["state"]:
        raise RuntimeError("restored database does not match the backup manifest")
    if drill_fixture != manifest.get("drill_fixture"):
        raise RuntimeError("restored drill fields do not match the backup manifest")
    if require_fixture:
        require_named_drill_fixture(drill_fixture)
    print(
        "restore verified: "
        f"{migration_count} migrations, {integrity.get('verified', 0)} audit rows, "
        f"{restored_state['decisions']['count']} decisions, "
        f"{restored_state['reviews']['count']} reviews, external anchor matched"
    )
    await audit.close()
    await close_pool()


if __name__ == "__main__":
    asyncio.run(main())
