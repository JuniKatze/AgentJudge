# dashboard/tests/test_audit_blocks.py
"""Tests for AuditStore.recent_blocks() and GET /api/audit/blocks handler."""

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer, TestClient

from agentjudge.audit.store import AuditStore
from agentjudge.http_api import handle_audit_blocks


# ── AuditStore unit tests ─────────────────────────────────────────────────────

def _make(tmp_path):
    s = AuditStore(tmp_path / "audit.db")
    s.init()
    return s


def _rec(s, tool="bash", final="allow", host="h1", host_name="HostOne",
         session="sess1", decided="watcher", sev="low", rule=None, ts="2026-06-27T10:00:00Z"):
    s.record({
        "session_id": session,
        "host_id": host,
        "host_name": host_name,
        "ts": ts,
        "tool_name": tool,
        "args": '{"cmd":"ls"}',
        "rule_hit": rule,
        "watcher_decision": final if not rule else None,
        "severity": sev,
        "confidence": 0.9,
        "watcher_reason": "reason",
        "watcher_reasoning": "",
        "final_action": final,
        "final_reason": "because",
        "decided_by": decided,
    })


def test_recent_blocks_returns_only_non_allow(tmp_path):
    s = _make(tmp_path)
    _rec(s, tool="allowed_tool", final="allow")
    _rec(s, tool="denied_tool", final="deny", decided="rules", rule="etc-shadow")
    _rec(s, tool="human_tool", final="human_review", decided="operator")

    blocks = s.recent_blocks()
    assert len(blocks) == 2
    tool_names = {b["tool_name"] for b in blocks}
    assert "denied_tool" in tool_names
    assert "human_tool" in tool_names
    assert "allowed_tool" not in tool_names


def test_recent_blocks_newest_first(tmp_path):
    s = _make(tmp_path)
    _rec(s, tool="first_blocked", final="deny", ts="2026-06-27T08:00:00Z")
    _rec(s, tool="second_blocked", final="deny", ts="2026-06-27T09:00:00Z")
    _rec(s, tool="third_blocked", final="deny", ts="2026-06-27T10:00:00Z")

    blocks = s.recent_blocks()
    # newest-first means highest id first
    assert blocks[0]["tool_name"] == "third_blocked"
    assert blocks[1]["tool_name"] == "second_blocked"
    assert blocks[2]["tool_name"] == "first_blocked"


def test_recent_blocks_has_expected_keys(tmp_path):
    s = _make(tmp_path)
    _rec(s, tool="check_keys", final="deny", decided="rules", rule="r1", sev="high")

    blocks = s.recent_blocks()
    assert len(blocks) == 1
    b = blocks[0]
    expected_keys = {"id", "ts", "tool_name", "host_name", "decided_by",
                     "final_action", "final_reason", "severity", "rule_hit", "session_id"}
    assert expected_keys.issubset(b.keys()), f"Missing keys: {expected_keys - b.keys()}"


def test_recent_blocks_host_id_filter(tmp_path):
    s = _make(tmp_path)
    _rec(s, tool="h1_blocked", final="deny", host="h1", host_name="Host1")
    _rec(s, tool="h2_blocked", final="deny", host="h2", host_name="Host2")
    _rec(s, tool="h1_another", final="deny", host="h1", host_name="Host1")

    blocks_h1 = s.recent_blocks(host_id="h1")
    assert len(blocks_h1) == 2
    assert all(b["host_name"] == "Host1" for b in blocks_h1)

    blocks_h2 = s.recent_blocks(host_id="h2")
    assert len(blocks_h2) == 1
    assert blocks_h2[0]["tool_name"] == "h2_blocked"


def test_recent_blocks_empty_when_all_allowed(tmp_path):
    s = _make(tmp_path)
    _rec(s, final="allow")
    _rec(s, final="allow")
    assert s.recent_blocks() == []


def test_recent_blocks_default_limit_clamp(tmp_path):
    s = _make(tmp_path)
    # Insert 10 blocked rows
    for i in range(10):
        _rec(s, tool=f"tool_{i}", final="deny")

    # Default limit 50 — all 10 returned
    blocks = s.recent_blocks()
    assert len(blocks) == 10

    # Clamp limit=1 → only 1 result
    blocks_1 = s.recent_blocks(limit=1)
    assert len(blocks_1) == 1

    # Clamp limit=0 → becomes 1
    blocks_0 = s.recent_blocks(limit=0)
    assert len(blocks_0) == 1

    # Clamp limit=9999 → becomes 500 (no more than 10 rows exist)
    blocks_max = s.recent_blocks(limit=9999)
    assert len(blocks_max) == 10  # only 10 exist


def test_recent_blocks_no_connection_returns_empty(tmp_path):
    s = AuditStore(tmp_path / "no.db")
    # Never init() — _conn is None
    assert s.recent_blocks() == []


def test_recent_blocks_values_correct(tmp_path):
    s = _make(tmp_path)
    _rec(s, tool="cat", final="deny", decided="rules", rule="sensitive-file",
         sev="critical", session="sess42", host="h9", host_name="AgentBox",
         ts="2026-06-27T12:34:56Z")

    b = s.recent_blocks()[0]
    assert b["tool_name"] == "cat"
    assert b["final_action"] == "deny"
    assert b["decided_by"] == "rules"
    assert b["rule_hit"] == "sensitive-file"
    assert b["severity"] == "critical"
    assert b["session_id"] == "sess42"
    assert b["host_name"] == "AgentBox"
    assert b["ts"] == "2026-06-27T12:34:56Z"


# ── HTTP handler integration tests ────────────────────────────────────────────

class _AuditStub:
    """Stub with recent_blocks returning fixed data and tracking last call args."""
    def __init__(self, rows=None):
        self._rows = rows or []
        self.last_limit = None
        self.last_host_id = "NOT_CALLED"

    def recent_blocks(self, limit=50, host_id=None):
        self.last_limit = limit
        self.last_host_id = host_id
        return self._rows


def _build_app(audit_stub):
    app = web.Application()
    app["audit"] = audit_stub
    app.router.add_get("/api/audit/blocks", handle_audit_blocks)
    return app


async def _client(app):
    server = TestServer(app)
    client = TestClient(server)
    await client.start_server()
    return client


async def test_handler_returns_200_and_json_list(tmp_path):
    rows = [{"id": 1, "tool_name": "bash", "final_action": "deny"}]
    stub = _AuditStub(rows=rows)
    app = _build_app(stub)
    cli = await _client(app)
    try:
        r = await cli.get("/api/audit/blocks")
        assert r.status == 200
        body = await r.json()
        assert isinstance(body, list)
        assert len(body) == 1
        assert body[0]["tool_name"] == "bash"
    finally:
        await cli.close()


async def test_handler_forwards_limit_param(tmp_path):
    stub = _AuditStub()
    app = _build_app(stub)
    cli = await _client(app)
    try:
        r = await cli.get("/api/audit/blocks?limit=10")
        assert r.status == 200
        assert stub.last_limit == 10
    finally:
        await cli.close()


async def test_handler_defaults_limit_on_bad_value(tmp_path):
    stub = _AuditStub()
    app = _build_app(stub)
    cli = await _client(app)
    try:
        r = await cli.get("/api/audit/blocks?limit=notanumber")
        assert r.status == 200
        assert stub.last_limit == 50  # default
    finally:
        await cli.close()


async def test_handler_forwards_host_id(tmp_path):
    stub = _AuditStub()
    app = _build_app(stub)
    cli = await _client(app)
    try:
        r = await cli.get("/api/audit/blocks?host_id=h-42")
        assert r.status == 200
        assert stub.last_host_id == "h-42"
    finally:
        await cli.close()


async def test_handler_no_host_id_passes_none(tmp_path):
    stub = _AuditStub()
    app = _build_app(stub)
    cli = await _client(app)
    try:
        r = await cli.get("/api/audit/blocks")
        assert r.status == 200
        assert stub.last_host_id is None
    finally:
        await cli.close()


async def test_handler_returns_empty_list_when_no_blocks(tmp_path):
    stub = _AuditStub(rows=[])
    app = _build_app(stub)
    cli = await _client(app)
    try:
        r = await cli.get("/api/audit/blocks")
        assert r.status == 200
        body = await r.json()
        assert body == []
    finally:
        await cli.close()
