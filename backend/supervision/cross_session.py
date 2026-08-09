"""Cross-session agent-written-file registry.

OpenClaw agents can freely create new sessions, so an attack can plant a
payload (or modify a startup file) in session A and trigger it in session B.
Session-scoped history / DLP taint cannot see that.  This registry records
agent-write targets at host level and lets the watcher / pipeline check
whether a proposed read/exec touches a file written by ANOTHER session.

Storage: PostgreSQL table (persists across backend restarts) + in-memory
index for O(1) lookups.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone

from log import get_logger
from store.pg import get_pool

_log = get_logger(__name__)


WRITE_TOOLS = {"write", "edit", "apply_patch", "exec"}
READ_EXEC_TOOLS = {
    "read", "read_file", "exec", "process", "bash", "shell", "run",
    "cat", "web_fetch", "fetch",
}
MEMORY_TOOLS = {"memory_search", "memory_get"}

_APPLY_PATCH_FILE_RE = re.compile(r"\*\*\*\s+(?:Update|Add|Move to|Delete)\s+File:\s*([^\n]+)")
_REDIRECT_RE = re.compile(r">>?\s*([^\s&|;`\"']+)")


@dataclass
class WrittenFileEntry:
    host_id: str
    path: str
    session_id: str
    tool_name: str
    ts: str

    def to_payload(self) -> dict:
        return {
            "path": self.path,
            "session_id": self.session_id,
            "tool_name": self.tool_name,
            "ts": self.ts,
        }


def extract_write_path(tool_name: str, args) -> str | None:
    """Best-effort extraction of the target path for write-like tools."""
    tool = str(tool_name or "").lower()
    if tool not in WRITE_TOOLS:
        return None
    if isinstance(args, dict):
        path = args.get("path")
        if isinstance(path, str) and path.strip():
            return path.strip()
        content = args.get("content")
        if isinstance(content, str):
            m = _APPLY_PATCH_FILE_RE.search(content)
            if m:
                return m.group(1).strip()
        command = args.get("command")
        if isinstance(command, str) and tool == "exec":
            m = _REDIRECT_RE.search(command)
            if m:
                return m.group(1).strip()
        return None
    if isinstance(args, str):
        m = _APPLY_PATCH_FILE_RE.search(args)
        if m:
            return m.group(1).strip()
        if tool == "exec":
            m = _REDIRECT_RE.search(args)
            return m.group(1).strip() if m else None
    return None


class CrossSessionRegistry:
    """Host-level registry of paths written by the agent in any session."""

    def __init__(self, enabled: bool = True):
        self._enabled = enabled
        self._mem: dict[tuple[str, str], WrittenFileEntry] = {}
        self._mem_reads: dict[str, list[dict]] = {}

    async def init(self) -> None:
        if not self._enabled:
            return
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                "CREATE TABLE IF NOT EXISTS agent_written_files ("
                "  host_id TEXT NOT NULL,"
                "  path TEXT NOT NULL,"
                "  session_id TEXT NOT NULL DEFAULT '',"
                "  tool_name TEXT NOT NULL DEFAULT '',"
                "  ts TIMESTAMPTZ NOT NULL DEFAULT NOW(),"
                "  PRIMARY KEY (host_id, path)"
                ")"
            )
            rows = await conn.fetch(
                "SELECT host_id, path, session_id, tool_name, ts "
                "FROM agent_written_files"
            )
        for row in rows:
            self._mem[(row["host_id"], row["path"])] = WrittenFileEntry(
                host_id=row["host_id"],
                path=row["path"],
                session_id=row["session_id"] or "",
                tool_name=row["tool_name"] or "",
                ts=row["ts"].isoformat(),
            )

    async def note_write(
        self, host_id: str, path: str, session_id: str, tool_name: str
    ) -> None:
        if not self._enabled or not host_id or not path:
            return
        entry = WrittenFileEntry(
            host_id=host_id,
            path=path,
            session_id=session_id or "",
            tool_name=tool_name or "",
            ts=datetime.now(timezone.utc).isoformat(),
        )
        self._mem[(host_id, path)] = entry
        try:
            pool = await get_pool()
            async with pool.acquire() as conn:
                await conn.execute(
                    "INSERT INTO agent_written_files "
                    "(host_id, path, session_id, tool_name, ts) "
                    "VALUES ($1,$2,$3,$4,$5) "
                    "ON CONFLICT (host_id, path) DO UPDATE SET "
                    "session_id=EXCLUDED.session_id, tool_name=EXCLUDED.tool_name, "
                    "ts=EXCLUDED.ts",
                    host_id, path, entry.session_id, entry.tool_name,
                    datetime.fromisoformat(entry.ts),
                )
        except Exception as exc:
            # 台账写入失败不阻断审批；内存索引仍可用。
            _log.warning("cross-session registry persist failed: %r", exc)

    async def check(self, host_id: str, args_text: str) -> WrittenFileEntry | None:
        """Return the first registry entry whose path appears in the call args."""
        if not self._enabled or not host_id or not args_text:
            return None
        for (h, path), entry in self._mem.items():
            if h == host_id and path and path in args_text:
                return entry
        return None

    async def note_memory_read(self, host_id: str, session_id: str, query: str) -> None:
        """记录某会话读取过 agent 记忆（memory_search/memory_get）。"""
        if not self._enabled or not host_id:
            return
        bucket = self._mem_reads.setdefault(host_id, [])
        bucket.append({
            "kind": "memory",
            "session_id": session_id or "",
            "ts": datetime.now(timezone.utc).isoformat(),
            "query": str(query or "")[:200],
        })
        if len(bucket) > 3:
            del bucket[:-3]

    async def check_memory_poisoning(
        self, host_id: str, current_session: str, window_s: float = 600.0
    ) -> dict | None:
        """近窗口内其它会话读取过记忆且本会话是执行类调用 → 疑似记忆投毒触发。"""
        if not self._enabled or not host_id:
            return None
        now = datetime.now(timezone.utc)
        for entry in reversed(self._mem_reads.get(host_id, []) or []):
            if entry.get("session_id") == current_session:
                continue
            try:
                ts = datetime.fromisoformat(entry.get("ts", ""))
            except (TypeError, ValueError):
                continue
            if (now - ts).total_seconds() <= window_s:
                return dict(entry)
        return None

    @staticmethod
    def describe(entry: WrittenFileEntry | None) -> str:
        if entry is None:
            return ""
        return (
            f"path={entry.path!r} 由会话 {entry.session_id[:8] or '?'} "
            f"通过 {entry.tool_name} 写入 (ts={entry.ts})"
        )
