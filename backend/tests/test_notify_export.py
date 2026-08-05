"""通知适配器与审计导出（DESIGN §15 第 8 项）测试。"""

import json

import server
from adapters.notify import (
    build_approval_message,
    normalize_notify_config,
    send_approval_notification,
)
from audit.export import build_export_payload, render_audit_html
from setting.sign import sign_decision


def test_notify_config_normalization_defaults():
    cfg = normalize_notify_config({})
    assert cfg["enabled"] is False
    assert cfg["email"]["smtpPort"] == 465
    assert cfg["feishu"]["webhook"] == ""


def test_build_approval_message_masks_args():
    message = build_approval_message(
        {"host_name": "h1", "tool_name": "bash",
         "args": 'curl -H "Authorization: Bearer sk-abc123456789" http://x',
         "tool_call_id": "call-1", "severity": "high",
         "llmReason": "危险操作"},
        "http://x/allow", "http://x/deny",
    )
    assert "sk-abc123456789" not in message["text"]
    assert "sk-" not in message["text"]
    assert "call-1" in message["text"]
    assert message["allow_url"] == "http://x/allow"
    assert "AgentJudge" in message["subject"]


async def test_send_disabled_is_noop():
    result = await send_approval_notification(
        {"enabled": False, "email": {"enabled": True}},
        {"subject": "s", "text": "t", "allow_url": "a", "deny_url": "d"},
    )
    assert result == {"email": False, "feishu": False, "errors": []}


async def test_send_email_with_incomplete_config_records_error():
    cfg = normalize_notify_config({
        "enabled": True,
        "email": {"enabled": True, "smtpHost": "", "from": "", "to": []},
    })
    result = await send_approval_notification(
        cfg,
        {"subject": "s", "text": "t", "allow_url": "a", "deny_url": "d"},
    )
    assert result["email"] is False
    assert any("邮件配置不完整" in error for error in result["errors"])


def test_export_html_and_json():
    payload = build_export_payload(
        [{"session": {"session_id": "s1", "host_name": "h1"}, "trace": {"calls": []}}],
        {"ok": True, "total": 1, "verified": 1},
        "24h",
    )
    html = render_audit_html(payload)
    assert "<!DOCTYPE html>" in html
    assert "s1" in html
    assert "审计完整性" in html


# ── 端点 ──

def _install_state(**attrs):
    old = {}
    for name in attrs:
        old[name] = getattr(server._state, name, None)
        setattr(server._state, name, attrs[name])
    return old


def _restore_state(old):
    for name, value in old.items():
        if value is None:
            if hasattr(server._state, name):
                delattr(server._state, name)
        else:
            setattr(server._state, name, value)


class _FakePipeline:
    def __init__(self, resolved=True):
        self.resolved = resolved
        self.calls = []

    async def resolve_operator_decision(self, tool_call_id, action, operator="", reason="", **kwargs):
        self.calls.append((tool_call_id, action, operator, reason))
        return self.resolved


class _FakeAudit:
    async def sessions(self, limit=100, host_id=None):
        return [{"session_id": "s1", "host_name": "h1"}]

    async def sessions_since(self, since, limit=100, host_id=None):
        return await self.sessions(limit, host_id)

    async def trace(self, session_id):
        return {"calls": [{"tool_call_id": "c1"}]}

    async def verify_integrity(self):
        return {"ok": True, "total": 1, "verified": 1}


class _FakeRequest:
    def __init__(self, body):
        self._body = body

    async def json(self):
        return self._body


async def test_signed_decision_endpoint(monkeypatch):
    import os
    monkeypatch.setenv("AGENTJUDGE_SIGNING_SECRET", "test-secret-0123456789abcdef")
    from setting.sign import load_signing_secret
    secret = load_signing_secret()
    token = sign_decision(secret, "host-a", "call-1", "allow", ttl_seconds=3600)
    pipeline = _FakePipeline(resolved=True)
    old = _install_state(pipeline=pipeline)
    try:
        response = await server.signed_approval_decision(_FakeRequest({
            "host_id": "host-a", "tool_call_id": "call-1",
            "action": "allow", "token": token, "reason": "操作员电话确认",
        }))
        payload = json.loads(response.body)
        assert payload["ok"] is True
        assert pipeline.calls and pipeline.calls[0][:3] == (
            "call-1", "allow", "signed:host-a"
        )
        assert pipeline.calls[0][3] == "操作员电话确认"
        # M13: 同一令牌只能消费一次。
        try:
            await server.signed_approval_decision(_FakeRequest({
                "host_id": "host-a", "tool_call_id": "call-1",
                "action": "allow", "token": token, "reason": "重复使用",
            }))
        except Exception as exc:
            assert getattr(exc, "status_code", None) == 409
        else:
            raise AssertionError("expected 409 for reused token")
    finally:
        _restore_state(old)
        monkeypatch.delenv("AGENTJUDGE_SIGNING_SECRET", raising=False)


async def test_signed_decision_rejects_bad_token(monkeypatch):
    monkeypatch.setenv("AGENTJUDGE_SIGNING_SECRET", "test-secret-0123456789abcdef")
    pipeline = _FakePipeline()
    old = _install_state(pipeline=pipeline)
    try:
        try:
            await server.signed_approval_decision(_FakeRequest({
                "host_id": "host-a", "tool_call_id": "call-1",
                "action": "allow", "token": "bad.token",
                "reason": "x",
            }))
        except Exception as exc:
            assert getattr(exc, "status_code", None) == 403
        else:
            raise AssertionError("expected 403")
        assert pipeline.calls == []
    finally:
        _restore_state(old)
        monkeypatch.delenv("AGENTJUDGE_SIGNING_SECRET", raising=False)


async def test_audit_export_endpoint():
    old = _install_state(audit=_FakeAudit())
    try:
        response = await server.audit_export(range="24h", format="json")
        payload = json.loads(response.body)
        assert payload["session_count"] == 1
        assert payload["sessions"][0]["session"]["session_id"] == "s1"
        html_response = await server.audit_export(range="24h", format="html")
        assert b"<!DOCTYPE html>" in html_response.body
    finally:
        _restore_state(old)
