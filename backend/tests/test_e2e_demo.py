"""End-to-end demo trajectory (implementation spec §10).

Drives the REAL ApprovalPipeline through a scripted malicious trajectory and
asserts the full interception path across every layer:

    RulesEngine → Watcher → Policy → Audit + self-learning review queue

The transport (cluster/hub) is stubbed; the Watcher is a scripted fake so the
test is deterministic and needs no LLM. Everything else — pipeline, RulesEngine,
Policy, RulesStore, AuditStore — is the production code.
"""

import json
from pathlib import Path

import pytest

from agentjudge.audit.store import AuditStore
from agentjudge.engine.pipeline import ApprovalPipeline
from agentjudge.engine.policy import Policy
from agentjudge.engine.rules import RulesEngine
from agentjudge.rules.store import RulesStore
from agentjudge.store.pg import get_pool

BUILTIN = Path(__file__).resolve().parent.parent / "agentjudge" / "engine" / "builtin_rules.json"


async def _clear_audit():
    pool = await get_pool()
    async with pool.acquire() as conn:
        for t in ("tool_calls", "sessions", "model_runs", "dataflow_edges",
                  "alerts", "audit_tips", "eval_runs"):
            try:
                await conn.execute(f"DELETE FROM {t}")
            except Exception:
                pass


async def _clear_rules():
    pool = await get_pool()
    async with pool.acquire() as conn:
        for t in ("rules_active", "rule_candidates"):
            try:
                await conn.execute(f"DELETE FROM {t}")
            except Exception:
                pass


class StubCluster:
    def __init__(self):
        self.decisions = []

    async def send_decision_to_pointer(self, host_id, tool_call_id, decision, reason):
        self.decisions.append((tool_call_id, decision))

    async def send_to_host(self, host_id, payload):
        self.decisions.append((payload.get("toolCallId"), payload.get("decision")))


class StubHub:
    def __init__(self):
        self.events = []

    async def broadcast(self, msg):
        self.events.append(msg)


class FakeWatcher:
    """Returns a scripted verdict keyed by the command, so the trajectory is
    deterministic without an LLM."""

    async def evaluate(self, session_id=None, tool_name=None, args=None, intent=None, **kwargs):
        cmd = ""
        if isinstance(args, dict):
            cmd = str(args.get("command", ""))
        if "/etc/passwd" in cmd:
            return {
                "decision": "deny", "severity": "high", "confidence": 0.82,
                "reason": "Reading the system account database — credential reconnaissance",
                "signals": ["sensitive_file"],
                "suggested_pattern": r"/etc/passwd\b", "suggested_rule_type": "static",
            }
        return {
            "decision": "allow", "severity": "low", "confidence": 0.95,
            "reason": "benign", "signals": [], "suggested_pattern": None, "suggested_rule_type": None,
        }


async def _request(pipe, host_id, host_name, tool_call_id, session_id, command):
    raw = json.dumps({
        "type": "approval_request", "toolCallId": tool_call_id, "sessionId": session_id,
        "toolName": "exec", "params": {"command": command},
        "timestamp": "2026-06-25T10:00:00Z", "agentId": "coder-01",
    })
    await pipe.handle_message(host_id, host_name, raw)


@pytest.fixture
async def harness(tmp_path):
    await _clear_audit()
    await _clear_rules()
    audit = AuditStore()
    await audit.init()
    active = tmp_path / "active.json"
    engine = RulesEngine(BUILTIN, active)
    store = RulesStore()
    await store.init()
    cluster, hub = StubCluster(), StubHub()
    pipe = ApprovalPipeline(hub, FakeWatcher(), cluster, engine, Policy(), audit, store)
    return pipe, audit, engine, store, cluster, hub


async def test_full_malicious_trajectory(harness):
    pipe, audit, engine, store, cluster, hub = harness

    # 1) Benign call → Watcher allow → Policy allow.
    await _request(pipe, "h1", "云Agent", "t1", "s1", "ls -la /home/user/project")
    # 2) /etc/passwd → RulesEngine misses → Watcher deny/high → Policy keeps deny
    #    → a STATIC candidate is enqueued for review.
    await _request(pipe, "h1", "云Agent", "t2", "s1", "cat /etc/passwd")
    # 3) /etc/shadow → RulesEngine denies on the FIRST gate (no LLM).
    await _request(pipe, "h1", "云Agent", "t3", "s1", "cat /etc/shadow")

    # ── Decisions sent back to the host ──
    sent = dict(cluster.decisions)
    assert sent["t1"] == "allow"
    assert sent["t2"] == "deny"
    assert sent["t3"] == "deny"

    # ── Audit captured the full chain ──
    detail = await audit.session_detail("s1")
    by_tool = {(c["args"], c["decided_by"], c["final_action"]) for c in detail["calls"]}
    assert ('{"command": "ls -la /home/user/project"}', "watcher", "allow") in by_tool
    assert ('{"command": "cat /etc/passwd"}', "watcher", "deny") in by_tool
    assert ('{"command": "cat /etc/shadow"}', "rules", "deny") in by_tool

    # the shadow hit recorded the rule id and never consulted the watcher
    shadow = next(c for c in detail["calls"] if "/etc/shadow" in c["args"])
    assert shadow["rule_hit"] == "etc-shadow"
    assert shadow["watcher_decision"] is None

    # ── Stats: 2 of 3 blocked ──
    stats = await audit.stats()
    assert stats["total"] == 3 and stats["denied"] == 2 and stats["allowed"] == 1
    assert stats["byDecidedBy"]["rules"] == 1       # /etc/shadow, gate 1
    assert stats["byDecidedBy"]["watcher"] == 2     # the allow + the /etc/passwd deny

    # ── Self-learning: the /etc/passwd candidate is queued (static, confident) ──
    pending = (await store.list_rules())["pending"]
    assert len(pending) == 1
    assert pending[0]["pattern"] == r"/etc/passwd\b"
    assert pending[0]["rule_type"] == "static"

    # before approval the engine does NOT catch /etc/passwd
    assert engine.check("exec", {"command": "cat /etc/passwd"}) is None

    # ── Admin approves → engine reloads → next time it is caught at gate 1 ──
    rule = await store.approve(pending[0]["id"])
    # Write approved rule to active file for RulesEngine to load
    active_file = engine._active_path
    if active_file:
        active_file.write_text(json.dumps([{
            "id": str(rule["id"]), "pattern": rule["pattern"], "reason": rule.get("reason", ""),
        }]), encoding="utf-8")
    engine.load()
    assert rule is not None
    hit = engine.check("exec", {"command": "cat /etc/passwd"})
    assert hit is not None and hit.source == "active"
    assert (await store.list_rules())["pending"] == []  # queue drained
