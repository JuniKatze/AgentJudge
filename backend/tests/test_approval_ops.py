"""审批运营改进测试：角色、白名单、SLA 升级、窗口续期、通知留痕。"""

import asyncio
import json

import server
from audit.store import AuditStore
from setting.auth import AuthStore
from setting.sign import sign_decision
from store.migrations import migrate
from supervision.pending_registry import PendingRegistry
from supervision.pipeline import ApprovalPipeline
from watcher.history import SessionHistory


class _Hub:
    count = 1

    def __init__(self):
        self.events = []

    async def broadcast(self, event):
        self.events.append(event)


class _Cluster:
    async def send_decision_to_pointer(self, *args, **kwargs):
        return {"acknowledged": True, "applied": True,
                "decisionId": kwargs.get("decision_id", ""),
                "terminalDecision": "allow"}

    async def open_operator_window(self, host_id, tool_call_id, timeout_seconds=60.0):
        return {
            "acknowledged": True, "applied": True,
            "timeoutMs": int(timeout_seconds * 1000),
            "deadlineAt": "2030-01-01T00:00:00Z",
        }


class _WatcherAllow:
    async def evaluate(self, *args, **kwargs):
        return {"decision": "allow", "reason": "ok", "severity": "low",
                "confidence": 0.9, "signals": [], "suggested_pattern": None,
                "suggested_rule_type": None}


class _Rules:
    def check(self, *args, **kwargs):
        return None

    def check_shadow(self, *args, **kwargs):
        return None


class _PassPolicy:
    def arbitrate(self, verdict, cfg=None):
        from supervision.decision import Decision
        return Decision(action=verdict.get("decision", "allow"),
                        reason=str(verdict.get("reason") or ""), source="watcher")


class _NoDlp:
    def inspect(self, *args, **kwargs):
        return None

    def observe(self, *args, **kwargs):
        pass


def _pipeline(**kw):
    pipeline = ApprovalPipeline(
        _Hub(), _WatcherAllow(), _Cluster(), _Rules(), _PassPolicy(),
        dlp=_NoDlp(),
        host_resolver=lambda _h: {
            "watcher": {"enabled": True, "model": "m", "timeout": 10},
            "policy": {}, "dlp": {"enabled": True},
            "rules_disabled": set(), "rules_added": [], "shadow_rules": [],
        },
        honeytokens=None,
    )
    for key, value in kw.items():
        setattr(pipeline, key, value)
    return pipeline


# ── 角色 ──

async def test_multi_user_roles_and_active_gating():
    store = AuthStore()
    await store.init()
    assert await store.initialize("admin", "admin-password") is True
    user = await store.create_user("zhang-ops", "ops-password", "approver")
    assert user is not None and user["role"] == "approver"
    auditor = await store.create_user("li-audit", "audit-password", "auditor")
    assert auditor["role"] == "auditor"

    assert (await store.authenticate("zhang-ops", "ops-password"))["role"] == "approver"
    await store.set_active(user["userId"], False)
    assert await store.authenticate("zhang-ops", "ops-password") is None

    users = await store.list_users()
    assert {u["username"]: u["role"] for u in users} == {
        "admin": "admin", "zhang-ops": "approver", "li-audit": "auditor",
    }


# ── 免审白名单 ──

async def test_allowlist_auto_allows_after_deterministic_gates():
    pipeline = _pipeline()
    pipeline.set_allowlist([
        {"tool": "bash", "pattern": r"ls", "reason": "只读查看"},
        {"tool": "bash", "pattern": "([", "reason": "非法正则应被丢弃"},
    ])
    assert len(pipeline._allowlist) == 1

    await pipeline.handle_message(
        "host-a", "host-a",
        json.dumps({"protocolVersion": 1, "type": "approval_request",
                    "toolCallId": "call-wl", "toolName": "bash",
                    "params": {"command": "ls -la"}, "runId": "r1"}),
    )
    resolved = [e for e in pipeline._hub.events
                if e.get("type") == "approval_resolved" and e.get("toolCallId") == "call-wl"]
    assert resolved and resolved[0]["decision"] == "allow"
    assert resolved[0]["decidedBy"] == "allowlist"


async def test_allowlist_does_not_bypass_rules():
    class _DenyRules(_Rules):
        def check(self, *args, **kwargs):
            from engine.evaluator import RuleHit
            return RuleHit(rule_id="r1", pattern="shadow", source="builtin",
                           reason="危险", action="deny", severity="high")

    pipeline = _pipeline()
    pipeline._rules = _DenyRules()
    pipeline.set_allowlist([{"tool": "bash", "pattern": r".*", "reason": "通配"}])
    await pipeline.handle_message(
        "host-a", "host-a",
        json.dumps({"protocolVersion": 1, "type": "approval_request",
                    "toolCallId": "call-deny", "toolName": "bash",
                    "params": {"command": "cat /etc/shadow"}, "runId": "r2"}),
    )
    resolved = [e for e in pipeline._hub.events
                if e.get("type") == "approval_resolved" and e.get("toolCallId") == "call-deny"]
    assert resolved[0]["decision"] == "deny"
    assert resolved[0]["decidedBy"] == "rules"


# ── SLA 升级 ──

async def test_sla_escalation_broadcasts_and_notifies():
    notified = []

    async def _notifier(item):
        notified.append(item.get("tool_call_id"))

    pipeline = _pipeline()
    pipeline.set_notifier(_notifier)
    pipeline._sla_seconds = 0.15
    item = {
        "host_id": "host-a", "tool_call_id": "call-sla",
        "llmReason": "需要人工", "severity": "high", "confidence": 0.9,
        "signals": [], "_deadline_mono": asyncio.get_event_loop().time() + 60,
    }
    assert await pipeline._add_pending_ask(
        "call-sla", item,
        {"decision": "ask", "reason": "需要人工", "severity": "high",
         "confidence": 0.9, "signals": []},
    ) is True
    await asyncio.sleep(1.4)
    assert any(e.get("type") == "approval_escalated" and e.get("toolCallId") == "call-sla"
               for e in pipeline._hub.events)
    assert "call-sla" in notified


# ── 窗口续期 ──

async def test_extend_operator_window():
    pipeline = _pipeline()
    item = {
        "host_id": "host-a", "tool_call_id": "call-ext",
        "llmReason": "需要人工", "severity": "high", "confidence": 0.9,
        "signals": [], "_deadline_mono": asyncio.get_event_loop().time() + 60,
    }
    await pipeline._add_pending_ask(
        "call-ext", item,
        {"decision": "ask", "reason": "需要人工", "severity": "high",
         "confidence": 0.9, "signals": []},
    )
    assert await pipeline.extend_operator_window("call-ext", 30) is True
    analysis = [e for e in pipeline._hub.events
                if e.get("type") == "approval_analysis"
                and e.get("toolCallId") == "call-ext"]
    assert analysis and analysis[-1]["operatorDeadlineAt"]
    assert await pipeline.extend_operator_window("call-missing", 30) is False


# ── 通知留痕 ──

async def test_notification_attempts_recorded():
    await migrate()
    audit = AuditStore()
    await audit.init()
    from store.pg import get_pool
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM notification_attempts WHERE tool_call_id=$1", "call-n")
    await audit.note_notification("call-n", "email", "sent", "", 1)
    await audit.note_notification("call-n", "feishu", "failed", "timeout", 2)
    attempts = await audit.notification_attempts("call-n")
    assert [(a["channel"], a["status"]) for a in attempts] == [
        ("email", "sent"), ("feishu", "failed"),
    ]


# ── 放行必填理由（签名入口）──

class _FakeRequest:
    def __init__(self, body):
        self._body = body

    async def json(self):
        return self._body


class _FakePipeline:
    def __init__(self):
        self.calls = []

    async def resolve_operator_decision(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return True


async def test_signed_allow_requires_reason(monkeypatch):
    monkeypatch.setenv("AGENTJUDGE_SIGNING_SECRET", "ops-test-secret-0123456789")
    from setting.sign import load_signing_secret
    secret = load_signing_secret()
    token = sign_decision(secret, "host-a", "call-1", "allow", ttl_seconds=3600)
    pipeline = _FakePipeline()
    old = getattr(server._state, "pipeline", None)
    server._state.pipeline = pipeline
    try:
        try:
            await server.signed_approval_decision(_FakeRequest({
                "host_id": "host-a", "tool_call_id": "call-1",
                "action": "allow", "token": token,
            }))
        except Exception as exc:
            assert getattr(exc, "status_code", None) == 400
        else:
            raise AssertionError("expected 400 for allow without reason")
        assert pipeline.calls == []

        response = await server.signed_approval_decision(_FakeRequest({
            "host_id": "host-a", "tool_call_id": "call-1",
            "action": "allow", "token": token, "reason": "电话确认",
        }))
        assert json.loads(response.body)["ok"] is True
        assert pipeline.calls
        assert pipeline.calls[-1][1]["reason"] == "电话确认"
    finally:
        if old is not None:
            server._state.pipeline = old
        else:
            delattr(server._state, "pipeline")
        monkeypatch.delenv("AGENTJUDGE_SIGNING_SECRET", raising=False)


# ── PG pending 注册表（持久化与原子认领）──

async def test_pending_registry_db_first_writer_wins():
    await migrate()
    registry = PendingRegistry(use_db=True)
    await registry.clear()
    await registry.add("call-db", {"host_id": "h1", "tool_call_id": "call-db"})
    assert await registry.has() is True
    item, winner = await registry.claim("call-db", "alice")
    assert item and winner == "alice"
    again, winner2 = await registry.claim("call-db", "bob")
    assert again is None and winner2 == "alice"
    await registry.clear()
    assert await registry.has() is False


async def test_pending_registry_concurrent_claim_single_winner():
    """D2: 真实并发下也只有一个提交者胜出。"""
    await migrate()
    registry = PendingRegistry(use_db=True)
    await registry.clear()
    await registry.add("call-conc", {"host_id": "h1", "tool_call_id": "call-conc"})
    results = await asyncio.gather(
        registry.claim("call-conc", "alice"),
        registry.claim("call-conc", "bob"),
    )
    winners = [result for result in results if result[0] is not None]
    assert len(winners) == 1
    assert [result[1] for result in results if result[0] is None] == [winners[0][1]]
    await registry.clear()


# ── 分组审批权限 ──

async def test_group_approver_enforced_on_resolve():
    pipeline = _pipeline()
    item = {
        "host_id": "host-a", "tool_call_id": "call-g",
        "_approvers": ["alice"], "severity": "high",
        "_deadline_mono": asyncio.get_event_loop().time() + 60,
    }
    await pipeline._add_pending_ask(
        "call-g", item,
        {"decision": "ask", "reason": "r", "severity": "high",
         "confidence": 0.9, "signals": []},
    )
    # 未分配审批人 → 拒绝
    assert await pipeline.resolve_operator_decision(
        "call-g", "allow", "bob", role="approver", reason="x"
    ) is False
    assert any(e.get("type") == "approval_error" for e in pipeline._hub.events)
    # 分配到的审批人 → 成功
    assert await pipeline.resolve_operator_decision(
        "call-g", "allow", "alice", role="approver", reason="x"
    ) is True


async def test_group_approver_uses_immutable_user_id_when_present():
    pipeline = _pipeline()
    item = {
        "host_id": "host-a", "tool_call_id": "call-user-id",
        "_approver_ids": [42], "_approvers": ["legacy-name"],
        "_deadline_mono": asyncio.get_event_loop().time() + 60,
    }
    await pipeline._add_pending_ask(
        "call-user-id", item,
        {"decision": "ask", "reason": "r", "severity": "low",
         "confidence": 0.9, "signals": []},
    )
    assert await pipeline.resolve_operator_decision(
        "call-user-id", "allow", "renamed-user", role="approver",
        operator_id="42", reason="x",
    ) is True


# ── 高危双人复核 ──

async def test_dual_review_requires_second_approver():
    pipeline = _pipeline()
    item = {
        "host_id": "host-a", "tool_call_id": "call-dual",
        "_dual": True, "_deadline_mono": asyncio.get_event_loop().time() + 60,
    }
    await pipeline._add_pending_ask(
        "call-dual", item,
        {"decision": "ask", "reason": "r", "severity": "high",
         "confidence": 0.9, "signals": []},
    )
    # 第一人预审：不终结，广播 approval_reviewed
    assert await pipeline.resolve_operator_decision(
        "call-dual", "allow", "alice", role="approver", reason="x"
    ) is True
    assert any(e.get("type") == "approval_reviewed" for e in pipeline._hub.events)
    assert await pipeline._pending_asks.get("call-dual") is not None
    # 同一人不能二次复核
    assert await pipeline.resolve_operator_decision(
        "call-dual", "allow", "alice", role="approver", reason="x"
    ) is False
    # 第二人确认 → 终结
    assert await pipeline.resolve_operator_decision(
        "call-dual", "allow", "bob", role="approver", reason="x"
    ) is True
    assert await pipeline._pending_asks.get("call-dual") is None


async def test_dual_review_persists_both_reviewers_in_audit():
    class _ReviewAudit:
        def __init__(self):
            self.reviews = []
            self.records = []

        async def note_approval_review(self, host_id, tool_call_id, reviewer, stage, reason=""):
            self.reviews.append((host_id, tool_call_id, reviewer, stage, reason))

        async def record(self, record):
            self.records.append(record)

    audit = _ReviewAudit()
    pipeline = _pipeline(_audit=audit)
    item = {
        "host_id": "host-a", "tool_call_id": "call-dual-audit",
        "session_id": "session-a", "tool_name": "bash", "args": "echo ok",
        "_dual": True, "_deadline_mono": asyncio.get_event_loop().time() + 60,
    }
    await pipeline._add_pending_ask(
        "call-dual-audit", item,
        {"decision": "ask", "reason": "r", "severity": "high",
         "confidence": 0.9, "signals": []},
    )

    assert await pipeline.resolve_operator_decision(
        "call-dual-audit", "allow", "alice", role="approver", reason="预审确认",
        operator_id="101",
    ) is True
    assert await pipeline.resolve_operator_decision(
        "call-dual-audit", "allow", "bob", role="approver", reason="终审确认",
        operator_id="202",
    ) is True
    assert [(r[2], r[3]) for r in audit.reviews] == [("101", "first"), ("202", "final")]
    assert "alice#101 → bob#202" in audit.records[-1]["final_reason"]
    assert "预审确认" in audit.records[-1]["final_reason"]
    assert "终审确认" in audit.records[-1]["final_reason"]


# ── 会话级免审 ──

async def test_session_allow_auto_allows_same_call():
    pipeline = _pipeline()
    pipeline.set_session_allow(True)
    item = {
        "host_id": "host-a", "tool_call_id": "call-s",
        "session_id": "sess-1", "tool_name": "bash", "args": '{"command": "ls"}',
        "_deadline_mono": asyncio.get_event_loop().time() + 60,
    }
    await pipeline._add_pending_ask(
        "call-s", item,
        {"decision": "ask", "reason": "r", "severity": "low",
         "confidence": 0.9, "signals": []},
    )
    assert await pipeline.resolve_operator_decision(
        "call-s", "allow", "alice", role="approver", reason="x", allow_session=True
    ) is True
    # 相同会话相同调用 → 自动放行
    await pipeline.handle_message(
        "host-a", "host-a",
        json.dumps({"protocolVersion": 1, "type": "approval_request",
                    "toolCallId": "call-s2", "toolName": "bash",
                    "params": {"command": "ls"}, "runId": "r-s2",
                    "sessionId": "sess-1"}),
    )
    resolved = [e for e in pipeline._hub.events
                if e.get("type") == "approval_resolved" and e.get("toolCallId") == "call-s2"]
    # v2:会话免审不再直接放行,交给 watcher agent;命中会广播 session_allow_hit。
    assert resolved and resolved[0]["decision"] == "allow"
    assert resolved[0]["decidedBy"] == "watcher"
    assert any(
        e.get("type") == "session_allow_hit" and e.get("toolCallId") == "call-s2"
        for e in pipeline._hub.events
    )
    # 不同调用不豁免
    await pipeline.handle_message(
        "host-a", "host-a",
        json.dumps({"protocolVersion": 1, "type": "approval_request",
                    "toolCallId": "call-s3", "toolName": "bash",
                    "params": {"command": "rm -rf /"}, "runId": "r-s3",
                    "sessionId": "sess-1"}),
    )
    resolved3 = [e for e in pipeline._hub.events
                 if e.get("type") == "approval_resolved" and e.get("toolCallId") == "call-s3"]
    assert not any(e.get("decidedBy") == "session_allow" for e in resolved3)


# ── 延长窗口的分组权限 ──

async def test_extend_requires_assignment():
    pipeline = _pipeline()
    item = {
        "host_id": "host-a", "tool_call_id": "call-e2",
        "_approvers": ["alice"], "_deadline_mono": asyncio.get_event_loop().time() + 60,
    }
    await pipeline._add_pending_ask(
        "call-e2", item,
        {"decision": "ask", "reason": "r", "severity": "high",
         "confidence": 0.9, "signals": []},
    )
    assert await pipeline.extend_operator_window(
        "call-e2", 30, operator="bob", role="approver"
    ) is False
    assert await pipeline.extend_operator_window(
        "call-e2", 30, operator="alice", role="approver"
    ) is True


# ── 无人值守按真实审批能力判断 ──

async def test_auditor_viewer_does_not_suppress_fail_closed():
    pipeline = _pipeline()
    pipeline.set_drain_grace(0.01)
    pipeline.set_operator_presence_provider(
        lambda: [{"username": "audit-only", "role": "auditor"}]
    )
    item = {
        "host_id": "host-a", "tool_call_id": "call-unattended-auditor",
        "_deadline_mono": asyncio.get_event_loop().time() + 60,
    }
    await pipeline._add_pending_ask(
        "call-unattended-auditor", item,
        {"decision": "ask", "reason": "r", "severity": "medium",
         "confidence": 0.9, "signals": []},
    )
    task = pipeline._drain_task
    assert task is not None
    await asyncio.wait_for(task, timeout=1)
    assert await pipeline._pending_asks.get("call-unattended-auditor") is None
    resolved = [
        event for event in pipeline._hub.events
        if event.get("type") == "approval_resolved"
        and event.get("toolCallId") == "call-unattended-auditor"
    ]
    assert resolved and resolved[-1]["decidedBy"] == "policy"
    assert "无合格审批人在线" in resolved[-1]["reason"]


async def test_group_assignment_drains_only_uncovered_events():
    online = [{"username": "alice", "role": "approver"}]
    pipeline = _pipeline()
    pipeline.set_drain_grace(0.01)
    pipeline.set_operator_presence_provider(lambda: list(online))

    covered = {
        "host_id": "host-a", "tool_call_id": "call-covered",
        "_approvers": ["alice"],
        "_deadline_mono": asyncio.get_event_loop().time() + 60,
    }
    uncovered = {
        "host_id": "host-b", "tool_call_id": "call-uncovered",
        "_approvers": ["bob"],
        "_deadline_mono": asyncio.get_event_loop().time() + 60,
    }
    analysis = {
        "decision": "ask", "reason": "r", "severity": "high",
        "confidence": 0.9, "signals": [],
    }
    await pipeline._add_pending_ask("call-covered", covered, analysis)
    assert pipeline._drain_task is None
    await pipeline._add_pending_ask("call-uncovered", uncovered, analysis)
    task = pipeline._drain_task
    assert task is not None
    await asyncio.wait_for(task, timeout=1)

    assert await pipeline._pending_asks.get("call-covered") is not None
    assert await pipeline._pending_asks.get("call-uncovered") is None
    assert not any(
        event.get("type") == "approval_resolved"
        and event.get("toolCallId") == "call-covered"
        for event in pipeline._hub.events
    )
    await pipeline.drain_on_no_viewers()


async def test_assigned_approver_connection_cancels_unattended_grace():
    online = []
    pipeline = _pipeline()
    pipeline.set_drain_grace(0.2)
    pipeline.set_operator_presence_provider(lambda: list(online))
    item = {
        "host_id": "host-a", "tool_call_id": "call-reconnected",
        "_approvers": ["alice"],
        "_deadline_mono": asyncio.get_event_loop().time() + 60,
    }
    await pipeline._add_pending_ask(
        "call-reconnected", item,
        {"decision": "ask", "reason": "r", "severity": "medium",
         "confidence": 0.9, "signals": []},
    )
    drain = pipeline._drain_task
    assert drain is not None
    online.append({"username": "alice", "role": "approver"})
    await pipeline.operator_presence_changed()
    await asyncio.sleep(0)
    assert drain.cancelled()
    assert pipeline._drain_task is None
    assert await pipeline._pending_asks.get("call-reconnected") is not None
    await pipeline.drain_on_no_viewers()


async def test_admin_can_cover_group_assigned_event():
    pipeline = _pipeline()
    pipeline.set_operator_presence_provider(
        lambda: [{"username": "root-admin", "role": "admin"}]
    )
    item = {
        "host_id": "host-a", "tool_call_id": "call-admin-covered",
        "_approvers": ["alice"],
        "_deadline_mono": asyncio.get_event_loop().time() + 60,
    }
    await pipeline._add_pending_ask(
        "call-admin-covered", item,
        {"decision": "ask", "reason": "r", "severity": "high",
         "confidence": 0.9, "signals": []},
    )
    assert pipeline._drain_task is None
    assert await pipeline._pending_asks.get("call-admin-covered") is not None
    await pipeline.drain_on_no_viewers()


async def test_departing_last_eligible_operator_drains_immediately():
    online = [{"username": "alice", "role": "approver"}]
    pipeline = _pipeline()
    pipeline.set_drain_grace(60)
    pipeline.set_operator_presence_provider(lambda: list(online))
    item = {
        "host_id": "host-a", "tool_call_id": "call-logout",
        "_approvers": ["alice"],
        "_deadline_mono": asyncio.get_event_loop().time() + 60,
    }
    await pipeline._add_pending_ask(
        "call-logout", item,
        {"decision": "ask", "reason": "r", "severity": "high",
         "confidence": 0.9, "signals": []},
    )
    online.clear()
    await pipeline.operator_presence_changed(
        immediate=True,
        reason="审批人主动退出 — 无合格审批人在线，fail-closed 自动拒绝",
        decided_by="operator_logout",
        departed_operator={"username": "alice", "role": "approver"},
    )
    assert await pipeline._pending_asks.get("call-logout") is None
    resolved = [
        event for event in pipeline._hub.events
        if event.get("type") == "approval_resolved"
        and event.get("toolCallId") == "call-logout"
    ]
    assert resolved[-1]["decidedBy"] == "operator_logout"


async def test_auditor_logout_does_not_shorten_existing_grace():
    online = [{"username": "audit-only", "role": "auditor"}]
    pipeline = _pipeline()
    pipeline.set_drain_grace(60)
    pipeline.set_operator_presence_provider(lambda: list(online))
    item = {
        "host_id": "host-a", "tool_call_id": "call-auditor-logout",
        "_deadline_mono": asyncio.get_event_loop().time() + 60,
    }
    await pipeline._add_pending_ask(
        "call-auditor-logout", item,
        {"decision": "ask", "reason": "r", "severity": "medium",
         "confidence": 0.9, "signals": []},
    )
    grace_task = pipeline._drain_task
    online.clear()
    await pipeline.operator_presence_changed(
        immediate=True,
        reason="审计用户退出",
        decided_by="operator_logout",
        departed_operator={"username": "audit-only", "role": "auditor"},
    )
    assert pipeline._drain_task is grace_task
    assert await pipeline._pending_asks.get("call-auditor-logout") is not None
    grace_task.cancel()
    await asyncio.sleep(0)
    await pipeline.drain_on_no_viewers()


async def test_disconnect_user_viewers_only_targets_same_user_sessions():
    class _Socket:
        def __init__(self):
            self.closed = False

        async def close(self, code=0):
            self.closed = True

    class _PresencePipeline:
        def __init__(self):
            self.changes = []

        async def operator_presence_changed(self, **kwargs):
            self.changes.append(kwargs)

    hub = _Hub()
    hub.discard = lambda _ws: None
    pipeline = _PresencePipeline()
    current, revoked, unrelated = _Socket(), _Socket(), _Socket()
    attrs = {
        name: getattr(server._state, name, None)
        for name in ("hub", "pipeline", "viewer_sessions", "viewer_identities")
    }
    server._state.hub = hub
    server._state.pipeline = pipeline
    server._state.viewer_sessions = {
        "current": {current}, "revoked": {revoked}, "other-user": {unrelated},
    }
    server._state.viewer_identities = {
        "current": {"userId": 1, "username": "alice", "role": "approver"},
        "revoked": {"userId": 1, "username": "alice", "role": "approver"},
        "other-user": {"userId": 2, "username": "bob", "role": "approver"},
    }
    try:
        await server._disconnect_user_viewers(
            1, reason="password changed", decided_by="operator_revoked",
            exclude_session_id="current",
        )
        assert set(server._state.viewer_sessions) == {"current", "other-user"}
        assert set(server._state.viewer_identities) == {"current", "other-user"}
        assert revoked.closed is True
        assert current.closed is False
        assert unrelated.closed is False
        assert pipeline.changes[-1]["departed_operator"]["username"] == "alice"
        assert pipeline.changes[-1]["decided_by"] == "operator_revoked"
    finally:
        for name, value in attrs.items():
            if value is None:
                delattr(server._state, name)
            else:
                setattr(server._state, name, value)
